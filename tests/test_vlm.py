from types import SimpleNamespace

import httpx
import pytest

from snitch import db, vlm


def test_vlm_disabled_never_reads_artifacts(monkeypatch, tmp_path):
    monkeypatch.setattr(vlm.config, "get", lambda key, default=None: False)
    monkeypatch.setattr(vlm.artifacts, "read",
                        lambda *args: (_ for _ in ()).throw(AssertionError("read")))
    con = db.connect(str(tmp_path / "x.db"))
    assert vlm.describe(con, {"before": 1, "after": 2, "overlay": 3}, "summary") is None
    con.close()


def test_vlm_is_advisory_and_uses_all_three_chips(monkeypatch, tmp_path):
    values = {"explanations.vlm_enabled": True,
              "explanations.vlm_endpoint": "http://ollama:11434/v1/chat/completions",
              "explanations.vlm_model": "vision-test"}
    monkeypatch.setattr(vlm.config, "get", lambda key, default=None: values.get(key, default))
    monkeypatch.setattr(vlm.artifacts, "read", lambda con, aid: f"png-{aid}".encode())
    captured = {}

    class Response:
        def raise_for_status(self): pass
        def json(self):
            return {"choices": [{"message": {"content": "  cautious description  "}}]}

    class Client:
        def __init__(self, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def post(self, endpoint, **kwargs):
            captured.update(endpoint=endpoint, **kwargs)
            return Response()

    monkeypatch.setattr(vlm.httpx, "Client", Client)
    con = db.connect(str(tmp_path / "x.db"))
    assert vlm.describe(con, {"before": 1, "after": 2, "overlay": 3},
                        "deterministic") == "cautious description"
    con.close()
    body = captured["json"]
    assert body["temperature"] == 0
    assert sum(part["type"] == "image_url"
               for part in body["messages"][0]["content"]) == 3
    assert "Do not assign confidence" in body["messages"][0]["content"][0]["text"]
    assert "headers" not in captured, "no key: the model is one's own"



CHIPS = {"before": 1, "after": 2, "overlay": 3}


@pytest.fixture
def model(monkeypatch, tmp_path):
    """A model that can be made to fail, and a clock."""
    m = SimpleNamespace(asked=[], answer=httpx.Response(200, json={
        "choices": [{"message": {"content": "A field."}}]}), now=5000.0, settings={
            "explanations.vlm_enabled": True, "explanations.vlm_model": "x",
            "explanations.vlm_endpoint": "http://ollama:11434/v1/chat/completions"})

    def handle(request):
        m.asked.append(request)
        if isinstance(m.answer, Exception):
            raise m.answer
        return m.answer
    client = httpx.Client
    monkeypatch.setattr(vlm.httpx, "Client", lambda **k: client(
        transport=httpx.MockTransport(handle), **k))
    monkeypatch.setattr(vlm.config, "get", lambda key, default=None: m.settings.get(key, default))
    monkeypatch.setattr(vlm.artifacts, "read", lambda con, aid: b"png")
    monkeypatch.setattr(vlm, "time", SimpleNamespace(monotonic=lambda: m.now))
    monkeypatch.setattr(vlm, "_not_before", {})
    m.con = db.connect(str(tmp_path / "x.db"))
    m.problem = lambda: (m.con.execute("SELECT message FROM diagnostic WHERE resolved_at IS NULL"
                                       " AND code='VISION_MODEL'").fetchone() or [None])[0]
    yield m
    m.con.close()


def test_a_model_that_does_not_answer_is_a_problem_and_holds_up_nothing(model):
    model.answer = httpx.Response(401)
    assert vlm.describe(model.con, CHIPS, "x") is None
    assert "answered 401 Unauthorized" in model.problem()
    # A night can bring many alerts, and each of them would wait for it.
    model.answer = httpx.ReadTimeout("slow")
    assert vlm.describe(model.con, CHIPS, "x") is None and len(model.asked) == 1
    model.now += 3600
    assert vlm.describe(model.con, CHIPS, "x") is None and len(model.asked) == 2
    model.now += 3600
    model.answer = httpx.Response(200, json={"choices": [{"message": {"content": " A field."}}]})
    assert vlm.describe(model.con, CHIPS, "x") == "A field." and model.problem() is None
    assert vlm.describe(model.con, CHIPS, "x") == "A field.", "it is asked at once again"


@pytest.mark.parametrize("name, value, why", [
    ("explanations.vlm_endpoint", "http://vlm.example.org/chat", "https"),
    ("explanations.vlm_endpoint", None, "no address"), ("explanations.vlm_model", None, "name")])
def test_a_model_that_cannot_be_asked_is_a_problem_too(model, name, value, why):
    """config.yaml is not checked when somebody saves it."""
    model.settings[name] = value
    assert vlm.describe(model.con, CHIPS, "x") is None
    assert not model.asked and why in model.problem()
    model.answer = httpx.Response(200, text="<html>")
    model.settings |= {"explanations.vlm_endpoint": "http://nas/v1", "explanations.vlm_model": "x"}
    assert vlm.describe(model.con, CHIPS, "x") is None and "no such model" in model.problem()
    model.settings["explanations.vlm_enabled"] = False
    assert vlm.describe(model.con, CHIPS, "x") is None and model.problem() is None


def test_a_change_without_all_its_pictures_is_no_fault_of_the_model(model):
    assert vlm.describe(model.con, {**CHIPS, "before": None}, "x") is None
    assert not model.asked and model.problem() is None
