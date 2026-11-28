"""Configuration for the jobsearch CLI.

The file is TOML, by default at ``~/.config/jobsearch/config.toml`` (honouring
``XDG_CONFIG_HOME`` and ``JOBSEARCH_CONFIG``). Secrets are never stored there:
an API key is read from the environment variable named by ``api_key_env``.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python < 3.11
    tomllib = None  # type: ignore[assignment]

from .errors import ConfigError


@dataclass
class LLMConfig:
    base_url: str = "https://api.openai.com/v1"
    api_key_env: str = "OPENAI_API_KEY"
    model: str = "gpt-4o-mini"
    temperature: float = 0.2
    max_tokens: int = 8192
    timeout: float = 120.0


@dataclass
class SearchConfig:
    provider: str = "duckduckgo"
    api_key_env: str = "SEARCH_API_KEY"


@dataclass
class TexConfig:
    cv_engine: str = "lualatex"
    cover_engine: str = "xelatex"


@dataclass
class UIConfig:
    auto_approve_allowlisted: bool = False


@dataclass
class GmailConfig:
    username: str = ""
    password_env: str = "GMAIL_APP_PASSWORD"
    mailbox: str = "[Gmail]/All Mail"
    host: str = "imap.gmail.com"


@dataclass
class NotionConfig:
    token_env: str = "NOTION_TOKEN"
    version: str = "2022-06-28"
    base_url: str = "https://api.notion.com/v1"


@dataclass
class Config:
    path: Path
    llm: LLMConfig = field(default_factory=LLMConfig)
    search: SearchConfig = field(default_factory=SearchConfig)
    tex: TexConfig = field(default_factory=TexConfig)
    ui: UIConfig = field(default_factory=UIConfig)
    gmail: GmailConfig = field(default_factory=GmailConfig)
    notion: NotionConfig = field(default_factory=NotionConfig)

    def api_key(self) -> str:
        return os.environ.get(self.llm.api_key_env, "")

    def search_api_key(self) -> str:
        return os.environ.get(self.search.api_key_env, "")

    def gmail_password(self) -> str:
        return os.environ.get(self.gmail.password_env, "")

    def notion_token(self) -> str:
        return os.environ.get(self.notion.token_env, "")


def default_config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    root = Path(base) if base else Path.home() / ".config"
    return root / "jobsearch" / "config.toml"


def _build(section: str, cls: type, data: Any) -> Any:
    if not isinstance(data, dict):
        raise ConfigError(f"[{section}] harus berupa tabel TOML")
    allowed = {item.name for item in fields(cls)}
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise ConfigError(
            f"field tidak dikenal di [{section}]: {', '.join(unknown)}",
            hint=f"field yang valid: {', '.join(sorted(allowed))}",
        )
    try:
        return cls(**data)
    except TypeError as exc:
        raise ConfigError(f"nilai [{section}] tidak valid: {exc}") from exc


def _apply_env(cfg: Config) -> None:
    mapping = {
        "JOBSEARCH_BASE_URL": (cfg.llm, "base_url"),
        "JOBSEARCH_MODEL": (cfg.llm, "model"),
        "JOBSEARCH_API_KEY_ENV": (cfg.llm, "api_key_env"),
        "JOBSEARCH_TEMPERATURE": (cfg.llm, "temperature"),
        "JOBSEARCH_MAX_TOKENS": (cfg.llm, "max_tokens"),
        "JOBSEARCH_TIMEOUT": (cfg.llm, "timeout"),
        "JOBSEARCH_SEARCH_PROVIDER": (cfg.search, "provider"),
        "JOBSEARCH_SEARCH_API_KEY_ENV": (cfg.search, "api_key_env"),
        "JOBSEARCH_CV_ENGINE": (cfg.tex, "cv_engine"),
        "JOBSEARCH_COVER_ENGINE": (cfg.tex, "cover_engine"),
        "JOBSEARCH_GMAIL_USER": (cfg.gmail, "username"),
        "JOBSEARCH_GMAIL_PASSWORD_ENV": (cfg.gmail, "password_env"),
        "JOBSEARCH_GMAIL_MAILBOX": (cfg.gmail, "mailbox"),
        "JOBSEARCH_GMAIL_HOST": (cfg.gmail, "host"),
        "JOBSEARCH_NOTION_TOKEN_ENV": (cfg.notion, "token_env"),
        "JOBSEARCH_NOTION_VERSION": (cfg.notion, "version"),
        "JOBSEARCH_NOTION_BASE_URL": (cfg.notion, "base_url"),
    }
    for name, (obj, attr) in mapping.items():
        value = os.environ.get(name)
        if value is None or value == "":
            continue
        current = getattr(obj, attr)
        try:
            if isinstance(current, bool):
                setattr(obj, attr, value.strip().lower() in {"1", "true", "yes", "on"})
            elif isinstance(current, int):
                setattr(obj, attr, int(value))
            elif isinstance(current, float):
                setattr(obj, attr, float(value))
            else:
                setattr(obj, attr, value)
        except ValueError as exc:
            raise ConfigError(
                f"{name} harus bertipe {type(current).__name__}, bukan {value!r}"
            ) from exc


def validate(cfg: Config) -> Config:
    if not cfg.llm.base_url.startswith(("http://", "https://")):
        raise ConfigError("llm.base_url harus diawali http:// atau https://")
    if not cfg.llm.model.strip():
        raise ConfigError("llm.model tidak boleh kosong")
    if not 0 <= cfg.llm.temperature <= 2:
        raise ConfigError("llm.temperature harus di antara 0 dan 2")
    if cfg.llm.max_tokens <= 0:
        raise ConfigError("llm.max_tokens harus lebih dari 0")
    if cfg.llm.timeout <= 0:
        raise ConfigError("llm.timeout harus lebih dari 0")
    if not cfg.search.provider.strip():
        raise ConfigError("search.provider tidak boleh kosong")
    if not cfg.gmail.host.strip():
        raise ConfigError("gmail.host tidak boleh kosong")
    if not cfg.notion.base_url.startswith(("http://", "https://")):
        raise ConfigError("notion.base_url harus diawali http:// atau https://")
    return cfg


def load(path: str | Path | None = None) -> Config:
    raw_path = path or os.environ.get("JOBSEARCH_CONFIG") or default_config_path()
    config_path = Path(raw_path).expanduser()
    data: dict[str, Any] = {}
    if config_path.exists():
        if tomllib is None:
            raise ConfigError(
                "membaca config TOML butuh Python 3.11+ (modul tomllib)",
                hint="Pakai Python 3.11+ atau jalankan dengan config default.",
            )
        try:
            data = tomllib.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError) as exc:
            raise ConfigError(f"gagal membaca {config_path}: {exc}") from exc
        if not isinstance(data, dict):
            raise ConfigError(f"config {config_path} bukan tabel TOML")
    cfg = Config(
        path=config_path,
        llm=_build("llm", LLMConfig, data.get("llm", {})),
        search=_build("search", SearchConfig, data.get("search", {})),
        tex=_build("tex", TexConfig, data.get("tex", {})),
        ui=_build("ui", UIConfig, data.get("ui", {})),
        gmail=_build("gmail", GmailConfig, data.get("gmail", {})),
        notion=_build("notion", NotionConfig, data.get("notion", {})),
    )
    _apply_env(cfg)
    return validate(cfg)


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    text = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{text}"'


def dump(cfg: Config) -> str:
    lines = [
        "[llm]",
        f"base_url = {_toml_value(cfg.llm.base_url)}",
        f"api_key_env = {_toml_value(cfg.llm.api_key_env)}",
        f"model = {_toml_value(cfg.llm.model)}",
        f"temperature = {_toml_value(cfg.llm.temperature)}",
        f"max_tokens = {_toml_value(cfg.llm.max_tokens)}",
        f"timeout = {_toml_value(cfg.llm.timeout)}",
        "",
        "[search]",
        f"provider = {_toml_value(cfg.search.provider)}",
        f"api_key_env = {_toml_value(cfg.search.api_key_env)}",
        "",
        "[tex]",
        f"cv_engine = {_toml_value(cfg.tex.cv_engine)}",
        f"cover_engine = {_toml_value(cfg.tex.cover_engine)}",
        "",
        "[ui]",
        f"auto_approve_allowlisted = {_toml_value(cfg.ui.auto_approve_allowlisted)}",
        "",
        "[gmail]",
        f"username = {_toml_value(cfg.gmail.username)}",
        f"password_env = {_toml_value(cfg.gmail.password_env)}",
        f"mailbox = {_toml_value(cfg.gmail.mailbox)}",
        f"host = {_toml_value(cfg.gmail.host)}",
        "",
        "[notion]",
        f"token_env = {_toml_value(cfg.notion.token_env)}",
        f"version = {_toml_value(cfg.notion.version)}",
        f"base_url = {_toml_value(cfg.notion.base_url)}",
        "",
    ]
    return "\n".join(lines)


def save(cfg: Config) -> Path:
    cfg.path.parent.mkdir(parents=True, exist_ok=True)
    cfg.path.write_text(dump(cfg), encoding="utf-8")
    return cfg.path


def write_default_config(
    path: str | Path,
    *,
    base_url: str = "https://api.openai.com/v1",
    model: str = "gpt-4o-mini",
    search_provider: str = "duckduckgo",
) -> Config:
    cfg = Config(
        path=Path(path).expanduser(),
        llm=LLMConfig(base_url=base_url, model=model),
        search=SearchConfig(provider=search_provider),
    )
    validate(cfg)
    save(cfg)
    return cfg
