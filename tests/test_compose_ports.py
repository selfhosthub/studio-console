# tests/test_compose_ports.py

"""The bundled compose file publishes only nginx on every interface; every other port binds 127.0.0.1."""

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
COMPOSE = REPO_ROOT / "docker-compose.yml"
PUBLIC_SERVICES = {"nginx"}


def _published_ports() -> list[tuple[str, str]]:
    """(service, port spec) for every entry under a service's ports: list."""
    out: list[tuple[str, str]] = []
    service = ""
    in_ports = False
    for line in COMPOSE.read_text().splitlines():
        if m := re.match(r"^  ([A-Za-z0-9_-]+):\s*$", line):
            service, in_ports = m.group(1), False
            continue
        if re.match(r"^    ports:\s*$", line):
            in_ports = True
            continue
        if in_ports:
            if m := re.match(r'^\s+-\s+"?([^"#]+?)"?\s*(#.*)?$', line):
                out.append((service, m.group(1)))
            elif line.strip() and not line.strip().startswith("#"):
                in_ports = False
    return out


def test_compose_publishes_ports():
    services = {s for s, _ in _published_ports()}
    assert {"postgres", "api", "nginx"} <= services


def test_only_nginx_is_published_on_every_interface():
    exposed = [(s, p) for s, p in _published_ports() if s not in PUBLIC_SERVICES and not p.startswith("127.0.0.1:")]
    assert not exposed, f"ports published beyond localhost: {exposed}"
