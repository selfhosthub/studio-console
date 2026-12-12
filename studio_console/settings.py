# studio_console/settings.py
"""Operator settings: the bundled template, the .env sync on update, derived files, the editor."""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from urllib.parse import urlparse

from .constants import DEPRECATED_HEADER, DEPRECATED_NOTE, RETIRED_SETTINGS
from .env import (
    _env_example_path,
    _is_secret_key,
    _package_root,
    detect_shape,
    mask_value,
    nginx_bind,
    read_env,
    write_env,
    write_secret_text,
)
from .tui import (
    NavBack,
    NavExit,
    _bold,
    _cyan,
    _dim,
    _green,
    _red,
    _yellow,
    _interactive_single,
    _interactive_yn,
    _prompt,
    fatal,
    info,
    ok,
    warn,
)

_SECTION_RE = re.compile(r"^# === (.+?) ===$")
_KEY_RE = re.compile(r"^(#\s?)?([A-Z][A-Z0-9_]*)=(.*)$")
_VALUES_RE = re.compile(r"^# Values: (.+?)\. Default: (.*)\.$")
_INT_RANGE_RE = re.compile(r"^integer (-?\d+) to (-?\d+)$")
_INT_MIN_RE = re.compile(r"^integer (-?\d+) or more$")
_NUM_MIN_RE = re.compile(r"^number (-?\d+(?:\.\d+)?) or more$")

# Keys that carry the database password inside a URL
_LOCKED_KEYS = {"SHS_DATABASE_URL", "SHS_DATABASE_APP_URL", "POSTGRES_PASSWORD", "SHS_CREDENTIAL_ENCRYPTION_KEY"}
RESTART_NOTE = "Studio may need to be restarted for the change to take effect (Services → Restart all)."


@dataclass
class Setting:
    key: str
    section: str
    help: list[str] = field(default_factory=list)
    values: str = ""
    default: str = ""
    value: str = ""
    optional: bool = False


def parse_template(text: str) -> list[Setting]:
    """Settings in template order, with their help, value rule and default."""
    settings: list[Setting] = []
    section = ""
    comments: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            comments = []
            continue
        if m := _SECTION_RE.match(stripped):
            section = m.group(1)
            comments = []
            continue
        if (m := _KEY_RE.match(stripped)) and section:
            setting = Setting(m.group(2), section, value=m.group(3), optional=bool(m.group(1)))
            for c in comments:
                if v := _VALUES_RE.match(c):
                    setting.values, setting.default = v.group(1), v.group(2)
                else:
                    setting.help.append(c.lstrip("#").strip())
            settings.append(setting)
            comments = []
            continue
        if stripped.startswith("#"):
            comments.append(stripped)
    return settings


def load_template() -> tuple[str, list[Setting]] | None:
    path = _env_example_path()
    if path is None:
        return None
    text = path.read_text()
    return text, parse_template(text)


def is_read_only(key: str) -> bool:
    """The database credentials and the encryption key are set by Setup only."""
    return key in _LOCKED_KEYS


def check_value(setting: Setting, value: str) -> str | None:
    """None when *value* fits the setting's rule, else the reason it does not."""
    if value == "":
        return "a value is required" if setting.default == "none" and not setting.optional else None
    if "\n" in value:
        return "must be one line"
    rule = setting.values
    if rule in ("integer", "port") or rule.startswith("integer "):
        try:
            n = int(value)
        except ValueError:
            return "must be a whole number"
        if rule == "port" and not 1 <= n <= 65535:
            return "must be a port, 1 to 65535"
        if m := _INT_RANGE_RE.match(rule):
            lo, hi = int(m.group(1)), int(m.group(2))
            if not lo <= n <= hi:
                return f"must be {lo} to {hi}"
        if (m := _INT_MIN_RE.match(rule)) and n < int(m.group(1)):
            return f"must be {m.group(1)} or more"
        return None
    if m := _NUM_MIN_RE.match(rule):
        try:
            x = float(value)
        except ValueError:
            return "must be a number"
        return None if x >= float(m.group(1)) else f"must be {m.group(1)} or more"
    if rule == "true or false":
        return None if value in ("true", "false") else "must be true or false"
    if rule.startswith("one of: "):
        choices = [c.strip() for c in rule[len("one of: "):].split(",")]
        return None if value in choices else f"must be one of: {', '.join(choices)}"
    if rule == "URL":
        return None if _is_url(value) else "must be a URL, like https://example.com"
    if rule == "URLs, comma separated":
        bad = [u for u in value.split(",") if not _is_url(u.strip())]
        return None if not bad else f"not a URL: {bad[0].strip()}"
    if rule == "path":
        return None if value.startswith("/") else "must be an absolute path, starting with /"
    return None


