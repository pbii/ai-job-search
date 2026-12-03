"""Hashed API tokens for browser-extension authentication."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .auth import SCRYPT_DKLEN, SCRYPT_N, SCRYPT_P, SCRYPT_R

TOKENS_RELATIVE_PATH = Path("job_scraper") / "extension_tokens.json"
TOKEN_PREFIX = "js_ext_"
_LOCK = threading.Lock()


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def tokens_path(root: Path) -> Path:
    return Path(root) / TOKENS_RELATIVE_PATH


def _hash_secret(raw_token: str, salt: bytes) -> str:
    digest = hashlib.scrypt(
        raw_token.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
    )
    return digest.hex()


def _load_raw(root: Path) -> list[dict[str, Any]]:
    path = tokens_path(Path(root))
    if not path.is_file():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    items = payload.get("tokens") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return []
    return [dict(item) for item in items if isinstance(item, dict)]


def _save_raw(root: Path, tokens: list[dict[str, Any]]) -> None:
    path = tokens_path(Path(root))
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"version": 1, "tokens": tokens}
    fd, temporary = tempfile.mkstemp(
        dir=str(path.parent), prefix=".extension_tokens.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        if os.name != "nt":
            try:
                os.chmod(temporary, 0o600)
            except OSError:
                pass
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def list_tokens(root: Path) -> list[dict[str, Any]]:
    """Return safe display metadata for stored tokens (never hashes or raw secrets)."""
    with _LOCK:
        items = _load_raw(root)
    result = []
    for item in items:
        revoked_at = item.get("revoked_at")
        if revoked_at:
            continue
        result.append(
            {
                "id": str(item.get("id") or ""),
                "label": str(item.get("label") or "Browser Extension"),
                "prefix": str(item.get("prefix") or TOKEN_PREFIX),
                "created_at": str(item.get("created_at") or ""),
                "last_used_at": item.get("last_used_at"),
                "revoked_at": revoked_at,
                "active": not bool(revoked_at),
            }
        )
    result.sort(key=lambda row: row["created_at"], reverse=True)
    return result


def generate_token(root: Path, *, label: str = "") -> tuple[str, dict[str, Any]]:
    """Create a new API token, persist only its salted scrypt hash, and return raw token once."""
    clean_label = " ".join(str(label or "").split())[:80] or "Browser Extension"
    raw_token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    token_id = "tok-" + secrets.token_hex(6)
    salt = secrets.token_bytes(16)
    digest_hex = _hash_secret(raw_token, salt)
    now = _utc_now()
    record = {
        "id": token_id,
        "label": clean_label,
        "prefix": raw_token[:12],
        "salt": salt.hex(),
        "hash": digest_hex,
        "created_at": now,
        "last_used_at": None,
        "revoked_at": None,
    }
    with _LOCK:
        items = _load_raw(root)
        items.append(record)
        _save_raw(root, items)
    meta = {
        "id": token_id,
        "label": clean_label,
        "prefix": record["prefix"],
        "created_at": now,
        "active": True,
    }
    return raw_token, meta


def revoke_token(root: Path, token_id: str) -> bool:
    """Revoke an API token by ID. Returns True if found and revoked."""
    clean_id = str(token_id or "").strip()
    if not clean_id:
        return False
    with _LOCK:
        items = _load_raw(root)
        found = False
        for item in items:
            if item.get("id") == clean_id:
                if not item.get("revoked_at"):
                    item["revoked_at"] = _utc_now()
                found = True
                break
        if found:
            _save_raw(root, items)
        return found


def verify_token(root: Path, raw_token: str) -> dict[str, Any] | None:
    """Verify a Bearer token against non-revoked hashed records."""
    candidate = str(raw_token or "").strip()
    if not candidate or not candidate.startswith(TOKEN_PREFIX):
        return None
    with _LOCK:
        items = _load_raw(root)
        matched: dict[str, Any] | None = None
        for item in items:
            if item.get("revoked_at"):
                continue
            salt_hex = str(item.get("salt") or "")
            expected_hex = str(item.get("hash") or "")
            if not salt_hex or not expected_hex:
                continue
            try:
                salt = bytes.fromhex(salt_hex)
            except ValueError:
                continue
            actual_hex = _hash_secret(candidate, salt)
            if hmac.compare_digest(actual_hex, expected_hex):
                item["last_used_at"] = _utc_now()
                matched = item
                break
        if matched is not None:
            _save_raw(root, items)
            return {
                "id": str(matched.get("id") or ""),
                "label": str(matched.get("label") or ""),
                "prefix": str(matched.get("prefix") or ""),
                "last_used_at": matched.get("last_used_at"),
            }
    return None
