"""Every backend service's compose command is one the image entrypoint runs.

The image's ENTRYPOINT (app/scripts/entrypoint.sh) dispatches on its first
argument. The outbox health checker was given ``python -m ...``: the
entrypoint rejected it (« Unknown command: python ») and exited 1, the
container crash-looped, Docker reported it unhealthy and the autoheal cron
restarted it every 5 minutes.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml  # type: ignore[import-untyped]

REPO = Path(__file__).resolve().parents[3]
ENTRYPOINT = REPO / "backend" / "app" / "scripts" / "entrypoint.sh"


class _ComposeLoader(yaml.SafeLoader):  # type: ignore[misc]
    """Accepts compose's own tags (``!reset``, ``!override``)."""


def _any_tag(loader: yaml.SafeLoader, _suffix: str, node: yaml.Node) -> Any:
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node)
    return loader.construct_scalar(node)


_ComposeLoader.add_multi_constructor("!", _any_tag)


def _compose_files() -> list[Path]:
    return sorted(REPO.glob("docker-compose*.yml"))


def _entrypoint_commands() -> set[str]:
    text = ENTRYPOINT.read_text(encoding="utf-8")
    return set(re.findall(r'^\s+"([a-z-]+)"\)\s*$', text, flags=re.MULTILINE))


def _services(path: Path) -> dict[str, dict[str, Any]]:
    data = yaml.load(path.read_text(encoding="utf-8"), Loader=_ComposeLoader)
    return (data or {}).get("services") or {}


def _is_backend(service: dict[str, Any]) -> bool:
    build = service.get("build")
    if isinstance(build, dict) and str(build.get("context", "")).rstrip("/") in {
        "./backend",
        "backend",
    }:
        return True
    return "/api:" in str(service.get("image") or "")


def test_backend_compose_commands_go_through_the_entrypoint() -> None:
    if not ENTRYPOINT.is_file() or not _compose_files():
        pytest.skip("the repository's compose files are not available here")
    known = _entrypoint_commands()
    assert {"api", "worker", "poller", "migrate", "run"} <= known

    files = {path: _services(path) for path in _compose_files()}
    # A service is a backend one if any file builds it from ./backend or runs
    # the api image (overrides only repeat its name).
    backend = {
        name
        for services in files.values()
        for name, service in services.items()
        if _is_backend(service or {})
    }
    assert "outbox-health-checker" in backend

    wrong = []
    for path, services in files.items():
        for name, service in services.items():
            command = (service or {}).get("command")
            if name not in backend or not command or (service or {}).get("entrypoint"):
                continue
            first = command[0] if isinstance(command, list) else command.split()[0]
            if first not in known:
                wrong.append(f"{path.name}: {name}: {command}")
    assert not wrong, f"commands the entrypoint rejects: {wrong}"