def _is_url(value: str) -> bool:
    parsed = urlparse(value)
    return bool(parsed.scheme and parsed.netloc)


# ---------------------------------------------------------------------------
# .env sync on console update
# ---------------------------------------------------------------------------


def _split_deprecated(lines: list[str]) -> tuple[list[str], list[str]]:
    if DEPRECATED_HEADER in lines:
        at = lines.index(DEPRECATED_HEADER)
        return lines[:at], lines[at:]
    return lines, []


def _mentioned_keys(lines: list[str]) -> set[str]:
    """Every key a line sets, commented out or not."""
    return {m.group(2) for line in lines if (m := _KEY_RE.match(line.strip()))}


def _active_keys(lines: list[str]) -> dict[str, int]:
    return {
        m.group(2): i
        for i, line in enumerate(lines)
        if (m := _KEY_RE.match(line.strip())) and not m.group(1)
    }


def plan_env_sync(env_text: str, settings: list[Setting]) -> tuple[list[Setting], list[tuple[str, str]]]:
    """(settings to add, (key, value) to retire) for an existing .env."""
    body, deprecated = _split_deprecated(env_text.splitlines())
    known = _mentioned_keys(body) | _mentioned_keys(deprecated)
    active = _active_keys(body)
    values = {k: body[i].strip().partition("=")[2] for k, i in active.items()}
    missing = [
        replace(s, value=nginx_bind(values)) if s.key == "SHS_NGINX_BIND" else s
        for s in settings
        if not s.optional and s.key not in known
    ]
    retire = [
        (key, body[i].strip().partition("=")[2])
        for key, i in active.items()
        if key in RETIRED_SETTINGS
    ]
    return missing, retire


def apply_env_sync(env_text: str, missing: list[Setting], retire: list[tuple[str, str]]) -> str:
    """The .env text with *missing* added under their sections and *retire* moved to deprecated."""
    body, deprecated = _split_deprecated(env_text.splitlines())
    retired_keys = {k for k, _ in retire}
    body = [
        line
        for line in body
        if not ((m := _KEY_RE.match(line.strip())) and not m.group(1) and m.group(2) in retired_keys)
    ]
    for setting in missing:
        block = [f"# {h}" for h in setting.help]
        if setting.values:
            block.append(f"# Values: {setting.values}. Default: {setting.default}.")
        block.append(f"{setting.key}={setting.value}")
        header = f"# === {setting.section} ==="
        if header in body:
            at = body.index(header) + 1
            while at < len(body) and not _SECTION_RE.match(body[at].strip()):
                at += 1
            while at > 0 and not body[at - 1].strip():
                at -= 1
            body[at:at] = ["", *block]
        else:
            while body and not body[-1].strip():
                body.pop()
            body += ["", header, "", *block]
    if retire and not deprecated:
        while body and not body[-1].strip():
            body.pop()
        deprecated = ["", DEPRECATED_HEADER, *DEPRECATED_NOTE.splitlines()]
    for key, value in retire:
        deprecated += ["", f"# {RETIRED_SETTINGS[key]}", f"# {key}={value}"]
    return "\n".join(body + deprecated).rstrip("\n") + "\n"


