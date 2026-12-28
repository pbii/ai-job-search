"""Configuration for the jobsearch CLI.

The file is TOML, by default at ``~/.config/jobsearch/config.toml`` (honouring
``XDG_CONFIG_HOME`` and ``JOBSEARCH_CONFIG``). Secrets are never stored there:
an API key is read from the environment variable named by ``api_key_env``.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python < 3.11
    tomllib = None  # type: ignore[assignment]

from .errors import ConfigError
from .scoring import DEFAULT_WEIGHTS

MIN_SCRAPE_INTERVAL_HOURS = 1
MAX_SCRAPE_INTERVAL_HOURS = 12
DEFAULT_SCRAPE_INTERVAL_HOURS = 3
MIN_GMAIL_SYNC_INTERVAL_HOURS = 1
MAX_GMAIL_SYNC_INTERVAL_HOURS = 24
DEFAULT_GMAIL_SYNC_INTERVAL_HOURS = 6


def _parse_bounded_hours(
    value: Any,
    *,
    label: str,
    minimum: int,
    maximum: int,
) -> int:
    if isinstance(value, bool):
        raise ValueError(
            f"{label} harus berupa angka bulat {minimum}–{maximum} jam."
        )
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            raise ValueError(f"{label} wajib diisi ({minimum}–{maximum} jam).")
        try:
            parsed = int(stripped)
        except ValueError as exc:
            raise ValueError(
                f"{label} harus berupa angka bulat {minimum}–{maximum} jam."
            ) from exc
    else:
        raise ValueError(
            f"{label} harus berupa angka bulat {minimum}–{maximum} jam."
        )
    if not minimum <= parsed <= maximum:
        raise ValueError(
            f"{label} harus antara {minimum} dan {maximum} jam."
        )
    return parsed


def parse_interval_hours(value: Any) -> int:
    """Parse and validate a scrape refresh interval in hours (1-12)."""
    return _parse_bounded_hours(
        value,
        label="Interval refresh scrape",
        minimum=MIN_SCRAPE_INTERVAL_HOURS,
        maximum=MAX_SCRAPE_INTERVAL_HOURS,
    )


def parse_gmail_sync_interval_hours(value: Any) -> int:
    """Parse and validate a gmail-sync interval in hours (1-24)."""
    return _parse_bounded_hours(
        value,
        label="Interval gmail-sync",
        minimum=MIN_GMAIL_SYNC_INTERVAL_HOURS,
        maximum=MAX_GMAIL_SYNC_INTERVAL_HOURS,
    )


@dataclass
class LLMConfig:
    base_url: str = "https://api.openai.com/v1"
    api_key_env: str = "OPENAI_API_KEY"
    model: str = "gpt-4o-mini"
    temperature: float = 0.2
    max_tokens: int = 8192
    send_temperature: bool = True
    send_max_tokens: bool = True
    max_completion_tokens: int | None = None
    timeout: float = 120.0


@dataclass
class SearchConfig:
    provider: str = "duckduckgo"
    api_key_env: str = "SEARCH_API_KEY"
    brave_api_key_env: str = "BRAVE_API_KEY"
    tavily_api_key_env: str = "TAVILY_API_KEY"
    fallback_providers: list[str] = field(
        default_factory=lambda: ["brave", "tavily", "duckduckgo"]
    )


@dataclass
class TexConfig:
    cv_engine: str = "lualatex"
    cover_engine: str = "xelatex"


@dataclass
class UIConfig:
    auto_approve_allowlisted: bool = False


@dataclass
class ScoringConfig:
    technical: float = DEFAULT_WEIGHTS["technical"]
    experience: float = DEFAULT_WEIGHTS["experience"]
    behavioral: float = DEFAULT_WEIGHTS["behavioral"]
    career: float = DEFAULT_WEIGHTS["career"]

    def as_dict(self) -> dict[str, float]:
        return {
            "technical": self.technical,
            "experience": self.experience,
            "behavioral": self.behavioral,
            "career": self.career,
        }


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


_EMAIL_RE = re.compile(r"^[^@\s\r\n]+@[^@\s\r\n]+\.[^@\s\r\n]+$")


@dataclass
class ScheduleConfig:
    interval_hours: int = DEFAULT_SCRAPE_INTERVAL_HOURS
    gmail_sync_enabled: bool = False
    gmail_sync_interval_hours: int = DEFAULT_GMAIL_SYNC_INTERVAL_HOURS


@dataclass
class NotificationsConfig:
    recipient_email: str = ""
    notify_new_jobs: bool = False
    notify_draft_ready: bool = False
    notify_scrape_error: bool = False
    notify_gmail_proposals: bool = False


@dataclass
class Config:
    path: Path
    llm: LLMConfig = field(default_factory=LLMConfig)
    search: SearchConfig = field(default_factory=SearchConfig)
    tex: TexConfig = field(default_factory=TexConfig)
    ui: UIConfig = field(default_factory=UIConfig)
    scoring: ScoringConfig = field(default_factory=ScoringConfig)
    gmail: GmailConfig = field(default_factory=GmailConfig)
    notion: NotionConfig = field(default_factory=NotionConfig)
    schedule: ScheduleConfig = field(default_factory=ScheduleConfig)
    notifications: NotificationsConfig = field(default_factory=NotificationsConfig)

    def api_key(self) -> str:
        return os.environ.get(self.llm.api_key_env, "")

    def search_api_key(self, provider: str | None = None) -> str:
        name = (provider or self.search.provider or "duckduckgo").strip().lower()
        if name == "duckduckgo":
            return ""
        specific = {
            "brave": self.search.brave_api_key_env,
            "tavily": self.search.tavily_api_key_env,
        }.get(name)
        if specific:
            value = os.environ.get(specific, "").strip()
            if value:
                return value
        primary = (self.search.provider or "").strip().lower()
        if name == primary:
            return os.environ.get(self.search.api_key_env, "").strip()
        return ""

    def gmail_password(self) -> str:
        return os.environ.get(self.gmail.password_env, "")

    def notion_token(self) -> str:
        return os.environ.get(self.notion.token_env, "")


def default_config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    if base:
        root = Path(base)
    else:
        try:
            home = Path.home()
        except RuntimeError:
            home = Path.cwd()
        root = home / ".config"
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
        "JOBSEARCH_SEND_TEMPERATURE": (cfg.llm, "send_temperature"),
        "JOBSEARCH_SEND_MAX_TOKENS": (cfg.llm, "send_max_tokens"),
        "JOBSEARCH_MAX_COMPLETION_TOKENS": (cfg.llm, "max_completion_tokens"),
        "JOBSEARCH_TIMEOUT": (cfg.llm, "timeout"),
        "JOBSEARCH_SEARCH_PROVIDER": (cfg.search, "provider"),
        "JOBSEARCH_SEARCH_API_KEY_ENV": (cfg.search, "api_key_env"),
        "JOBSEARCH_BRAVE_API_KEY_ENV": (cfg.search, "brave_api_key_env"),
        "JOBSEARCH_TAVILY_API_KEY_ENV": (cfg.search, "tavily_api_key_env"),
        "JOBSEARCH_SEARCH_FALLBACKS": (cfg.search, "fallback_providers"),
        "JOBSEARCH_CV_ENGINE": (cfg.tex, "cv_engine"),
        "JOBSEARCH_COVER_ENGINE": (cfg.tex, "cover_engine"),
        "JOBSEARCH_WEIGHT_TECHNICAL": (cfg.scoring, "technical"),
        "JOBSEARCH_WEIGHT_EXPERIENCE": (cfg.scoring, "experience"),
        "JOBSEARCH_WEIGHT_BEHAVIORAL": (cfg.scoring, "behavioral"),
        "JOBSEARCH_WEIGHT_CAREER": (cfg.scoring, "career"),
        "JOBSEARCH_GMAIL_USER": (cfg.gmail, "username"),
        "JOBSEARCH_GMAIL_PASSWORD_ENV": (cfg.gmail, "password_env"),
        "JOBSEARCH_GMAIL_MAILBOX": (cfg.gmail, "mailbox"),
        "JOBSEARCH_GMAIL_HOST": (cfg.gmail, "host"),
        "JOBSEARCH_NOTION_TOKEN_ENV": (cfg.notion, "token_env"),
        "JOBSEARCH_NOTION_VERSION": (cfg.notion, "version"),
        "JOBSEARCH_NOTION_BASE_URL": (cfg.notion, "base_url"),
        "JOBSEARCH_SCRAPE_INTERVAL_HOURS": (cfg.schedule, "interval_hours"),
        "JOBSEARCH_GMAIL_SYNC_ENABLED": (cfg.schedule, "gmail_sync_enabled"),
        "JOBSEARCH_GMAIL_SYNC_INTERVAL_HOURS": (cfg.schedule, "gmail_sync_interval_hours"),
        "JOBSEARCH_NOTIFY_EMAIL": (cfg.notifications, "recipient_email"),
        "JOBSEARCH_NOTIFY_NEW_JOBS": (cfg.notifications, "notify_new_jobs"),
        "JOBSEARCH_NOTIFY_DRAFT_READY": (cfg.notifications, "notify_draft_ready"),
        "JOBSEARCH_NOTIFY_SCRAPE_ERROR": (cfg.notifications, "notify_scrape_error"),
        "JOBSEARCH_NOTIFY_GMAIL_PROPOSALS": (cfg.notifications, "notify_gmail_proposals"),
    }
    for name, (obj, attr) in mapping.items():
        value = os.environ.get(name)
        if value is None or value == "":
            continue
        current = getattr(obj, attr)
        try:
            if attr == "max_completion_tokens":
                setattr(obj, attr, int(value))
            elif attr == "fallback_providers":
                setattr(
                    obj,
                    attr,
                    [item.strip() for item in value.split(",") if item.strip()],
                )
            elif isinstance(current, bool):
                lowered = value.strip().lower()
                if lowered in {"1", "true", "yes", "on"}:
                    setattr(obj, attr, True)
                elif lowered in {"0", "false", "no", "off"}:
                    setattr(obj, attr, False)
                else:
                    raise ConfigError(
                        f"{name} harus boolean (true/false), bukan {value!r}"
                    )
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
    for name in ("send_temperature", "send_max_tokens"):
        if not isinstance(getattr(cfg.llm, name), bool):
            raise ConfigError(f"llm.{name} harus berupa boolean true/false")
    if cfg.llm.max_completion_tokens is not None:
        value = cfg.llm.max_completion_tokens
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ConfigError("llm.max_completion_tokens harus berupa integer lebih dari 0")
    if cfg.llm.timeout <= 0:
        raise ConfigError("llm.timeout harus lebih dari 0")
    if not cfg.search.provider.strip():
        raise ConfigError("search.provider tidak boleh kosong")
    if not isinstance(cfg.search.fallback_providers, list):
        raise ConfigError("search.fallback_providers harus berupa array")
    allowed_search = {"duckduckgo", "brave", "tavily"}
    for name in cfg.search.fallback_providers:
        if not isinstance(name, str) or name.strip().lower() not in allowed_search:
            raise ConfigError(
                f"search.fallback_providers berisi provider tidak dikenal: {name!r}"
            )
    for field_name in ("brave_api_key_env", "tavily_api_key_env"):
        if not getattr(cfg.search, field_name).strip():
            raise ConfigError(f"search.{field_name} tidak boleh kosong")
    weights = cfg.scoring.as_dict()
    for name, value in weights.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ConfigError(f"bobot scoring '{name}' harus berupa angka")
        if value < 0:
            raise ConfigError("bobot scoring tidak boleh negatif")
    if sum(weights.values()) <= 0:
        raise ConfigError("total bobot scoring harus lebih dari 0")
    if not cfg.gmail.host.strip():
        raise ConfigError("gmail.host tidak boleh kosong")
    if not cfg.notion.base_url.startswith(("http://", "https://")):
        raise ConfigError("notion.base_url harus diawali http:// atau https://")
    try:
        cfg.schedule.interval_hours = parse_interval_hours(cfg.schedule.interval_hours)
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc
    if not isinstance(cfg.schedule.gmail_sync_enabled, bool):
        raise ConfigError("schedule.gmail_sync_enabled harus berupa boolean true/false")
    try:
        cfg.schedule.gmail_sync_interval_hours = parse_gmail_sync_interval_hours(
            cfg.schedule.gmail_sync_interval_hours
        )
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc
    if not isinstance(cfg.notifications.recipient_email, str):
        raise ConfigError("notifications.recipient_email harus berupa string")
    cfg.notifications.recipient_email = cfg.notifications.recipient_email.strip()
    if cfg.notifications.recipient_email and not _EMAIL_RE.fullmatch(
        cfg.notifications.recipient_email
    ):
        raise ConfigError("notifications.recipient_email bukan alamat email yang valid.")
    for name in (
        "notify_new_jobs",
        "notify_draft_ready",
        "notify_scrape_error",
        "notify_gmail_proposals",
    ):
        if not isinstance(getattr(cfg.notifications, name), bool):
            raise ConfigError(f"notifications.{name} harus berupa boolean true/false")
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
        scoring=_build("scoring", ScoringConfig, data.get("scoring", {})),
        gmail=_build("gmail", GmailConfig, data.get("gmail", {})),
        notion=_build("notion", NotionConfig, data.get("notion", {})),
        schedule=_build("schedule", ScheduleConfig, data.get("schedule", {})),
        notifications=_build(
            "notifications", NotificationsConfig, data.get("notifications", {})
        ),
    )
    _apply_env(cfg)
    return validate(cfg)


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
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
        f"send_temperature = {_toml_value(cfg.llm.send_temperature)}",
        f"send_max_tokens = {_toml_value(cfg.llm.send_max_tokens)}",
    ]
    if cfg.llm.max_completion_tokens is not None:
        lines.append(
            f"max_completion_tokens = {_toml_value(cfg.llm.max_completion_tokens)}"
        )
    lines.extend(
        [
            f"timeout = {_toml_value(cfg.llm.timeout)}",
            "",
            "[search]",
        ]
    )
    lines.extend(
        [
            f"provider = {_toml_value(cfg.search.provider)}",
            f"api_key_env = {_toml_value(cfg.search.api_key_env)}",
            f"brave_api_key_env = {_toml_value(cfg.search.brave_api_key_env)}",
            f"tavily_api_key_env = {_toml_value(cfg.search.tavily_api_key_env)}",
            f"fallback_providers = {_toml_value(cfg.search.fallback_providers)}",
            "",
            "[tex]",
            f"cv_engine = {_toml_value(cfg.tex.cv_engine)}",
            f"cover_engine = {_toml_value(cfg.tex.cover_engine)}",
            "",
            "[ui]",
            f"auto_approve_allowlisted = {_toml_value(cfg.ui.auto_approve_allowlisted)}",
            "",
            "[scoring]",
            f"technical = {_toml_value(cfg.scoring.technical)}",
            f"experience = {_toml_value(cfg.scoring.experience)}",
            f"behavioral = {_toml_value(cfg.scoring.behavioral)}",
            f"career = {_toml_value(cfg.scoring.career)}",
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
            "[schedule]",
            f"interval_hours = {_toml_value(cfg.schedule.interval_hours)}",
            f"gmail_sync_enabled = {_toml_value(cfg.schedule.gmail_sync_enabled)}",
            f"gmail_sync_interval_hours = {_toml_value(cfg.schedule.gmail_sync_interval_hours)}",
            "",
            "[notifications]",
            f"recipient_email = {_toml_value(cfg.notifications.recipient_email)}",
            f"notify_new_jobs = {_toml_value(cfg.notifications.notify_new_jobs)}",
            f"notify_draft_ready = {_toml_value(cfg.notifications.notify_draft_ready)}",
            f"notify_scrape_error = {_toml_value(cfg.notifications.notify_scrape_error)}",
            f"notify_gmail_proposals = {_toml_value(cfg.notifications.notify_gmail_proposals)}",
            "",
        ]
    )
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
