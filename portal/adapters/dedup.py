"""Cross-portal URL normalization, canonical key reuse, and fuzzy deduplication."""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from ._tools import load_tool_module

_TRACKING_PARAM_PREFIXES = ("utm_", "mtm_", "pk_", "hsa_")
_TRACKING_PARAM_NAMES = frozenset(
    {
        "ref",
        "refid",
        "referer",
        "referrer",
        "trk",
        "trkinfo",
        "trackingid",
        "ebp",
        "ebpp",
        "position",
        "pagenum",
        "fbclid",
        "gclid",
        "dclid",
        "msclkid",
        "mc_cid",
        "mc_eid",
        "gh_src",
        "source",
        "src",
        "_ga",
        "_gl",
        "si",
        "lipi",
    }
)

_COMPANY_SUFFIXES = frozenset(
    {
        "inc",
        "incorporated",
        "llc",
        "ltd",
        "limited",
        "corp",
        "corporation",
        "co",
        "company",
        "pty",
        "pte",
        "gmbh",
        "bv",
        "ab",
        "aps",
        "tbk",
        "pt",
        "cv",
        "sdn",
        "bhd",
        "plc",
    }
)

_TITLE_NOISE_RE = re.compile(
    r"(?:\((?:remote|hybrid|onsite|on-site|all genders|m/f/d|f/m/d|wfh|worldwide)\)"
    r"|\[(?:remote|hybrid|onsite|worldwide)\]"
    r"|\b(?:full[- ]time|part[- ]time)\b)",
    re.IGNORECASE,
)

# Prevent false fuzzy merges across genuinely different levels or disciplines.
_DISCRIMINATOR_TOKENS = frozenset(
    {
        "junior",
        "jr",
        "mid",
        "senior",
        "sr",
        "staff",
        "principal",
        "lead",
        "intern",
        "internship",
        "manager",
        "director",
        "frontend",
        "backend",
        "fullstack",
        "devops",
        "mobile",
        "ios",
        "android",
        "data",
        "ml",
        "security",
        "qa",
        "i",
        "ii",
        "iii",
        "iv",
    }
)


def normalize_url(url: str | None) -> str:
    """Normalize a posting URL by lowercasing host, sorting query params, and stripping tracking/fragment."""
    raw = str(url or "").strip()
    if not raw:
        return ""
    try:
        parts = urlsplit(raw)
    except ValueError:
        return raw.rstrip("/")
    scheme = parts.scheme.lower()
    netloc = parts.netloc.lower()
    if scheme == "http" and netloc.endswith(":80"):
        netloc = netloc[:-3]
    elif scheme == "https" and netloc.endswith(":443"):
        netloc = netloc[:-4]

    path = parts.path or "/"
    if path != "/":
        path = path.rstrip("/") or "/"

    kept_params = []
    for k, v in parse_qsl(parts.query, keep_blank_values=False):
        low = k.lower().strip()
        if low in _TRACKING_PARAM_NAMES or any(low.startswith(p) for p in _TRACKING_PARAM_PREFIXES):
            continue
        kept_params.append((k, v))
    kept_params.sort(key=lambda item: (item[0].lower(), item[1]))
    query = urlencode(kept_params, doseq=True)
    return urlunsplit((scheme, netloc, path, query, ""))


def canonical_job_key(company: str | None, title: str | None, url: str = "") -> str:
    """Reuse tools/job_key.make_key on normalized URL + company + title."""
    job_key = load_tool_module("job_key")
    return job_key.make_key(company or "", title or "", normalize_url(url))


def _norm_company(value: str | None) -> str:
    if not value:
        return ""
    text = unicodedata.normalize("NFKC", str(value)).casefold().replace("&", " and ")
    tokens = [tok for tok in re.findall(r"[a-z0-9]+", text) if tok]
    while tokens and tokens[-1] in _COMPANY_SUFFIXES:
        tokens.pop()
    while tokens and tokens[0] in {"pt", "cv"}:
        tokens.pop(0)
    return " ".join(tokens)