def sync_env(env_file: Path) -> None:
    """Propose new settings and retired-setting moves; write only on the operator's yes."""
    template = load_template()
    if template is None:
        return
    _, settings = template
    text = env_file.read_text()
    missing, retire = plan_env_sync(text, settings)
    if not missing and not retire:
        return
    print(f"\n{_bold('This console has setting changes for .env')}\n")
    if missing:
        print(f"  {_green('New settings, added with their default:')}")
        for s in missing:
            print(f"    {_green('+ ' + s.key + '=' + mask_value(s.key, s.value))}")
            if s.help:
                print(f"      {_dim(s.help[0])}")
        print()
    if retire:
        print(f"  {_yellow('Retired settings, commented out and moved under ' + DEPRECATED_HEADER + ':')}")
        for key, value in retire:
            print(f"    {_yellow(key + '=' + mask_value(key, value) + '  becomes  # ' + key + '=' + mask_value(key, value))}")
            print(f"      {_dim(RETIRED_SETTINGS[key])}")
        print()
    print("  Existing values are not changed.\n")
    if _interactive_yn("Apply these changes to .env?", default=True, nav=False):
        write_secret_text(env_file, apply_env_sync(text, missing, retire))
        ok(f"Updated {env_file}")
        warn(RESTART_NOTE)
    else:
        warn("Left .env unchanged; Studio uses its built-in defaults. You will be asked again.")


# ---------------------------------------------------------------------------
# Derived files: rendered from .env and the bundled templates
# ---------------------------------------------------------------------------


def derived_files(env_file: Path) -> dict[Path, str | None]:
    """Each derived file's wanted content; None means the file should not exist."""
    from .wizard import SetupState, _render_override_and_nginx

    studio_dir = env_file.parent
    conf, override, _ = _render_override_and_nginx(SetupState(env_file))
    return {
        studio_dir / "docker-compose.yml": (_package_root() / "docker-compose.yml").read_text(),
        studio_dir / "nginx" / "studio.conf": conf,
        studio_dir / "docker-compose.override.yml": override,
    }


def _current(path: Path) -> str | None:
    return path.read_text() if path.exists() else None


def sync_derived_files(env_file: Path) -> None:
    """Show what an updated console would render differently, and write it on the operator's yes."""
    if detect_shape(env_file) not in (None, "split"):
        return
    if not (env_file.parent / "nginx" / "studio.conf").exists():
        return
    changed = {p: c for p, c in derived_files(env_file).items() if _current(p) != c}
    if not changed:
        return
    print(f"\n{_bold('This console renders these files differently:')}\n")
    for path, wanted in changed.items():
        diff = difflib.unified_diff(
            (_current(path) or "").splitlines(keepends=True),
            (wanted or "").splitlines(keepends=True),
            fromfile=f"{path.name} (current)",
            tofile=f"{path.name} (new)" if wanted is not None else f"{path.name} (removed)",
        )
        print("".join(_color_diff_line(line) for line in diff))
    if _interactive_yn("Write these files?", default=True, nav=False):
        write_derived(changed)
        warn(RESTART_NOTE)
    else:
        warn("Kept the current files. You will be asked again.")


def _color_diff_line(line: str) -> str:
    if line.startswith(("+++", "---")):
        return _bold(line.rstrip("\n")) + "\n"
    if line.startswith("+"):
        return _green(line.rstrip("\n")) + "\n"
    if line.startswith("-"):
        return _red(line.rstrip("\n")) + "\n"
    if line.startswith("@@"):
        return _cyan(line.rstrip("\n")) + "\n"
    return line


def write_derived(files: dict[Path, str | None]) -> None:
    for path, content in files.items():
        if content is None:
            if path.exists():
                path.unlink()
                ok(f"Removed {path.name}")
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        ok(f"Wrote {path.name}")


def sync_install(env_file: Path) -> None:
    """Run before Studio is started, stopped or inspected from the host."""
    if not env_file.exists():
        fatal(f"No .env found at {env_file}. Run studio-console first.")
    sync_env(env_file)
    sync_derived_files(env_file)


def seed_env(env_file: Path) -> None:
    """Start a new .env from the template, so install writes every setting with its comment."""
    template = load_template()
    if env_file.exists() or template is None:
        return
    write_secret_text(env_file, template[0])


# ---------------------------------------------------------------------------
# Settings editor
# ---------------------------------------------------------------------------

