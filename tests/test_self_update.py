# tests/test_self_update.py
"""In-container self-update: baked-version probe and the uv update path."""

import json
import shutil

from studio_console import commands


class TestBakedConsoleVersion:
    def test_reads_tag_from_release_json(self, tmp_path):
        p = tmp_path / "release.json"
        p.write_text(json.dumps({"tag_name": "v1.6.0"}))
        assert commands._baked_console_version(p) == "1.6.0"

    def test_missing_file_is_empty(self, tmp_path):
        assert commands._baked_console_version(tmp_path / "absent.json") == ""

    def test_malformed_json_is_empty(self, tmp_path):
        p = tmp_path / "release.json"
        p.write_text("not json")
        assert commands._baked_console_version(p) == ""


RELEASES = [
    {"version": "1.10.2", "tag": "v1.10.2", "notes": "## Fixes\n- newest"},
    {"version": "1.10.1", "tag": "v1.10.1", "notes": "older"},
]


def _wire(monkeypatch, pick=0, confirm=True, uv=True):
    calls = []
    monkeypatch.setattr(commands, "run", lambda cmd, **kw: calls.append(cmd))
    monkeypatch.setattr(commands, "_console_releases", lambda: RELEASES)
    monkeypatch.setattr(commands, "_interactive_single", lambda *a, **k: pick)
    monkeypatch.setattr(commands, "_interactive_yn", lambda *a, **k: confirm)
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/local/bin/uv" if uv else None)
    return calls


UV_1102 = [
    "uv", "tool", "install", "--force",
    "https://github.com/selfhosthub/studio-console/releases/download/v1.10.2/studio_console-1.10.2-py3-none-any.whl",
]


class TestContainerSelfUpdate:
    def test_installs_the_picked_version_via_uv(self, monkeypatch):
        calls = _wire(monkeypatch)
        commands.cmd_self_update("container")
        assert UV_1102 in calls

    def test_runpod_takes_same_path(self, monkeypatch):
        calls = _wire(monkeypatch)
        commands.cmd_self_update("runpod")
        assert UV_1102 in calls

    def test_no_uv_means_no_update_attempt(self, monkeypatch):
        calls = _wire(monkeypatch, uv=False)
        commands.cmd_self_update("container")
        assert calls == []


class TestHostSelfUpdate:
    def test_declining_installs_nothing(self, monkeypatch):
        calls = _wire(monkeypatch, confirm=False)
        monkeypatch.setattr(commands, "_detect_install_method", lambda: "uv")
        commands.cmd_self_update("host")
        assert calls == []

    def test_an_older_version_can_be_picked(self, monkeypatch):
        calls = _wire(monkeypatch, pick=1)
        monkeypatch.setattr(commands, "_detect_install_method", lambda: "uv")
        monkeypatch.setattr("studio_console.__version__", "1.10.2")
        commands.cmd_self_update("host")
        assert calls[-1][-1].endswith("/v1.10.1/studio_console-1.10.1-py3-none-any.whl")

    def test_pip_pins_the_version_and_skips_its_cache(self, monkeypatch):
        calls = _wire(monkeypatch)
        monkeypatch.setattr(commands, "_detect_install_method", lambda: "pip")
        commands.cmd_self_update("host")
        assert calls[-1][-2:] == ["--no-cache-dir", "studio-console==1.10.2"]

    def test_no_release_list_installs_nothing(self, monkeypatch):
        calls = _wire(monkeypatch)
        monkeypatch.setattr(commands, "_console_releases", lambda: [])
        monkeypatch.setattr(commands, "_detect_install_method", lambda: "uv")
        commands.cmd_self_update("host")
        assert calls == []
