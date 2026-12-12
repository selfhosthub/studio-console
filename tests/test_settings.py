# tests/test_settings.py
"""The settings template, the .env sync a console update proposes, and the editor's rules."""

from __future__ import annotations

from pathlib import Path

import pytest

from studio_console import settings as st
from studio_console.constants import DEPRECATED_HEADER
from studio_console.env import read_env, write_env

TEMPLATE = Path(__file__).parent.parent / "templates" / ".env.example"

SAMPLE = """\
# === NGINX ===

# Host port nginx listens on.
# Values: port. Default: 80.
SHS_NGINX_PORT=80

# === API SETTINGS ===

# Largest upload the API accepts, in MB.
# Values: integer 1 or more. Default: 1024.
SHS_MAX_UPLOAD_SIZE_MB=1024
# Log detail.
# Values: one of: DEBUG, INFO, WARNING. Default: INFO.
SHS_LOG_LEVEL=WARNING
# ComfyUI address, when ComfyUI runs elsewhere.
# Values: URL. Default: none.
# SHS_COMFYUI_URL=http://comfyui:8188
"""


def _by_key(text: str = SAMPLE) -> dict[str, st.Setting]:
    return {s.key: s for s in st.parse_template(text)}


def test_parse_reads_section_help_rule_and_default():
    s = _by_key()["SHS_MAX_UPLOAD_SIZE_MB"]
    assert (s.section, s.help, s.values, s.default, s.value) == (
        "API SETTINGS",
        ["Largest upload the API accepts, in MB."],
        "integer 1 or more",
        "1024",
        "1024",
    )
    assert _by_key()["SHS_COMFYUI_URL"].optional


@pytest.mark.parametrize(
    ("key", "value", "ok"),
    [
        ("SHS_NGINX_PORT", "8080", True),
        ("SHS_NGINX_PORT", "70000", False),
        ("SHS_NGINX_PORT", "eighty", False),
        ("SHS_MAX_UPLOAD_SIZE_MB", "0", False),
        ("SHS_MAX_UPLOAD_SIZE_MB", "", True),
        ("SHS_LOG_LEVEL", "INFO", True),
        ("SHS_LOG_LEVEL", "info", False),
        ("SHS_COMFYUI_URL", "comfyui:8188", False),
        ("SHS_COMFYUI_URL", "", True),
    ],
)
def test_check_value(key, value, ok):
    assert (st.check_value(_by_key()[key], value) is None) is ok


def test_db_credentials_and_encryption_key_are_read_only():
    for key in (
        "SHS_CREDENTIAL_ENCRYPTION_KEY",
        "POSTGRES_PASSWORD",
        "SHS_DATABASE_URL",
        "SHS_DATABASE_APP_URL",
    ):
        assert st.is_read_only(key), key
    assert not st.is_read_only("SHS_MAX_UPLOAD_SIZE_MB")


def test_other_secrets_are_editable():
    for key in ("SHS_STRIPE_SECRET_KEY", "SHS_STRIPE_WEBHOOK_SECRET", "SHS_JWT_SECRET_KEY", "SHS_WORKER_SHARED_SECRET", "CLOUDFLARE_API_TOKEN"):
        assert not st.is_read_only(key), key


def test_secret_prompt_hides_current_value_and_enter_keeps_it(monkeypatch, capsys):
    setting = st.Setting("SHS_STRIPE_SECRET_KEY", "BILLING", optional=True)
    seen = []
    monkeypatch.setattr(st, "_prompt", lambda prompt, default="": seen.append(default) or "")
    pending = {}
    st._edit_setting(setting, {"SHS_STRIPE_SECRET_KEY": "sk_test_abcdef"}, pending)
    assert seen == [""]
    assert "sk_test_abcdef" not in capsys.readouterr().out
    assert pending == {}


def test_secret_prompt_takes_new_value(monkeypatch):
    setting = st.Setting("SHS_STRIPE_WEBHOOK_SECRET", "BILLING", optional=True)
    monkeypatch.setattr(st, "_prompt", lambda prompt, default="": "whsec_new")
    pending = {}
    st._edit_setting(setting, {}, pending)
    assert pending == {"SHS_STRIPE_WEBHOOK_SECRET": "whsec_new"}


def test_sync_adds_missing_setting_under_its_section_and_keeps_values():
    env = "# === NGINX ===\n\nSHS_NGINX_PORT=8080\n\n# === API SETTINGS ===\n\nSHS_LOG_LEVEL=DEBUG\n"
    missing, retire = st.plan_env_sync(env, st.parse_template(SAMPLE))
    assert [s.key for s in missing] == ["SHS_MAX_UPLOAD_SIZE_MB"]
    assert retire == []
    out = st.apply_env_sync(env, missing, retire)
    lines = out.splitlines()
    assert lines.index("SHS_MAX_UPLOAD_SIZE_MB=1024") > lines.index("# === API SETTINGS ===")
    assert "# Values: integer 1 or more. Default: 1024." in lines
    assert "SHS_NGINX_PORT=8080" in lines and "SHS_LOG_LEVEL=DEBUG" in lines


def test_sync_adds_nginx_bind_from_the_tunnel_token():
    template = st.parse_template("# === NGINX ===\n\n# Values: 127.0.0.1 or 0.0.0.0. Default: 127.0.0.1.\nSHS_NGINX_BIND=127.0.0.1\n")
    tunnel, _ = st.plan_env_sync("CLOUDFLARE_TUNNEL_TOKEN=abc\n", template)
    direct, _ = st.plan_env_sync("CLOUDFLARE_TUNNEL_TOKEN=\n", template)
    assert [(s.key, s.value) for s in tunnel] == [("SHS_NGINX_BIND", "127.0.0.1")]
    assert [(s.key, s.value) for s in direct] == [("SHS_NGINX_BIND", "0.0.0.0")]


