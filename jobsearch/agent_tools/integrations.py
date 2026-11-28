"""Gmail (IMAP) and Notion (REST) tool handlers.

These replace the Claude MCP connectors with provider-agnostic Python calls.
Gmail is read-only. Notion uses an integration token from the environment.
"""

from __future__ import annotations

import email
import imaplib
import json
import re
import urllib.error
from email import policy
from typing import TYPE_CHECKING, Any
from urllib.request import Request, urlopen

if TYPE_CHECKING:
    from ..agent import Agent

MAX_BODY = 20_000
MAX_RESULTS = 50


def _connect_gmail(agent: "Agent") -> imaplib.IMAP4_SSL:
    cfg = agent.config.gmail
    password = agent.config.gmail_password()
    if not cfg.username:
        raise RuntimeError(
            "gmail.username belum diset. Jalankan `jobsearch init` atau set "
            "JOBSEARCH_GMAIL_USER."
        )
    if not password:
        raise RuntimeError(
            f"password Gmail kosong. Set environment variable {cfg.password_env} "
            "(gunakan App Password Gmail, bukan password akun)."
        )
    client = imaplib.IMAP4_SSL(cfg.host)
    client.login(cfg.username, password)
    mailbox = f'"{cfg.mailbox}"' if " " in cfg.mailbox else cfg.mailbox
    status, _ = client.select(mailbox, readonly=True)
    if status != "OK":
        client.logout()
        raise RuntimeError(f"tidak bisa membuka mailbox {cfg.mailbox!r}")
    return client


def _fetch_bytes(parts: Any) -> bytes:
    for part in parts or []:
        if isinstance(part, tuple) and len(part) >= 2 and isinstance(part[1], bytes):
            return part[1]
        if isinstance(part, bytes) and (b"Subject:" in part or b"From:" in part):
            return part
    return b""


def _thread_id(parts: Any) -> str:
    for part in parts or []:
        raw = part[0] if isinstance(part, tuple) else part
        if isinstance(raw, bytes):
            match = re.search(rb"X-GM-THRID\s+(\d+)", raw)
            if match:
                return match.group(1).decode()
    return ""


def _message_text(message: email.message.Message) -> str:
    plain = ""
    html = ""
    if message.is_multipart():
        for part in message.walk():
            if part.get_content_maintype() != "text":
                continue
            content_type = part.get_content_type()
            try:
                payload = part.get_content()
            except (LookupError, UnicodeDecodeError):
                payload = part.get_payload(decode=True).decode("utf-8", "replace")
            if content_type == "text/plain" and not plain:
                plain = payload
            elif content_type == "text/html" and not html:
                html = payload
    else:
        try:
            payload = message.get_content()
        except (LookupError, UnicodeDecodeError):
            payload = message.get_payload(decode=True).decode("utf-8", "replace")
        if message.get_content_type() == "text/html":
            html = payload
        else:
            plain = payload
    if plain:
        return plain.strip()
    return re.sub(r"<[^>]+>", " ", html).strip()


def gmail_labels(agent: "Agent", args: dict[str, Any]) -> str:
    try:
        client = _connect_gmail(agent)
    except (imaplib.IMAP4.error, OSError, RuntimeError) as exc:
        return f"ERROR: Gmail tidak tersedia: {exc}"
    try:
        status, data = client.list()
        if status != "OK":
            return f"ERROR: gagal membaca label Gmail: {data!r}"
        labels = []
        for line in data or []:
            if not isinstance(line, bytes):
                continue
            text = line.decode("utf-8", "replace")
            match = re.search(r'"([^"]*)"\s*$', text)
            if match:
                labels.append(match.group(1))
        return json.dumps({"labels": labels}, ensure_ascii=False, indent=2)
    finally:
        try:
            client.logout()
        except imaplib.IMAP4.error:
            pass