def _norm_title(value: str | None) -> str:
    if not value:
        return ""
    text = unicodedata.normalize("NFKC", str(value)).casefold()
    text = text.replace("c++", "cplusplus").replace("c#", "csharp")
    text = _TITLE_NOISE_RE.sub(" ", text)
    tokens = re.findall(r"[a-z0-9]+", text)
    # Trailing standalone "- remote" / "remote" noise when preceded by role words.
    while len(tokens) > 1 and tokens[-1] in {"remote", "worldwide", "wfh"}:
        tokens.pop()
    return " ".join(tokens)


def fuzzy_job_match(
    a_company: str | None,
    a_title: str | None,
    b_company: str | None,
    b_title: str | None,
    *,
    company_threshold: float = 0.85,
    title_threshold: float = 0.84,
) -> bool:
    """True when two postings appear to refer to the same company + role across portals."""
    ca = _norm_company(a_company)
    cb = _norm_company(b_company)
    ta = _norm_title(a_title)
    tb = _norm_title(b_title)
    if not ta or not tb:
        return False

    # Require compatible companies when both are known; an unknown company cannot fuzzy-merge freely.
    if ca and cb:
        if ca != cb and SequenceMatcher(None, ca, cb).ratio() < company_threshold:
            return False
    elif ca != cb:
        return False

    if ta == tb:
        return True

    tokens_a = set(ta.split())
    tokens_b = set(tb.split())
    disc_a = tokens_a & _DISCRIMINATOR_TOKENS
    disc_b = tokens_b & _DISCRIMINATOR_TOKENS
    if disc_a != disc_b and (disc_a and disc_b):
        return False

    ratio = SequenceMatcher(None, ta, tb).ratio()
    return ratio >= title_threshold


def _item_field(item: Any, name: str, default: Any = None) -> Any:
    if isinstance(item, dict):
        return item.get(name, default)
    return getattr(item, name, default)


def _as_dict(item: Any) -> dict[str, Any]:
    if isinstance(item, dict):
        return dict(item)
    if hasattr(item, "to_dict"):
        return item.to_dict()
    raise TypeError(f"Item tidak dapat dikonversi ke dict: {type(item).__name__}")


