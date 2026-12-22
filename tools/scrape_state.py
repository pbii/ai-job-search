#!/usr/bin/env python3
"""Keep /scrape's growing history out of the agent context.

Pass a JSON array of search hits to `candidates` before fetching details, then
pass the enriched entries to `store`. Both commands deduplicate against the
current history and tracker; `store` writes the history atomically.
"""

import argparse
import json
import sys
from pathlib import Path
from urllib.parse import urlsplit

from job_key import make_key
from rank_state import FETCH_ERROR_MAX, STATE, TRACKER, _force_utf8_output, load_state, norm, save_state, tracker_pairs

VALID_STATUSES = ("new", "skipped", "expired", "unreachable")
VALID_SOURCES = ("cli", "websearch", "ats_api", "manual_html", "api")


def read_jobs(path: Path) -> list:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read {path}: {exc}") from exc
    if isinstance(data, dict):
        data = data.get("results")
    if not isinstance(data, list):
        raise ValueError("results must be a JSON array of jobs")
    return data


def identity(job: dict) -> tuple[str, tuple[str, str]]:
    for field in ("title", "url"):
        if not isinstance(job.get(field), str) or not job[field].strip():
            raise ValueError(f"job needs a non-empty {field}")
    # The portal contract (add-portal.md) says a missing value is null, never
    # omitted, and freehire, linkedin and jobindex all emit `company: null`
    # for a posting whose employer the board does not name. That is a real
    # posting, not a portal data error: identity is the URL plus the
    # (company, title) pair with an empty company half, and job_key's own
    # fallback ("unknown-company") keys it on store.
    company = job.get("company")
    if company is not None and not isinstance(company, str):
        raise ValueError("job has a non-string company")
    url = job["url"].strip()
    parsed = urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"job has an invalid posting URL: {url}")
    return url.rstrip("/"), (norm(company), norm(job["title"]))


def _capture_has_text(root: Path | None, rel_path: str) -> bool:
    if root is None or not rel_path:
        return True
    try:
        base = root.resolve()
        target = (base / rel_path).resolve()
        target.relative_to(base)
    except (OSError, ValueError):
        return False
    if not target.is_file():
        return False
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    if not isinstance(data, dict):
        return False
    return bool(str(data.get("raw_text") or "").strip() or str(data.get("raw_html") or "").strip())


def is_entry_healthy(entry: dict, *, root: Path | None = None) -> bool:
    """Return False if an existing seen entry is unreachable/error/empty and should refresh on re-import."""
    status = str(entry.get("status") or "").strip().lower()
    if status in ("unreachable", "error", "butuh_manual"):
        return False
    if entry.get("last_fetch_error") or entry.get("error"):
        return False
    if str(entry.get("expired_reason") or "").strip().lower() == "unreachable":
        return False
    if status in ("ranked", "drafted", "applied", "skipped"):
        return True
    title = str(entry.get("title") or "").strip()
    if title in ("", "-", "Untitled Posting"):
        return False
    raw_rel = str(entry.get("raw_capture_path") or "").strip()
    if raw_rel and not _capture_has_text(root, raw_rel):
        return False
    return True


def _index_seen(seen: dict) -> tuple[dict[str, str], dict[tuple[str, str], str]]:
    url_to_key: dict[str, str] = {}
    pair_to_key: dict[tuple[str, str], str] = {}
    for k, entry in seen.items():
        if not isinstance(entry, dict):
            raise ValueError("job_scraper/seen_jobs.json contains a non-object entry")
        if isinstance(entry.get("url"), str) and entry["url"].strip():
            url_to_key.setdefault(entry["url"].strip().rstrip("/"), k)
        pair_to_key.setdefault((norm(entry.get("company")), norm(entry.get("title"))), k)
    return url_to_key, pair_to_key


def _find_seen_match(
    seen: dict,
    url_to_key: dict[str, str],
    pair_to_key: dict[tuple[str, str], str],
    url: str,
    pair: tuple[str, str],
    key: str,
) -> str | None:
    if url in url_to_key:
        return url_to_key[url]
    if pair in pair_to_key:
        return pair_to_key[pair]
    if key in seen:
        return key
    return None


