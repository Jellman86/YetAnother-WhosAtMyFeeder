"""Static guard preventing runtime references to TYPE_CHECKING-only imports."""

from __future__ import annotations

import ast
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[2] / "app"


def _collect_type_checking_only_names(tree: ast.Module) -> set[str]:
    tc_names: set[str] = set()
    runtime_imported: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING":
            for sub in ast.walk(node):
                if isinstance(sub, ast.ImportFrom):
                    for alias in sub.names:
                        tc_names.add(alias.asname or alias.name)
                elif isinstance(sub, ast.Import):
                    for alias in sub.names:
                        tc_names.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                runtime_imported.add(alias.asname or alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                runtime_imported.add(alias.asname or alias.name)
    return tc_names - runtime_imported


def test_no_runtime_references_to_type_checking_only_imports() -> None:
    violations: list[str] = []
    for path in sorted(APP_ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        tc_only = _collect_type_checking_only_names(tree)
        if not tc_only:
            continue
        rel = path.relative_to(APP_ROOT.parent)
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            local_bound: set[str] = set()
            for sub in ast.walk(node):
                if isinstance(sub, ast.ImportFrom):
                    for alias in sub.names:
                        local_bound.add(alias.asname or alias.name)
                elif isinstance(sub, ast.Import):
                    for alias in sub.names:
                        local_bound.add(alias.asname or alias.name)
                elif isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store):
                    local_bound.add(sub.id)
            for stmt in node.body:
                for sub in ast.walk(stmt):
                    if (
                        isinstance(sub, ast.Name)
                        and isinstance(sub.ctx, ast.Load)
                        and sub.id in tc_only
                        and sub.id not in local_bound
                    ):
                        violations.append(f"{rel}:{sub.lineno} in {node.name}: {sub.id}")
    assert violations == [], "TYPE_CHECKING-only imports referenced at runtime:\n" + "\n".join(violations)
