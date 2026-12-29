"""What the linter does not look at: that a module has what another one takes from it. A function
that is only needed when things go wrong could be missing for months."""
import ast
import glob
import importlib
import os

import pytest

HERE = os.path.dirname(__file__)
FILES = sorted(glob.glob(os.path.join(HERE, "../snitch/*.py")) + glob.glob(f"{HERE}/*.py"))


@pytest.mark.parametrize("path", FILES, ids=os.path.basename)
def test_everything_taken_from_another_module_is_there(path):
    tree, modules, wrong = ast.parse(open(path, encoding="utf-8").read()), {}, []
    imports = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
    for n in imports:
        source = "snitch" + (f".{n.module}" if n.level and n.module else "")
        if n.level or n.module == "snitch":
            for a in n.names:
                try:
                    modules[a.asname or a.name] = importlib.import_module(f"{source}.{a.name}")
                except ImportError:         # not a module, but something out of one
                    if not hasattr(importlib.import_module(source), a.name):
                        wrong.append(f"line {n.lineno}: {source} has no {a.name}")
    for n in ast.walk(tree):
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) \
                and n.value.id in modules and not hasattr(modules[n.value.id], n.attr):
            wrong.append(f"line {n.lineno}: {n.value.id} has no {n.attr}")
    assert not wrong
