"""Fail on missing docstrings, imports outside module level and attributes set outside __init__.

python scripts/check_code_rules.py src tests scripts
"""

from __future__ import annotations

import ast
import sys
from collections.abc import Iterator
from pathlib import Path

DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def violations(path: Path) -> Iterator[str]:
    """Yield every rule violation in one Python file."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    yield from _walk(path, tree, scope=None)


def _walk(path: Path, node: ast.AST, scope: str | None) -> Iterator[str]:
    """Recurse through ``node``; ``scope`` names the enclosing def or class."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, DEFINITIONS):
            name = child.name if scope is None else f"{scope}.{child.name}"
            if ast.get_docstring(child) is None:
                kind = "class" if isinstance(child, ast.ClassDef) else "function"
                yield f"{path}:{child.lineno}: {kind} '{name}' has no docstring"
            if isinstance(child, ast.ClassDef):
                yield from _attributes(path, child, name)
            yield from _walk(path, child, name)
        elif isinstance(child, (ast.Import, ast.ImportFrom)) and scope is not None:
            yield (
                f"{path}:{child.lineno}: import inside '{scope}' "
                f"({ast.unparse(child)}); move it to the top of the module"
            )
        else:
            yield from _walk(path, child, scope)


def _assigned(method: ast.FunctionDef | ast.AsyncFunctionDef) -> Iterator[tuple[str, int]]:
    """Yield (name, line) for each attribute of the method's first argument it assigns."""
    if not method.args.args:
        return
    owner = method.args.args[0].arg
    for node in ast.walk(method):
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
            targets = [node.target]
        else:
            continue
        for target in targets:
            for part in ast.walk(target):
                if (
                    isinstance(part, ast.Attribute)
                    and isinstance(part.value, ast.Name)
                    and part.value.id == owner
                ):
                    yield part.attr, part.lineno


def _attributes(path: Path, cls: ast.ClassDef, name: str) -> Iterator[str]:
    """Yield each attribute a method sets that neither ``__init__`` nor the class body declares."""
    declared = set()
    for node in cls.body:
        targets = node.targets if isinstance(node, ast.Assign) else []
        targets += [node.target] if isinstance(node, ast.AnnAssign) else []
        declared |= {t.id for t in targets if isinstance(t, ast.Name)}
    methods = [m for m in cls.body if isinstance(m, FUNCTIONS)]
    for method in methods:
        if method.name == "__init__":
            declared |= {attr for attr, _ in _assigned(method)}
    for method in methods:
        if method.name == "__init__":
            continue
        for attr, line in _assigned(method):
            if attr not in declared:
                yield (
                    f"{path}:{line}: attribute '{attr}' of '{name}' is first set in "
                    f"'{method.name}'; set it in __init__"
                )
                declared.add(attr)


def main(argv: list[str]) -> int:
    """Check ``.py`` files under ``argv`` roots; return the exit code."""
    roots = [Path(arg) for arg in argv] or [Path("src"), Path("tests"), Path("scripts")]
    found = [v for root in roots for p in sorted(root.rglob("*.py")) for v in violations(p)]
    for line in found:
        print(line)
    if found:
        print(f"\n{len(found)} code-rule violation(s)", file=sys.stderr)
        return 1
    print("code rules: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
