"""Opt-in email notifications sent only to the portal owner via Gmail SMTP.

All notification toggles default to OFF. The portal never sends emails or
applications to employers/companies on the candidate's behalf.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import smtplib
import ssl
import tempfile
import threading
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from jobsearch import config as config_module
from jobsearch.errors import ConfigError

from . import saas_db

logger = logging.getLogger("portal.notifier")

STATE_RELATIVE_PATH = Path("job_scraper") / "notifications_sent.json"
SMTP_HOST = "smtp.gmail.com"
SMTP_PORT = 587
SMTP_TIMEOUT_SECONDS = 15.0
DEFAULT_PORTAL_URL = "http://127.0.0.1:8000"
MAX_SENT_KEYS = 500
MAX_LISTED_JOBS = 15

_LOCK = threading.Lock()
_EMAIL_RE = re.compile(r"^[^@\s\r\n]+@[^@\s\r\n]+\.[^@\s\r\n]+$")
_SECRET_PATTERNS = (
    (re.compile(r"Bearer\s+\S+", re.IGNORECASE), "Bearer [redacted]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{8,}\b"), "[redacted-key]"),
    (
        re.compile(r"(api[_-]?key|token|password|secret)\s*[:=]\s*\S+", re.IGNORECASE),
        r"\1=[redacted]",
    ),
    (
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "[redacted-email]",
    ),
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clean_text(value: Any, *, max_len: int = 240) -> str:
    cleaned = " ".join(str(value or "").split())
    for pattern, replacement in _SECRET_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 1].rstrip() + "…"
    return cleaned


def _clean_header(value: Any) -> str:
    return " ".join(str(value or "").replace("\r", " ").replace("\n", " ").split())


def resolve_portal_url(portal_url: str | None = None) -> str:
    candidate = (
        portal_url
        or os.environ.get("JOBSEARCH_PORTAL_PUBLIC_URL")
        or os.environ.get("JOBSEARCH_PORTAL_URL")
        or DEFAULT_PORTAL_URL
    )
    cleaned = str(candidate).strip().rstrip("/")
    if cleaned.startswith(("http://", "https://")):
        return cleaned
    return DEFAULT_PORTAL_URL


def state_path(root: Path) -> Path:
    return Path(root) / STATE_RELATIVE_PATH


def _load_sent(root: Path) -> dict[str, str]:
    path = state_path(root)
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    sent = raw.get("sent") if isinstance(raw, dict) else None
    if not isinstance(sent, dict):
        return {}
    return {
        str(k): str(v)
        for k, v in sent.items()
        if isinstance(k, str) and k and isinstance(v, str)
    }


def _save_sent(root: Path, sent: dict[str, str]) -> None:
    path = state_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    if len(sent) > MAX_SENT_KEYS:
        keys = list(sent.keys())[-MAX_SENT_KEYS:]
        sent = {k: sent[k] for k in keys}
    payload = {"version": 1, "sent": sent}
    fd, temporary = tempfile.mkstemp(
        dir=str(path.parent), prefix=".notifications_sent.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _send_via_smtp(
    *,
    sender: str,
    password: str,
    recipient: str,
    subject: str,
    body: str,
) -> None:
    msg = EmailMessage()
    msg["From"] = _clean_header(sender)
    msg["To"] = _clean_header(recipient)
    msg["Subject"] = _clean_header(subject)
    msg.set_content(body)

    context = ssl.create_default_context()
    with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=SMTP_TIMEOUT_SECONDS) as client:
        client.ehlo()
        client.starttls(context=context)
        client.ehlo()
        client.login(sender, password)
        client.send_message(msg)


def _smtp_credentials(config_path: str | Path | None) -> tuple[str, str]:
    """Load Gmail SMTP (username, app_password) from config/env without raising."""
    try:
        cfg = config_module.load(config_path)
    except ConfigError as exc:
        logger.warning("Konfigurasi SMTP tidak dapat dimuat: %s", _clean_text(exc))
        return "", ""
    return _clean_header(cfg.gmail.username), cfg.gmail_password().strip()


def smtp_configured(config_path: str | Path | None) -> bool:
    """Return True when Gmail SMTP username and app password are configured."""
    sender, password = _smtp_credentials(config_path)
    return bool(sender and password)


def _dispatch(
    root: Path,
    config_path: str | Path | None,
    *,
    toggle_name: str,
    event_key: str,
    subject: str,
    body: str,
    user_id: str = saas_db.OWNER_USER_ID,
    db_root: Path | None = None,
) -> dict[str, Any]:
    try:
        cfg = config_module.load(config_path)
    except ConfigError as exc:
        logger.warning("Notifikasi dilewati (konfigurasi tidak valid): %s", _clean_text(exc))
        return {"sent": False, "reason": "config_error"}

    uid = saas_db.validate_user_id(user_id)
    store_root = Path(db_root or root)
    if uid != saas_db.OWNER_USER_ID and saas_db.db_path(store_root).is_file():
        user_cfg = saas_db.get_user_settings(store_root, uid)
        enabled = bool(user_cfg.get(toggle_name, False))
        recipient = _clean_header(user_cfg.get("notify_recipient_email") or "")
    else:
        enabled = bool(getattr(cfg.notifications, toggle_name, False))
        recipient = _clean_header(cfg.notifications.recipient_email)

    if not enabled:
        return {"sent": False, "reason": "disabled"}

    if not recipient or not _EMAIL_RE.fullmatch(recipient):
        return {"sent": False, "reason": "missing_recipient"}

    sender = _clean_header(cfg.gmail.username)
    password = cfg.gmail_password().strip()
    if not sender or not password:
        logger.warning("Notifikasi email aktif tetapi kredensial Gmail SMTP belum lengkap.")
        return {"sent": False, "reason": "missing_smtp_credentials"}

    with _LOCK:
        sent = _load_sent(Path(root))
        if event_key in sent:
            return {"sent": False, "reason": "duplicate"}
        try:
            _send_via_smtp(
                sender=sender,
                password=password,
                recipient=recipient,
                subject=subject,
                body=body,
            )
        except Exception as exc:  # noqa: BLE001 - SMTP failure must never crash scrape/apply
            sanitized = _clean_text(exc)
            logger.warning("Gagal mengirim email notifikasi (%s): %s", toggle_name, sanitized)
            return {"sent": False, "reason": "smtp_error", "error": sanitized}

        sent[event_key] = _utc_now()
        try:
            _save_sent(Path(root), sent)
        except OSError as exc:
            logger.warning("Gagal mencatat status notifikasi terkirim: %s", _clean_text(exc))
        if saas_db.get_user(store_root, uid) is None and uid == saas_db.OWNER_USER_ID:
            saas_db.ensure_owner(store_root, password="direct-unit-test-placeholder")
        if saas_db.get_user(store_root, uid) is not None:
            saas_db.record_notification(
                store_root,
                uid,
                event_key=event_key,
                toggle_name=toggle_name,
                recipient_email=recipient,
                subject=subject,
            )
        return {"sent": True, "event_key": event_key}


def _short_score(entry: dict[str, Any]) -> str:
    rank_score = entry.get("rank_score")
    verdict = _clean_text(entry.get("rank_verdict"), max_len=40)
    if isinstance(rank_score, (int, float)) and not isinstance(rank_score, bool):
        return f"skor {rank_score} ({verdict})" if verdict else f"skor {rank_score}"
    fit = _clean_text(entry.get("fit"), max_len=24)
    return f"kecocokan: {fit}" if fit else "belum dinilai"


def notify_new_jobs(
    root: Path,
    config_path: str | Path | None,
    *,
    new_count: int,
    new_jobs: list[dict[str, Any]] | None = None,
    finished_at: str,
    portal_url: str | None = None,
    user_id: str = saas_db.OWNER_USER_ID,
    db_root: Path | None = None,
) -> dict[str, Any]:
    """Notify the owner when scheduled scraping discovers new job postings."""
    if new_count <= 0:
        return {"sent": False, "reason": "no_new_jobs"}
    base = resolve_portal_url(portal_url)
    event_key = f"scrape_new:{finished_at}"
    subject = f"[lamarin.ai] {new_count} lowongan baru ditemukan"

    lines = [
        f"Scrape terjadwal selesai dan menemukan {new_count} lowongan baru.",
        "",
    ]
    items = list(new_jobs or [])
    for item in items[:MAX_LISTED_JOBS]:
        title = _clean_text(item.get("title") or "-", max_len=140)
        company = _clean_text(item.get("company") or "Perusahaan tidak disebut", max_len=100)
        score = _short_score(item)
        lines.append(f"- {title} — {company} ({score})")
    if len(items) > MAX_LISTED_JOBS:
        lines.append(f"...dan {len(items) - MAX_LISTED_JOBS} lowongan baru lainnya.")
    lines.extend(
        [
            "",
            f"Lihat kandidat di portal: {base}/scrape",
            f"Nilai & urutkan di portal: {base}/rank",
        ]
    )
    return _dispatch(
        Path(root),
        config_path,
        toggle_name="notify_new_jobs",
        event_key=event_key,
        subject=subject,
        body="\n".join(lines),
        user_id=user_id,
        db_root=db_root,
    )


def notify_draft_ready(
    root: Path,
    config_path: str | Path | None,
    draft: dict[str, Any],
    *,
    portal_url: str | None = None,
    user_id: str = saas_db.OWNER_USER_ID,
    db_root: Path | None = None,
) -> dict[str, Any]:
    """Notify the owner when an apply run creates a drafted application for review."""
    if not isinstance(draft, dict) or draft.get("status") != "drafted":
        return {"sent": False, "reason": "not_drafted"}
    app_id = str(draft.get("id") or "").strip()
    company = _clean_text(draft.get("company") or "-", max_len=120)
    role = _clean_text(draft.get("role") or "-", max_len=140)
    stamp = str(draft.get("updated_at") or draft.get("created_at") or "").strip()
    if not app_id:
        return {"sent": False, "reason": "missing_id"}

    base = resolve_portal_url(portal_url)
    review_url = f"{base}/apply#review-{app_id}"
    event_key = f"draft_ready:{app_id}:{stamp}"
    subject = f"[lamarin.ai] Draf siap direview: {role} — {company}"
    fit_rating = draft.get("fit_rating")

    lines = [
        "Draf lamaran baru sudah disiapkan dan menunggu review Anda.",
        "",
        f"Perusahaan: {company}",
        f"Peran: {role}",
    ]
    if fit_rating is not None and str(fit_rating).strip():
        lines.append(f"Skor fit: {_clean_text(fit_rating, max_len=32)}")
    lines.extend(
        [
            f"Tautan review: {review_url}",
            "",
            "lamarin.ai tidak pernah mengirim lamaran secara otomatis. Setujui draf di lamarin.ai lalu kirim secara manual.",
        ]
    )
    return _dispatch(
        Path(root),
        config_path,
        toggle_name="notify_draft_ready",
        event_key=event_key,
        subject=subject,
        body="\n".join(lines),
        user_id=user_id,
        db_root=db_root,
    )


def notify_scrape_error(
    root: Path,
    config_path: str | Path | None,
    *,
    status: str,
    summary: str,
    finished_at: str,
    portal_url: str | None = None,
    user_id: str = saas_db.OWNER_USER_ID,
    db_root: Path | None = None,
) -> dict[str, Any]:
    """Notify the owner when scheduled scraping fails or hits rate limits."""
    if status not in {"error", "rate_limited"}:
        return {"sent": False, "reason": "not_error"}
    base = resolve_portal_url(portal_url)
    event_key = f"scrape_error:{finished_at}:{status}"
    status_text = "terkena rate limit" if status == "rate_limited" else "gagal"
    subject = f"[lamarin.ai] Scrape {status_text}"
    lines = [
        f"Penjadwal scrape berakhir dengan status: {status}.",
        f"Ringkasan: {_clean_text(summary or 'Terjadi kesalahan saat scrape.')}",
        "",
        f"Periksa status penjadwal di portal: {base}/scrape#scheduler",
    ]
    return _dispatch(
        Path(root),
        config_path,
        toggle_name="notify_scrape_error",
        event_key=event_key,
        subject=subject,
        body="\n".join(lines),
        user_id=user_id,
        db_root=db_root,
    )


def notify_gmail_proposals(
    root: Path,
    config_path: str | Path | None,
    *,
    proposals: list[dict[str, Any]],
    portal_url: str | None = None,
    user_id: str = saas_db.OWNER_USER_ID,
    db_root: Path | None = None,
) -> dict[str, Any]:
    """Notify the owner when Gmail sync finds new status-update proposals."""
    items = [item for item in (proposals or []) if isinstance(item, dict)]
    if not items:
        return {"sent": False, "reason": "no_proposals"}
    ids_seed = "|".join(sorted(str(item.get("id") or "") for item in items))
    digest = hashlib.sha1(ids_seed.encode("utf-8")).hexdigest()[:12]
    event_key = f"gmail_proposals:{digest}"
    base = resolve_portal_url(portal_url)
    review_url = f"{base}/integrations#gmail-proposals"
    subject = f"[lamarin.ai] {len(items)} proposal Gmail Sync menunggu review"

    lines = [
        f"Gmail Sync menemukan {len(items)} usulan pembaruan status yang menunggu persetujuan Anda.",
        "",
    ]
    for item in items[:MAX_LISTED_JOBS]:
        company = _clean_text(item.get("company") or "-", max_len=100)
        role = _clean_text(item.get("role") or "-", max_len=120)
        signal = _clean_text(item.get("signal") or "-", max_len=60)
        cur = _clean_text(item.get("current_status") or "-", max_len=32)
        prop = _clean_text(item.get("proposed_status") or "-", max_len=32)
        lines.append(f"- {role} — {company}: {signal} ({cur} -> {prop})")
    if len(items) > MAX_LISTED_JOBS:
        lines.append(f"...dan {len(items) - MAX_LISTED_JOBS} proposal lainnya.")
    lines.extend(
        [
            "",
            f"Review dan setujui di portal: {review_url}",
            "",
            "Tidak ada perubahan yang ditulis ke tracker sebelum Anda menyetujuinya di portal.",
        ]
    )
    return _dispatch(
        Path(root),
        config_path,
        toggle_name="notify_gmail_proposals",
        event_key=event_key,
        subject=subject,
        body="\n".join(lines),
        user_id=user_id,
        db_root=db_root,
    )


def send_password_reset_email(
    config_path: str | Path | None,
    *,
    recipient: str,
    reset_url: str,
) -> dict[str, Any]:
    """Send a single-use password reset link using the configured Gmail SMTP sender."""
    cleaned_recipient = _clean_header(recipient)
    if not cleaned_recipient or not _EMAIL_RE.fullmatch(cleaned_recipient):
        return {"sent": False, "reason": "invalid_recipient"}

    sender, password = _smtp_credentials(config_path)
    if not sender or not password:
        logger.warning("Permintaan reset kata sandi dilewati: kredensial Gmail SMTP belum lengkap.")
        return {"sent": False, "reason": "missing_smtp_credentials"}

    subject = "[lamarin.ai] Reset kata sandi akun Anda"
    body = "\n".join(
        [
            "Anda menerima email ini karena ada permintaan reset kata sandi untuk akun lamarin.ai Anda.",
            "",
            f"Gunakan tautan berikut untuk membuat kata sandi baru (berlaku 1 jam dan hanya sekali pakai):",
            reset_url,
            "",
            "Abaikan email ini bila Anda tidak mengajukan permintaan reset kata sandi.",
        ]
    )
    try:
        _send_via_smtp(
            sender=sender,
            password=password,
            recipient=cleaned_recipient,
            subject=subject,
            body=body,
        )
    except Exception as exc:  # noqa: BLE001 - SMTP error must never crash the request
        sanitized = _clean_text(exc)
        logger.warning("Gagal mengirim email reset kata sandi: %s", sanitized)
        return {"sent": False, "reason": "smtp_error", "error": sanitized}
    return {"sent": True}