def select(
    jobs: list,
    seen: dict,
    tracker: set,
    *,
    strict: bool = False,
    root: Path | None = None,
) -> tuple[list[dict], dict]:
    url_to_key, pair_to_key = _index_seen(seen)

    # The third identity is the key `store` will write under. The pair check
    # keeps accents (`norm` is NFC + casefold) while `make_key` folds them to
    # ASCII, so "Développeur Python" and "Developpeur Python" at one company
    # are two pairs but one key. Deduplicating on the key here means `store`
    # can never meet a collision it did not select around - which used to
    # raise mid-loop and lose the whole batch, the unrelated jobs included.
    selected = []
    counts = {"already_seen": 0, "already_applied": 0, "repeated_in_batch": 0, "invalid": []}
    batch_urls, batch_pairs, batch_keys = set(), set(), set()
    for index, job in enumerate(jobs):
        try:
            if not isinstance(job, dict):
                raise ValueError("job is not an object")
            url, pair = identity(job)
        except ValueError as exc:
            if strict:
                raise ValueError(f"job {index + 1}: {exc}") from exc
            counts["invalid"].append({"index": index, "error": str(exc)})
            continue
        key = make_key(job["company"], job["title"], job["url"])
        matched_key = _find_seen_match(seen, url_to_key, pair_to_key, url, pair, key)
        if pair in tracker:
            counts["already_applied"] += 1
        elif matched_key is not None and is_entry_healthy(seen[matched_key], root=root):
            counts["already_seen"] += 1
        elif url in batch_urls or pair in batch_pairs or key in batch_keys:
            counts["repeated_in_batch"] += 1
        else:
            selected.append(job)
            batch_urls.add(url)
            batch_pairs.add(pair)
            batch_keys.add(key)
    return selected, counts


def run(args) -> int:
    if args.state.exists():
        doc, seen = load_state(args.state)
    else:
        doc = {"seen": {}}
        seen = doc["seen"]
    if args.command == "history":
        domain = (args.domain or "").lower().strip(".")
        if not args.portal or not domain:
            raise ValueError("history needs --portal and --domain")
        count = 0
        for entry in seen.values():
            if not isinstance(entry, dict):
                continue
            if entry.get("portal") == args.portal:
                count += 1
            elif not entry.get("portal"):
                url = entry.get("url")
                try:
                    host = (urlsplit(url if isinstance(url, str) else "").hostname or "").lower()
                except ValueError:
                    continue
                if host == domain or host.endswith("." + domain):
                    count += 1
        print(json.dumps({"portal": args.portal, "prior_entries": count}))
        return 0

    jobs = read_jobs(args.results)
    state_root = args.state.parent.parent if args.state.parent.name == "job_scraper" else args.state.parent
    selected, counts = select(
        jobs,
        seen,
        tracker_pairs(args.tracker),
        strict=args.command == "store",
        root=state_root,
    )
    if args.command == "candidates":
        print(json.dumps({"selected": selected, **counts}, ensure_ascii=False))
        return 0

    added = []
    updated = []
    url_to_key, pair_to_key = _index_seen(seen)
    for job in selected:
        for field in ("first_seen", "posted_date", "deadline", "fit", "status", "portal", "source"):
            if field not in job:
                raise ValueError(f"job needs {field} before storage")
        status = job["status"]
        if status not in VALID_STATUSES:
            raise ValueError("job has an invalid fit or status")
        if job["source"] not in VALID_SOURCES or not isinstance(job["portal"], str):
            raise ValueError("job has an invalid portal or source")
        if status == "unreachable":
            if job["fit"] is not None:
                raise ValueError("unreachable job must not have a fit assessment (fit must be null)")
            raw_error = job.get("last_fetch_error") or job.get("fetch_error") or ""
            cleaned_error = " ".join(str(raw_error).split())[:FETCH_ERROR_MAX]
            if not cleaned_error:
                raise ValueError("unreachable job needs last_fetch_error")
            job["last_fetch_error"] = cleaned_error
            job.pop("fetch_error", None)
        elif job["source"] == "manual_html":
            if job["fit"] is not None and job["fit"] not in ("high", "medium", "low"):
                raise ValueError("job has an invalid fit or status")
        elif job["fit"] not in ("high", "medium", "low"):
            raise ValueError("job has an invalid fit or status")
        url, pair = identity(job)
        key = make_key(job["company"], job["title"], job["url"])
        matched_key = _find_seen_match(seen, url_to_key, pair_to_key, url, pair, key)
        if matched_key is not None:
            old_entry = seen[matched_key]
            if is_entry_healthy(old_entry, root=state_root):
                counts["already_seen"] += 1
                continue
            preserved_first_seen = old_entry.get("first_seen") or job["first_seen"]
            refreshed = dict(job)
            refreshed["first_seen"] = preserved_first_seen
            if refreshed.get("status") != "unreachable":
                for stale_field in ("last_fetch_error", "fetch_error", "fetch_attempts", "first_unreachable", "expired_reason", "manual_reason"):
                    refreshed.pop(stale_field, None)
            seen[matched_key] = refreshed
            updated.append(matched_key)
        else:
            seen[key] = job
            added.append(key)
            url_to_key[url] = key
            pair_to_key[pair] = key
    if added or updated:
        args.state.parent.mkdir(parents=True, exist_ok=True)
        save_state(args.state, doc)
    print(json.dumps({"added": added, "updated": updated, **counts}, ensure_ascii=False))
    return 0


def main() -> int:
    _force_utf8_output()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("candidates", "store", "history"))
    parser.add_argument("--results", type=Path)
    parser.add_argument("--portal")
    parser.add_argument("--domain")
    args = parser.parse_args()
    args.state, args.tracker = STATE, TRACKER
    try:
        if args.command != "history" and args.results is None:
            parser.error("candidates and store need --results")
        return run(args)
    except ValueError as exc:
        print(f"scrape_state: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
