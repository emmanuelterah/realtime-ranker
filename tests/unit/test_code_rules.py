"""Tests for scripts/check_code_rules.py."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "check_code_rules", ROOT / "scripts" / "check_code_rules.py"
)
assert _spec is not None and _spec.loader is not None
rules = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rules)


def _check(tmp_path: Path, source: str) -> list[str]:
    """Write ``source`` to a file and return the checker's findings for it."""
    path = tmp_path / "sample.py"
    path.write_text(source, encoding="utf-8")
    return list(rules.violations(path))


def test_missing_docstrings_are_found_at_every_level(tmp_path: Path) -> None:
    """Classes, methods, private and nested functions all need docstrings."""
    found = _check(
        tmp_path,
        "class A:\n    def _m(self):\n        def inner():\n            pass\n",
    )
    assert [f.split(": ", 1)[1] for f in found] == [
        "class 'A' has no docstring",
        "function 'A._m' has no docstring",
        "function 'A._m.inner' has no docstring",
    ]


def test_imports_inside_functions_and_classes_are_found(tmp_path: Path) -> None:
    """Imports in a function or class body are violations; module-level ones are not."""
    found = _check(
        tmp_path,
        "import os\n"
        "try:\n"
        "    import json\n"
        "except ImportError:\n"
        "    json = None\n"
        "def f():\n"
        '    """Doc."""\n'
        "    import sys\n"
        "class C:\n"
        '    """Doc."""\n'
        "    from pathlib import Path\n",
    )
    assert len(found) == 2
    assert "import inside 'f' (import sys)" in found[0]
    assert "import inside 'C'" in found[1]


def test_repository_follows_the_rules() -> None:
    """Every Python file in src, tests and scripts passes the checker."""
    paths = [p for d in ("src", "tests", "scripts") for p in sorted((ROOT / d).rglob("*.py"))]
    assert [v for p in paths for v in rules.violations(p)] == []


def test_attributes_first_set_outside_init_are_found(tmp_path: Path) -> None:
    """An attribute a method sets before ``__init__`` or the class body does is reported once."""
    found = _check(
        tmp_path,
        '"""M."""\n\n\nclass A:\n    """A."""\n\n'
        "    def __init__(self):\n"
        '        """I."""\n'
        "        self.a = 1\n"
        "        self._reset()\n\n"
        "    def _reset(self):\n"
        '        """R."""\n'
        "        self.a = 2\n"
        "        self.b, self.c = 3, 4\n"
        "        self.b += 1\n",
    )
    assert [f.split(": ", 1)[1] for f in found] == [
        "attribute 'b' of 'A' is first set in '_reset'; set it in __init__",
        "attribute 'c' of 'A' is first set in '_reset'; set it in __init__",
    ]


def test_attributes_declared_in_the_class_body_may_be_set_anywhere(tmp_path: Path) -> None:
    """Dataclass fields and other class-level declarations count as declared."""
    found = _check(
        tmp_path,
        '"""M."""\n\n\nclass A:\n    """A."""\n\n'
        "    items: list[int]\n"
        "    count = 0\n\n"
        "    def add(self, x):\n"
        '        """Add."""\n'
        "        self.items = [x]\n"
        "        self.count += 1\n",
    )
    assert not found
