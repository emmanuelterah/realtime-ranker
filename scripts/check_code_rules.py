"""Enforce the project's code rules. Runs in CI and in ``make lint``.

Rules (README, "Code rules"):

1. Every class and every function has a docstring: public or private,
   methods, nested functions, properties, test functions and fixtures alike.
2. Imports live at module level only, never inside a function or a class.
   Module-level ``if``/``try`` blocks (for example ``if TYPE_CHECKING:``) are
   still module level and are allowed.

    python scripts/check_code_rules.py src tests scripts

Exit code 1 and one line per violation (``path:line: message``) on failure.
"""

from __future__ import annotations

import ast
import sys
from collections.abc import Iterator
from pathlib import Path

DEFINITIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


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
            yield from _walk(path, child, name)
        elif isinstance(child, (ast.Import, ast.ImportFrom)) and scope is not None:
            yield (
                f"{path}:{child.lineno}: import inside '{scope}' "
                f"({ast.unparse(child)}); move it to the top of the module"
            )
        else:
            yield from _walk(path, child, scope)


def main(argv: list[str]) -> int:
    """Check every ``.py`` file under the given roots; return the exit code."""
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
