"""``app.core.arq_worker`` imports every task module to register it.

A service that imported it (to enqueue a job, say) closed one import cycle
through every task: CodeQL flagged each new task. Enqueuing goes through
``app.core.arq_pool``; only the worker entry point and the admin status route
(which reads the worker's schedule) may import ``arq_worker``.
"""

from __future__ import annotations

import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
ALLOWED = {
    APP / "core" / "arq_worker.py",
    APP / "api" / "routes" / "admin_system_status.py",
}


def _imports_arq_worker(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0:
            if node.module == "app.core.arq_worker":
                return True
            if node.module == "app.core" and any(
                alias.name == "arq_worker" for alias in node.names
            ):
                return True
        if isinstance(node, ast.Import) and any(
            alias.name == "app.core.arq_worker" for alias in node.names
        ):
            return True
    return False


def test_only_the_entry_points_import_the_worker() -> None:
    offenders = sorted(
        str(path.relative_to(APP.parent))
        for path in APP.rglob("*.py")
        if path not in ALLOWED
        and APP / "tests" not in path.parents
        and _imports_arq_worker(ast.parse(path.read_text(encoding="utf-8")))
    )
    assert offenders == [], f"import app.core.arq_pool instead: {offenders}"


def test_arq_pool_imports_no_task() -> None:
    tree = ast.parse((APP / "core" / "arq_pool.py").read_text(encoding="utf-8"))
    modules = {
        node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
    }
    assert not {m for m in modules if m.startswith(("app.tasks", "app.features"))}