# Settings that feed nginx/studio.conf or docker-compose.override.yml
_DERIVED_INPUTS = {
    "SHS_NGINX_PORT",
    "SHS_PUBLIC_BASE_URL",
    "CONSOLE_PUBLIC_API_BASE_URL",
    "CONSOLE_API_REPLICAS",
    "CONSOLE_UI_REPLICAS",
    "CONSOLE_AUDIO_GPU_DEVICE",
    "CONSOLE_COMPONENTS",
}


def _sections(settings: list[Setting], data: dict[str, str]) -> dict[str, list[Setting]]:
    sections: dict[str, list[Setting]] = {}
    for s in settings:
        sections.setdefault(s.section, []).append(s)
    known = {s.key for s in settings}
    other = [Setting(k, "OTHER", value=v) for k, v in data.items() if k not in known]
    if other:
        sections["OTHER"] = other
    return sections


def _show(key: str, value: str) -> str:
    return mask_value(key, value) if value else _dim("(not set)")


def settings_editor(env_file: Path) -> None:
    """View and edit .env; nothing is written until the operator reviews and confirms."""
    template = load_template()
    if template is None:
        warn("The settings template is missing from this console install.")
        return
    _, settings = template
    data = read_env(env_file)
    pending: dict[str, str] = {}
    sections = _sections(settings, data)
    names = list(sections)

    while True:
        review = f"Review and save ({len(pending)} change{'s' if len(pending) != 1 else ''})"
        options = names + ([review] if pending else []) + ["Done"]
        try:
            idx = _interactive_single("Settings", options, nav=False)
        except (NavBack, NavExit):
            idx = len(options) - 1
        choice = options[idx]
        if choice == "Done":
            if pending and not _interactive_yn(
                f"Discard {len(pending)} unsaved change(s)?", default=False, nav=False
            ):
                continue
            return
        if choice == review:
            if _review_and_save(env_file, data, pending):
                data = read_env(env_file)
                pending = {}
            continue
        _edit_section(sections[choice], data, pending)


def _edit_section(section: list[Setting], data: dict[str, str], pending: dict[str, str]) -> None:
    while True:
        options = []
        for s in section:
            value = pending.get(s.key, data.get(s.key, ""))
            mark = " *" if s.key in pending else ""
            lock = f"  {_dim('locked, set in Setup')}" if is_read_only(s.key) else ""
            options.append(f"{s.key:36s} {_show(s.key, value)}{mark}{lock}")
        try:
            idx = _interactive_single("Pick a setting to change", options)
        except (NavBack, NavExit):
            return
        setting = section[idx]
        if is_read_only(setting.key):
            info(f"{setting.key} is set by Setup and is not editable here.")
            continue
        _edit_setting(setting, data, pending)


def _edit_setting(setting: Setting, data: dict[str, str], pending: dict[str, str]) -> None:
    print()
    for line in setting.help:
        print(f"  {line}")
    if setting.values:
        print(f"  {_dim(f'Values: {setting.values}. Default: {setting.default}.')}")
    current = pending.get(setting.key, data.get(setting.key, ""))
    secret = _is_secret_key(setting.key)
    if secret:
        print(f"  Current: {_show(setting.key, current)}")
    while True:
        value = _prompt(f"{setting.key} (Enter keeps it)", "" if secret else current) or current
        reason = check_value(setting, value)
        if reason is None:
            break
        warn(f"{setting.key} {reason}")
    if value == data.get(setting.key, ""):
        pending.pop(setting.key, None)
    else:
        pending[setting.key] = value


def _review_and_save(env_file: Path, data: dict[str, str], pending: dict[str, str]) -> bool:
    print(f"\n{_bold('Changes to .env')}")
    for key, new in pending.items():
        print(f"  {key}: {_show(key, data.get(key, ''))} → {_show(key, new)}")
    rerender = bool(_DERIVED_INPUTS & set(pending))
    if rerender:
        print(f"  {_dim('nginx/studio.conf and docker-compose.override.yml are rendered again from these values.')}")
    if not _interactive_yn("Save these changes?", default=True, nav=False):
        return False
    write_env(env_file, pending)
    ok(f"Saved {env_file}")
    if rerender and detect_shape(env_file) in (None, "split"):
        write_derived(derived_files(env_file))
    warn(RESTART_NOTE)
    return True
