"""Admin-managed global secrets stored next to the jobsearch config.

The portal applies these values to ``os.environ`` so the existing CLI and
workflow code keeps reading secrets from environment variables. Values saved
here take precedence over variables inherited from the shell.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Mapping

SECRET_FIELDS: tuple[tuple[str, str], ...] = (
    ("llm_api_key", "API key model"),
    ("brave_api_key", "Brave Search API key"),
    ("tavily_api_key", "Tavily API key"),
    ("gmail_app_password", "Gmail app password"),
    ("notion_token", "Notion token"),
)


def default_secrets_path(config_path: Path | str) -> Path:
    override = os.environ.get("JOBSEARCH_ADMIN_SECRETS_FILE", "").strip()
    if override:
        return Path(override).expanduser()
    return Path(config_path).expanduser().parent / "admin_secrets.json"


def env_names(cfg: Any) -> dict[str, str]:
    return {
        "llm_api_key": str(cfg.llm.api_key_env),
        "brave_api_key": str(cfg.search.brave_api_key_env),
        "tavily_api_key": str(cfg.search.tavily_api_key_env),
        "gmail_app_password": str(cfg.gmail.password_env),
        "notion_token": str(cfg.notion.token_env),
    }


def load(path: Path | str) -> dict[str, str]:
    target = Path(path).expanduser()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    allowed = {name for name, _label in SECRET_FIELDS}
    return {
        key: str(value).strip()
        for key, value in raw.items()
        if key in allowed and isinstance(value, str) and value.strip()
    }


def save(path: Path | str, values: Mapping[str, str]) -> None:
    target = Path(path).expanduser()
    allowed = {name for name, _label in SECRET_FIELDS}
    clean = {
        key: str(value).strip()
        for key, value in values.items()
        if key in allowed and isinstance(value, str) and value.strip()
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        dir=str(target.parent), prefix=".admin_secrets.", suffix=".tmp"
    )
    try:
        os.chmod(temporary, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(clean, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        os.replace(temporary, target)
        os.chmod(target, 0o600)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def apply_to_env(
    cfg: Any,
    values: Mapping[str, str],
    environ: Mapping[str, str] | None = None,
) -> dict[str, str]:
    target: Any = os.environ if environ is None else environ
    names = env_names(cfg)
    applied: dict[str, str] = {}
    for key, name in names.items():
        if not name:
            continue
        value = str(values.get(key, "") or "").strip()
        if value:
            target[name] = value
            applied[key] = name
    return applied


def _mask(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 4:
        return "••••"
    return f"••••{value[-4:]}"


def status(
    cfg: Any,
    values: Mapping[str, str],
    environ: Mapping[str, str] | None = None,
) -> list[dict[str, Any]]:
    source_env = os.environ if environ is None else environ
    names = env_names(cfg)
    rows: list[dict[str, Any]] = []
    for key, label in SECRET_FIELDS:
        name = names.get(key, "")
        effective = str(source_env.get(name, "") or "").strip() if name else ""
        from_file = bool(str(values.get(key, "") or "").strip())
        rows.append(
            {
                "key": key,
                "label": label,
                "env": name,
                "configured": bool(effective),
                "source": "file" if from_file else ("env" if effective else ""),
                "masked": _mask(effective),
            }
        )
    return rows