def gmail_search(agent: "Agent", args: dict[str, Any]) -> str:
    query = args.get("query")
    if not isinstance(query, str) or not query.strip():
        raise ValueError("query wajib diisi")
    limit = max(1, min(int(args.get("max_results", MAX_RESULTS) or MAX_RESULTS), MAX_RESULTS))
    try:
        client = _connect_gmail(agent)
    except (imaplib.IMAP4.error, OSError, RuntimeError) as exc:
        return f"ERROR: Gmail tidak tersedia: {exc}"
    escaped = query.replace("\\", "\\\\").replace('"', '\\"')
    try:
        try:
            status, data = client.uid("search", None, "X-GM-RAW", f'"{escaped}"')
        except imaplib.IMAP4.error as exc:
            return f"ERROR: pencarian Gmail gagal (X-GM-RAW): {exc}"
        if status != "OK":
            return f"ERROR: pencarian Gmail gagal: {data!r}"
        raw_ids = data[0].split() if data and data[0] else []
        ids = [item.decode() for item in raw_ids[:limit]]
        messages = []
        for uid in ids:
            status, parts = client.uid(
                "fetch", uid, "(X-GM-THRID RFC822.HEADER)"
            )
            if status != "OK":
                continue
            header = _fetch_bytes(parts)
            if header:
                message = email.message_from_bytes(header, policy=policy.default)
            else:
                message = email.message.EmailMessage()
            messages.append(
                {
                    "id": uid,
                    "thread_id": _thread_id(parts),
                    "subject": str(message.get("Subject", "")),
                    "from": str(message.get("From", "")),
                    "date": str(message.get("Date", "")),
                    "message_id": str(message.get("Message-ID", "")),
                }
            )
        return json.dumps({"messages": messages}, ensure_ascii=False, indent=2)
    finally:
        try:
            client.logout()
        except imaplib.IMAP4.error:
            pass


def gmail_get(agent: "Agent", args: dict[str, Any]) -> str:
    uid = args.get("id")
    if not isinstance(uid, str) or not uid.strip():
        raise ValueError("id wajib diisi")
    try:
        client = _connect_gmail(agent)
    except (imaplib.IMAP4.error, OSError, RuntimeError) as exc:
        return f"ERROR: Gmail tidak tersedia: {exc}"
    try:
        status, parts = client.uid("fetch", uid.strip(), "(RFC822)")
        if status != "OK":
            return f"ERROR: gagal mengambil pesan {uid}: {parts!r}"
        raw = _fetch_bytes(parts)
        if not raw:
            return f"ERROR: pesan {uid} tidak ditemukan."
        message = email.message_from_bytes(raw, policy=policy.default)
        text = _message_text(message)
        return json.dumps(
            {
                "id": uid,
                "subject": str(message.get("Subject", "")),
                "from": str(message.get("From", "")),
                "to": str(message.get("To", "")),
                "date": str(message.get("Date", "")),
                "body": text[:MAX_BODY],
            },
            ensure_ascii=False,
            indent=2,
        )
    finally:
        try:
            client.logout()
        except imaplib.IMAP4.error:
            pass


def notion_api(agent: "Agent", args: dict[str, Any]) -> str:
    token = agent.config.notion_token()
    if not token:
        return (
            "ERROR: token Notion kosong. Set environment variable "
            f"{agent.config.notion.token_env} (integration token)."
        )
    method = str(args.get("method", "POST")).upper()
    if method not in {"GET", "POST", "PATCH", "PUT", "DELETE"}:
        return f"ERROR: method Notion tidak didukung: {method}"
    path = str(args.get("path", "/"))
    if not path.startswith("/"):
        path = "/" + path
    url = agent.config.notion.base_url.rstrip("/") + path
    body = args.get("body")
    if isinstance(body, str):
        try:
            body = json.loads(body)
        except json.JSONDecodeError:
            pass
    data = None
    if body is not None and method in {"POST", "PATCH", "PUT"}:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {token}",
        "Notion-Version": agent.config.notion.version,
        "Content-Type": "application/json",
        "User-Agent": "jobsearch-cli/0.1",
    }
    request = Request(url, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=60) as response:
            raw = response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:1000]
        return f"ERROR: Notion HTTP {exc.code}: {detail or exc.reason}"
    except urllib.error.URLError as exc:
        return f"ERROR: gagal menghubungi Notion: {exc.reason}"
    try:
        parsed = json.loads(raw)
        return json.dumps(parsed, ensure_ascii=False, indent=2)[:40_000]
    except json.JSONDecodeError:
        return raw[:40_000]
