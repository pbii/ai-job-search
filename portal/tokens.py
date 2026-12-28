"""Hashed API tokens for browser-extension authentication, scoped per user."""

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

from . import saas_db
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


def _ensure_owner_row_for_direct_calls(db_root: Path, user_id: str) -> None:
    if saas_db.get_user(db_root, user_id) is None and user_id == saas_db.OWNER_USER_ID:
        saas_db.ensure_owner(db_root, password="direct-unit-test-placeholder")


def list_tokens(
    root: Path,
    *,
    user_id: str = saas_db.OWNER_USER_ID,
    db_root: Path | None = None,
) -> list[dict[str, Any]]:
    """Return safe display metadata for stored tokens belonging to *user_id*."""
    uid = saas_db.validate_user_id(user_id)
    store_root = Path(db_root or root)
    with _LOCK:
        if saas_db.db_path(store_root).is_file():
            with saas_db._connect(store_root) as conn:
                rows = conn.execute(
                    """
                    SELECT id, label, prefix, created_at, last_used_at, revoked_at
                    FROM extension_tokens
                    WHERE user_id = ? AND revoked_at IS NULL
                    ORDER BY created_at DESC
                    """,
                    (uid,),
                ).fetchall()
            if rows or uid != saas_db.OWNER_USER_ID:
                return [
                    {
                        "id": str(row["id"]),
                        "label": str(row["label"] or "Browser Extension"),
                        "prefix": str(row["prefix"] or TOKEN_PREFIX),
                        "created_at": str(row["created_at"] or ""),
                        "last_used_at": row["last_used_at"],
                        "revoked_at": row["revoked_at"],
                        "active": True,
                    }
                    for row in rows
                ]
        items = _load_raw(root) if uid == saas_db.OWNER_USER_ID else []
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


def generate_token(
    root: Path,
    *,
    label: str = "",
    user_id: str = saas_db.OWNER_USER_ID,
    db_root: Path | None = None,
) -> tuple[str, dict[str, Any]]:
    """Create a new API token scoped to *user_id*, storing only its salted scrypt hash."""
    uid = saas_db.validate_user_id(user_id)
    store_root = Path(db_root or root)
    clean_label = " ".join(str(label or "").split())[:80] or "Browser Extension"
    raw_token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    token_id = "tok-" + secrets.token_hex(6)
    salt = secrets.token_bytes(16)
    digest_hex = _hash_secret(raw_token, salt)
    now = _utc_now()
    record = {
        "id": token_id,
        "user_id": uid,
        "label": clean_label,
        "prefix": raw_token[:12],
        "salt": salt.hex(),
        "hash": digest_hex,
        "created_at": now,
        "last_used_at": None,
        "revoked_at": None,
    }
    with _LOCK:
        _ensure_owner_row_for_direct_calls(store_root, uid)
        with saas_db._connect(store_root) as conn:
            conn.execute(
                """
                INSERT INTO extension_tokens (
                    id, user_id, label, prefix, salt, hash, created_at, last_used_at, revoked_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL)
                """,
                (
                    token_id,
                    uid,
                    clean_label,
                    record["prefix"],
                    record["salt"],
                    digest_hex,
                    now,
                ),
            )
        if uid == saas_db.OWNER_USER_ID:
            items = _load_raw(root)
            items.append(record)
            _save_raw(root, items)
    meta = {
        "id": token_id,
        "user_id": uid,
        "label": clean_label,
        "prefix": record["prefix"],
        "created_at": now,
        "active": True,
    }
    return raw_token, meta


def revoke_token(
    root: Path,
    token_id: str,
    *,
    user_id: str = saas_db.OWNER_USER_ID,
    db_root: Path | None = None,
) -> bool:
    """Revoke an API token owned by *user_id*. Returns True if found and revoked."""
    uid = saas_db.validate_user_id(user_id)
    store_root = Path(db_root or root)
    clean_id = str(token_id or "").strip()
    if not clean_id:
        return False
    now = _utc_now()
    with _LOCK:
        revoked_in_db = False
        if saas_db.db_path(store_root).is_file():
            with saas_db._connect(store_root) as conn:
                cur = conn.execute(
                    """
                    UPDATE extension_tokens
                    SET revoked_at = COALESCE(revoked_at, ?)
                    WHERE id = ? AND user_id = ?
                    """,
                    (now, clean_id, uid),
                )
                revoked_in_db = cur.rowcount > 0

        found_in_file = False
        if uid == saas_db.OWNER_USER_ID:
            items = _load_raw(root)
            for item in items:
                if item.get("id") == clean_id:
                    if not item.get("revoked_at"):
                        item["revoked_at"] = now
                    found_in_file = True
                    break
            if found_in_file:
                _save_raw(root, items)
        return revoked_in_db or found_in_file


def verify_token(
    root: Path,
    raw_token: str,
    *,
    db_root: Path | None = None,
) -> dict[str, Any] | None:
    """Verify a Bearer token against non-revoked hashed records and return its owner."""
    candidate = str(raw_token or "").strip()
    if not candidate or not candidate.startswith(TOKEN_PREFIX):
        return None
    candidate_prefix = candidate[:12]
    store_root = Path(db_root or root)
    now = _utc_now()
    with _LOCK:
        if saas_db.db_path(store_root).is_file():
            with saas_db._connect(store_root) as conn:
                rows = conn.execute(
                    """
                    SELECT id, user_id, label, prefix, salt, hash, last_used_at
                    FROM extension_tokens
                    WHERE revoked_at IS NULL AND prefix = ?
                    """,
                    (candidate_prefix,),
                ).fetchall()
                for row in rows:
                    salt_hex = str(row["salt"] or "")
                    expected_hex = str(row["hash"] or "")
                    if not salt_hex or not expected_hex:
                        continue
                    try:
                        salt = bytes.fromhex(salt_hex)
                    except ValueError:
                        continue
                    actual_hex = _hash_secret(candidate, salt)
                    if hmac.compare_digest(actual_hex, expected_hex):
                        conn.execute(
                            "UPDATE extension_tokens SET last_used_at = ? WHERE id = ?",
                            (now, row["id"]),
                        )
                        if str(row["user_id"]) == saas_db.OWNER_USER_ID:
                            items = _load_raw(root)
                            for item in items:
                                if item.get("id") == row["id"]:
                                    item["last_used_at"] = now
                                    _save_raw(root, items)
                                    break
                        return {
                            "id": str(row["id"]),
                            "user_id": str(row["user_id"]),
                            "label": str(row["label"] or ""),
                            "prefix": str(row["prefix"] or ""),
                            "last_used_at": now,
                        }

        # Backwards-compat fallback for pre-migration owner JSON tokens
        items = _load_raw(root)
        matched: dict[str, Any] | None = None
        for item in items:
            if item.get("revoked_at"):
                continue
            if str(item.get("prefix") or "") != candidate_prefix:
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
                item["last_used_at"] = now
                matched = item
                break
        if matched is not None:
            _save_raw(root, items)
            return {
                "id": str(matched.get("id") or ""),
                "user_id": str(matched.get("user_id") or saas_db.OWNER_USER_ID),
                "label": str(matched.get("label") or ""),
                "prefix": str(matched.get("prefix") or ""),
                "last_used_at": matched.get("last_used_at"),
            }
    return None
