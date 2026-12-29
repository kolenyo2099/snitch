"""The documents belong to the program: every link between them leads somewhere."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCUMENTS = [*ROOT.glob("*.md"), *ROOT.glob("docs/*.md"), *ROOT.glob("experiments/*.md")]


def _anchors(path: Path) -> set[str]:
    """What a link to a heading looks like on GitHub."""
    text = re.sub(r"^```.*?^```", "", path.read_text(), flags=re.M | re.S)
    headings = re.findall(r"^#+ +(.+)$", re.sub(r"\[([^]]*)\]\([^)]*\)", r"\1", text), re.M)
    return {re.sub(r"[^\w\- ]", "", h.strip().lower()).replace(" ", "-") for h in headings}


def test_every_link_between_the_documents_leads_somewhere():
    assert len(DOCUMENTS) >= 5
    wrong = []
    for document in DOCUMENTS:
        for link in re.findall(r"\]\((?![a-z]+:)([^)\s]+)\)", document.read_text()):
            name, _, heading = link.partition("#")
            target = document.parent / name if name else document
            if not target.exists() or heading and heading not in _anchors(target):
                wrong.append(f"{document.name}: {link}")
    assert not wrong
