# tests/test_nginx_template_contract.py
"""The bundled nginx template and the split renderer stream request bodies to the API uncapped
and forward the edge scheme."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from studio_console.wizard import _render_split_nginx_conf

TEMPLATE = Path(__file__).parent.parent / "nginx" / "studio.conf.template"
LOCATION_BLOCK = re.compile(r"location\s+([^{]+?)\s*\{([^}]*)\}")


def _sources() -> dict[str, str]:
    split = _render_split_nginx_conf("    server api:8000;", "    server ui:3000;", "app.example.com", "api.example.com")
    return {"template": TEMPLATE.read_text(), "split": split}


def _api_locations(text: str) -> list[tuple[str, str]]:
    return [
        (matcher, body)
        for matcher, body in LOCATION_BLOCK.findall(text)
        if "proxy_pass http://studio_api;" in body and matcher != "= /health"
    ]


@pytest.mark.parametrize("name", ["template", "split"])
def test_api_locations_do_not_cap_or_buffer_the_body(name: str) -> None:
    locations = _api_locations(_sources()[name])
    assert locations, f"{name} has no API location"
    for matcher, body in locations:
        assert re.search(r"client_max_body_size\s+0;", body), f"{name} {matcher} caps the body"
        assert re.search(r"proxy_request_buffering\s+off;", body), f"{name} {matcher} buffers the body"


@pytest.mark.parametrize("name", ["template", "split"])
def test_forwarded_proto_is_the_edge_scheme(name: str) -> None:
    text = _sources()[name]
    values = set(re.findall(r"proxy_set_header\s+X-Forwarded-Proto\s+(\$\w+);", text))
    assert values == {"$forwarded_proto"}, f"{name} sets X-Forwarded-Proto to {sorted(values)}"
    assert re.search(r"map\s+\$http_x_forwarded_proto\s+\$forwarded_proto\s*\{", text), f"{name} has no forwarded_proto map"