def dedupe_cross_portal(
    items: list[Any],
    *,
    existing_seen: dict[str, dict[str, Any]] | None = None,
    tracker_pairs: set[tuple[str, str]] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Deduplicate jobs across portals by normalized URL, canonical job_key, and fuzzy title+company."""
    seen_urls: dict[str, str] = {}
    seen_keys: dict[str, str] = {}
    seen_pairs: list[tuple[str, str | None, str | None, bool]] = []

    def _entry_is_healthy(entry: dict[str, Any]) -> bool:
        status = str(entry.get("status") or "").strip().lower()
        if status in ("unreachable", "error", "butuh_manual"):
            return False
        if entry.get("last_fetch_error") or entry.get("error"):
            return False
        if str(entry.get("expired_reason") or "").strip().lower() == "unreachable":
            return False
        if status in ("ranked", "drafted", "applied", "skipped"):
            return True
        if str(entry.get("title") or "").strip() in ("", "-", "Untitled Posting"):
            return False
        return True

    for key, entry in (existing_seen or {}).items():
        if not isinstance(entry, dict):
            continue
        k = str(key)
        healthy = _entry_is_healthy(entry)
        seen_keys[k] = k if healthy else f"REFRESH:{k}"
        nurl = normalize_url(entry.get("url"))
        if nurl:
            seen_urls[nurl] = k if healthy else f"REFRESH:{k}"
        seen_pairs.append((k, entry.get("company"), entry.get("title"), healthy))

    known_tracker = {
        (_norm_company(c), _norm_title(r))
        for c, r in (tracker_pairs or set())
        if _norm_company(c) or _norm_title(r)
    }

    kept: list[dict[str, Any]] = []
    batch_urls: dict[str, dict[str, Any]] = {}
    batch_keys: dict[str, dict[str, Any]] = {}
    batch_records: list[dict[str, Any]] = []

    stats = {
        "total_input": len(items),
        "unique_count": 0,
        "deduped_count": 0,
        "deduped_by_url": 0,
        "deduped_by_key": 0,
        "deduped_by_fuzzy": 0,
        "already_seen": 0,
        "already_applied": 0,
    }

    def _merge_source(target: dict[str, Any], incoming: dict[str, Any], norm_u: str) -> None:
        portal = str(incoming.get("portal") or incoming.get("source") or "").strip()
        if portal:
            sources = list(target.get("sources") or [])
            if not sources and target.get("portal"):
                sources.append(str(target["portal"]))
            if portal not in sources:
                sources.append(portal)
            target["sources"] = sources
            also = list(target.get("also_found_on") or [])
            marker = {"portal": portal, "url": norm_u or incoming.get("url")}
            if marker not in also and portal != target.get("portal"):
                also.append(marker)
            target["also_found_on"] = also

    for raw_item in items:
        item = _as_dict(raw_item)
        url = str(item.get("url") or "").strip()
        norm_u = normalize_url(url)
        company = item.get("company")
        title = item.get("title")
        if not title or not url:
            continue
        key = canonical_job_key(company, title, url)

        if (_norm_company(company), _norm_title(title)) in known_tracker:
            stats["already_applied"] += 1
            stats["deduped_count"] += 1
            continue

        matched_refresh_key = ""
        url_hit = seen_urls.get(norm_u) if norm_u else None
        key_hit = seen_keys.get(key)
        if url_hit and not url_hit.startswith("REFRESH:"):
            stats["already_seen"] += 1
            stats["deduped_count"] += 1
            continue
        if key_hit and not key_hit.startswith("REFRESH:"):
            stats["already_seen"] += 1
            stats["deduped_count"] += 1
            continue
        pair_hit = next(
            ((ek, healthy) for ek, ec, et, healthy in seen_pairs if fuzzy_job_match(company, title, ec, et)),
            None,
        )
        if pair_hit is not None and pair_hit[1]:
            stats["already_seen"] += 1
            stats["deduped_count"] += 1
            continue
        if url_hit and url_hit.startswith("REFRESH:"):
            matched_refresh_key = url_hit[len("REFRESH:") :]
        elif pair_hit is not None and not pair_hit[1]:
            matched_refresh_key = pair_hit[0]
        elif key_hit and key_hit.startswith("REFRESH:"):
            matched_refresh_key = key_hit[len("REFRESH:") :]

        if norm_u and norm_u in batch_urls:
            _merge_source(batch_urls[norm_u], item, norm_u)
            stats["deduped_by_url"] += 1
            stats["deduped_count"] += 1
            continue
        if key in batch_keys:
            _merge_source(batch_keys[key], item, norm_u)
            stats["deduped_by_key"] += 1
            stats["deduped_count"] += 1
            continue
        fuzzy_match = next(
            (
                existing
                for existing in batch_records
                if fuzzy_job_match(company, title, existing.get("company"), existing.get("title"))
            ),
            None,
        )
        if fuzzy_match is not None:
            _merge_source(fuzzy_match, item, norm_u)
            stats["deduped_by_fuzzy"] += 1
            stats["deduped_count"] += 1
            continue

        item["canonical_url"] = norm_u or url
        item["job_key"] = key
        if matched_refresh_key:
            item["_refresh_key"] = matched_refresh_key
        portal = str(item.get("portal") or item.get("source") or "").strip()
        item.setdefault("sources", [portal] if portal else [])
        item.setdefault("also_found_on", [])
        kept.append(item)
        if norm_u:
            batch_urls[norm_u] = item
        batch_keys[key] = item
        batch_records.append(item)

    stats["unique_count"] = len(kept)
    return kept, stats