def test_sync_skips_a_setting_the_operator_commented_out():
    env = "# === API SETTINGS ===\n# SHS_MAX_UPLOAD_SIZE_MB=1024\nSHS_LOG_LEVEL=INFO\nSHS_NGINX_PORT=80\n"
    missing, _ = st.plan_env_sync(env, st.parse_template(SAMPLE))
    assert missing == []


def test_retired_setting_moves_once_and_an_uncommented_one_stays(monkeypatch):
    monkeypatch.setitem(st.RETIRED_SETTINGS, "SHS_OLD", "Retired in 1.10.0: replaced by SHS_NEW.")
    env = "SHS_NGINX_PORT=80\nSHS_MAX_UPLOAD_SIZE_MB=1024\nSHS_LOG_LEVEL=INFO\nSHS_OLD=7\n"
    missing, retire = st.plan_env_sync(env, st.parse_template(SAMPLE))
    assert retire == [("SHS_OLD", "7")]
    out = st.apply_env_sync(env, missing, retire)
    body, deprecated = out.split(DEPRECATED_HEADER)
    assert "SHS_OLD" not in body
    assert "# SHS_OLD=7" in deprecated and "Uncomment" in deprecated

    uncommented = out.replace("# SHS_OLD=7", "SHS_OLD=7")
    assert st.plan_env_sync(uncommented, st.parse_template(SAMPLE)) == ([], [])


def test_write_env_puts_new_keys_above_deprecated(tmp_path):
    env = tmp_path / ".env"
    env.write_text(f"A=1\n\n{DEPRECATED_HEADER}\n# OLD=2\n")
    write_env(env, {"B": "3"})
    lines = env.read_text().splitlines()
    assert lines.index("B=3") < lines.index(DEPRECATED_HEADER)
    assert oct(env.stat().st_mode & 0o777) == "0o600"


def test_seed_writes_the_template(tmp_path):
    env = tmp_path / ".env"
    st.seed_env(env)
    assert env.read_text() == TEMPLATE.read_text()
    assert oct(env.stat().st_mode & 0o777) == "0o600"


def test_every_template_setting_is_documented_and_its_value_fits():
    settings = st.parse_template(TEMPLATE.read_text())
    assert settings
    for s in settings:
        assert s.help, f"{s.key} has no description"
        assert s.values, f"{s.key} has no '# Values: ... Default: ....' line"
        if not s.optional and s.value:
            assert st.check_value(s, s.value) is None, f"{s.key}={s.value} breaks its own rule"


def test_template_carries_the_upload_limit():
    s = {x.key: x for x in st.parse_template(TEMPLATE.read_text())}["SHS_MAX_UPLOAD_SIZE_MB"]
    assert (s.value, s.default) == ("1024", "1024")


def test_retired_settings_are_not_in_the_template():
    keys = {s.key for s in st.parse_template(TEMPLATE.read_text())}
    assert not keys & set(st.RETIRED_SETTINGS)


def test_derived_files_render_from_env(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("SHS_NGINX_PORT=80\nCONSOLE_API_REPLICAS=2\nCONSOLE_UI_REPLICAS=1\n")
    files = st.derived_files(env)
    assert files[tmp_path / "docker-compose.override.yml"] is not None
    assert "api-2" in files[tmp_path / "nginx" / "studio.conf"]
    env.write_text("SHS_NGINX_PORT=80\n")
    assert st.derived_files(env)[tmp_path / "docker-compose.override.yml"] is None
    assert read_env(env) == {"SHS_NGINX_PORT": "80"}


def test_review_saves_only_on_yes_and_renders_nginx(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("SHS_NGINX_PORT=80\nSHS_MAX_UPLOAD_SIZE_MB=1024\n")
    (tmp_path / "nginx").mkdir()
    data = read_env(env)

    monkeypatch.setattr(st, "_interactive_yn", lambda *a, **k: False)
    assert not st._review_and_save(env, data, {"SHS_MAX_UPLOAD_SIZE_MB": "2048"})
    assert read_env(env)["SHS_MAX_UPLOAD_SIZE_MB"] == "1024"

    monkeypatch.setattr(st, "_interactive_yn", lambda *a, **k: True)
    assert st._review_and_save(env, data, {"SHS_NGINX_PORT": "8080"})
    assert read_env(env)["SHS_NGINX_PORT"] == "8080"
    assert (tmp_path / "nginx" / "studio.conf").exists()


def test_env_vars_doc_does_not_repeat_template_settings():
    import re

    doc = (Path(__file__).parent.parent / "docs" / "env-vars.md").read_text().partition("## API Tuning")[0]
    listed = set(re.findall(r"^\| `([A-Z][A-Z0-9_]*)` \|", doc, re.M))
    repeated = listed & {s.key for s in st.parse_template(TEMPLATE.read_text())}
    assert not repeated, f"documented in templates/.env.example, drop from docs/env-vars.md: {sorted(repeated)}"


def test_every_key_setup_writes_is_in_the_template():
    import re

    src = Path(__file__).parent.parent / "studio_console"
    pattern = re.compile(r'(?:set_env_value|_set)\([^,]+, *"([A-Z][A-Z0-9_]+)"|^\s+"([A-Z][A-Z0-9_]+)": ', re.M)
    written: set[str] = set()
    for path in [src / "wizard.py", *(src / "cloudflare").glob("*.py")]:
        for a, b in pattern.findall(path.read_text()):
            written.add(a or b)
    template = {s.key for s in st.parse_template(TEMPLATE.read_text())}
    assert not written - template, f"Setup writes these but the template lacks them: {sorted(written - template)}"
