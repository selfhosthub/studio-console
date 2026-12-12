# tests/test_compose_ports.py

"""The bundled compose file binds every published port to 127.0.0.1; nginx takes SHS_NGINX_BIND, default 127.0.0.1."""

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
COMPOSE = REPO_ROOT / "docker-compose.yml"
NGINX_BIND = "${SHS_NGINX_BIND:-127.0.0.1}:"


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


def test_every_port_binds_localhost_or_the_nginx_bind():
    exposed = [
        (s, p)
        for s, p in _published_ports()
        if not p.startswith("127.0.0.1:") and not (s == "nginx" and p.startswith(NGINX_BIND))
    ]
    assert not exposed, f"ports published beyond localhost: {exposed}"
