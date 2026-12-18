#!/usr/bin/env python3
"""GET a page with browser headers: the 403 retry from 09-web-research.md.

WebFetch sends a bot-identifying user agent and many corporate, bank and
recruiter sites answer it with 403 while serving the same page to a browser.
This script is the retry. It exists as a script, rather than as a documented
curl command, so that the workflow's pre-approved grant can name
`python tools/fetch_page.py` instead of `curl`: a curl grant with a free tail
is also an upload channel, this is not.

Properties, each pinned by tests/test_fetch_page.py:

  * GET only. The curl argv is fixed; there is no code path that sends a
    request body, a form, or a file, and the URL comes after `--` so it can
    never be parsed as an option. There is no fallback without curl: gate()
    needs curl too and reports UNCONFIRMED without it.
  * http(s) only. Any other scheme exits 2 before anything else happens.
  * Public hosts only, with limits. gate() refuses a host that resolves to
    any loopback, private, link-local or unique-local address, on every hop,
    before a request is made to it; curl's URL globbing is off. The page GET
    takes robots_check.route() too: direct, it is re-checked and pinned to the
    checked addresses; behind a proxy that resolves names itself, it goes
    through exactly the proxy gate() used and the host is only pre-screened
    locally, since the proxy resolves the name again. Non-ASCII host names
    must be given in punycode (xn--) form.
  * robots.txt is enforced, not advised. robots_check.gate() runs before each
    GET, including redirect targets, and a non-zero gate exits 1 with its
    message; no flag skips it. The retry is for firewalls on sites whose
    published policy allows access, never for sites that said no.
  * Fetched content never lands in the repo or outside the temp directory.
    --out defaults to the system temp directory; a path that, or whose
    directory, resolves inside the repo root or outside the system temp
    directory and /tmp (not on Windows) is refused, as is one that cannot be
    resolved.
  * Bounded: 45 s, 5 redirects, 10 MB, and the size cap is applied after
    Content-Encoding is undone. Local DNS lookups have no time limit of their
    own, and the 45 s does not bound them.

Usage:
  python3 tools/fetch_page.py <url> [--out PATH] [--text] [--max-chars N]

Prints `HTTP <code> size=<bytes> saved=<path>` and exits 0 whatever the HTTP
status - the status is information for the escalation order, not a failure.
With --text, also prints the tag-stripped page text (script/style/noscript/svg/
template and comments removed, including when the closer is missing, entities
unescaped, whitespace folded), capped at
--max-chars (default 6000), after a `--- text ---` line. A saved body that is
not valid UTF-8 is decoded by the charset the page declares (page_decode.py).

Exit codes: 0 fetched; 1 refused by robots policy (go to escalation step 4);
2 usage or transport error.
"""

import argparse
from functools import lru_cache
import hashlib
import html
import json
import os
import re
import string
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote, urljoin, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from page_decode import decode_page  # noqa: E402
from robots_check import BROWSER, gate, route  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
ACCEPT = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
ACCEPT_LANGUAGE = "en-GB,en;q=0.9"
TIMEOUT_SECONDS = 45
MAX_REDIRECTS = 5
MAX_BYTES = 10 * 1024 * 1024
MAX_JSON_SCRIPT_BYTES = 512 * 1024
MAX_NEXT_DATA_CHARS = 12_000

_SCRIPT_TAG_RE = re.compile(r"<script\b([^>]*)>(.*?)</script\s*>", re.I | re.S)
_LINK_TAG_RE = re.compile(r"<link\b([^>]*)>", re.I | re.S)
_META_TAG_RE = re.compile(r"<meta\b([^>]*)>", re.I | re.S)
_TITLE_TAG_RE = re.compile(r"<title\b[^>]*>(.*?)</title\s*>", re.I | re.S)
_H1_TAG_RE = re.compile(r"<h1\b[^>]*>(.*?)</h1>", re.I | re.S)
_ATTR_RE = re.compile(r"([^\s=/\"'>]+)\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>\"']+))")
_ISO_DATE_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")
_URL_ONLY_RE = re.compile(r"^https?://\S+$", re.I)
_NEXT_SKIP_KEYS = frozenset(
    {
        "buildId",
        "assetPrefix",
        "nextExport",
        "autoExport",
        "isFallback",
        "scriptLoader",
        "gssp",
        "gip",
        "locale",
        "locales",
        "defaultLocale",
        "__N_SSP",
        "__N_SSG",
    }
)
_NEXT_LABEL_KEYS = frozenset(
    {"title", "jobtitle", "company", "companyname", "location", "employmenttype", "department", "salary"}
)


@lru_cache(maxsize=1)
def _curl_supports_compressed() -> bool:
    """Return whether the bare curl used for fetching can decode content."""
    try:
        proc = subprocess.run(
            ["curl", "--version"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0 and bool(
        re.search(r"^Features:.*\b(?:libz|brotli|zstd)\b", proc.stdout, re.IGNORECASE | re.MULTILINE)
    )


def build_curl_argv(url: str, out: Path, headers: Path, timeout: float, opts=()) -> list:
    """One GET without automatic redirects, so the next hop can be gated.
    opts are robots_check.route()'s, which keep it on the host gate() checked."""
    compressed = ["--compressed"] if _curl_supports_compressed() else []
    return [
        "curl", "-q", "-sS", "--globoff",
        "--max-redirs", "0",
        "--max-time", str(timeout),
        "--max-filesize", str(MAX_BYTES),
        *compressed,
        *opts,
        "-A", BROWSER,
        "-H", f"Accept: {ACCEPT}",
        "-H", f"Accept-Language: {ACCEPT_LANGUAGE}",
        "-D", str(headers),
        "-o", str(out),
        "-w", "%{http_code}",
        "--", url,
    ]


def _location(header_text: str) -> str | None:
    """Read Location from the final response (a proxy may add an earlier one)."""
    for block in reversed(re.split(r"\r?\n\r?\n", header_text)):
        if not block.startswith("HTTP/"):
            continue
        for line in block.splitlines():
            if line.lower().startswith("location:"):
                return line.partition(":")[2].strip()
        break
    return None


def fetch_with_curl(url: str, out: Path, timeout: float) -> tuple[int, str | None]:
    fd, header_name = tempfile.mkstemp(prefix=".fetch_page_headers.")
    os.close(fd)  # curl must be able to open it on Windows too
    headers = Path(header_name)
    try:
        opts, env = route(urlsplit(url))
        proc = subprocess.run(
            build_curl_argv(url, out, headers, timeout, opts),
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=env, timeout=timeout + 15,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"curl exit {proc.returncode}")
        code = int(proc.stdout.strip())
        location = _location(headers.read_text(encoding="iso-8859-1"))
    finally:
        headers.unlink(missing_ok=True)
    if out.stat().st_size > MAX_BYTES:
        raise RuntimeError(f"response exceeds {MAX_BYTES} bytes after decompression")
    return code, location


def _parse_attrs(raw: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for m in _ATTR_RE.finditer(raw or ""):
        value = m.group(2) if m.group(2) is not None else m.group(3) if m.group(3) is not None else (m.group(4) or "")
        out[m.group(1).lower()] = html.unescape(value).strip()
    return out


def _normalize_iso_date(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    m = _ISO_DATE_PREFIX_RE.match(text)
    return m.group(1) if m else None


def normalize_employment_type(value: Any) -> str | None:
    if isinstance(value, list):
        for item in value:
            normed = normalize_employment_type(item)
            if normed:
                return normed
        return None
    if not isinstance(value, str):
        return None
    raw = value.strip().casefold().replace("-", "_").replace(" ", "_")
    if not raw:
        return None
    if raw in {"full_time", "fulltime", "permanent"} or "full_time" in raw:
        return "full_time"
    if raw in {"part_time", "parttime"} or "part_time" in raw:
        return "part_time"
    if "contract" in raw or "contractor" in raw or "fixed_term" in raw or "temporary" in raw:
        return "contract"
    if "freelance" in raw:
        return "freelance"
    if "intern" in raw:
        return "contract"
    return None


def _is_job_posting_type(value: Any) -> bool:
    if isinstance(value, str):
        tail = value.rsplit("/", 1)[-1].strip().casefold()
        return tail == "jobposting"
    if isinstance(value, list):
        return any(_is_job_posting_type(v) for v in value)
    return False


def _find_job_posting_node(node: Any) -> dict[str, Any] | None:
    if isinstance(node, dict):
        if _is_job_posting_type(node.get("@type")):
            return node
        graph = node.get("@graph")
        if isinstance(graph, list):
            found = _find_job_posting_node(graph)
            if found is not None:
                return found
        for val in node.values():
            if isinstance(val, (dict, list)):
                found = _find_job_posting_node(val)
                if found is not None:
                    return found
    elif isinstance(node, list):
        for item in node:
            found = _find_job_posting_node(item)
            if found is not None:
                return found
    return None


def _extract_org_name(org: Any) -> str | None:
    if isinstance(org, str):
        return org.strip() or None
    if isinstance(org, dict):
        name = org.get("name")
        if isinstance(name, str) and name.strip():
            return name.strip()
    if isinstance(org, list):
        for item in org:
            name = _extract_org_name(item)
            if name:
                return name
    return None


def _extract_single_location(loc: Any) -> str | None:
    if isinstance(loc, str):
        return loc.strip() or None
    if not isinstance(loc, dict):
        return None
    parts: list[str] = []
    addr = loc.get("address")
    if isinstance(addr, str) and addr.strip():
        parts.append(addr.strip())
    elif isinstance(addr, dict):
        for key in ("addressLocality", "addressRegion", "addressCountry"):
            val = addr.get(key)
            if isinstance(val, dict):
                val = val.get("name")
            if isinstance(val, str) and val.strip() and val.strip() not in parts:
                parts.append(val.strip())
    name = loc.get("name")
    if not parts and isinstance(name, str) and name.strip():
        parts.append(name.strip())
    return ", ".join(parts) if parts else None


def _extract_job_location(job_loc: Any, loc_type: Any = None) -> str | None:
    locations: list[str] = []
    items = job_loc if isinstance(job_loc, list) else [job_loc]
    for item in items:
        text = _extract_single_location(item)
        if text and text not in locations:
            locations.append(text)
    if isinstance(loc_type, str) and "telecommute" in loc_type.casefold():
        if not any("remote" in loc.casefold() for loc in locations):
            locations.append("Remote")
    return "; ".join(locations) if locations else None


def extract_canonical_url(markup: str) -> str | None:
    """Extract canonical or og:url from HTML metadata if valid http(s)."""
    candidates: list[str] = []
    for m in _LINK_TAG_RE.finditer(markup or ""):
        attrs = _parse_attrs(m.group(1))
        rel_tokens = {tok.lower() for tok in (attrs.get("rel") or "").split()}
        if "canonical" in rel_tokens and attrs.get("href"):
            candidates.append(attrs["href"])
    for m in _META_TAG_RE.finditer(markup or ""):
        attrs = _parse_attrs(m.group(1))
        prop = (attrs.get("property") or attrs.get("name") or "").lower()
        if prop == "og:url" and attrs.get("content"):
            candidates.append(attrs["content"])
    for raw in candidates:
        candidate = raw.strip()
        try:
            parts = urlsplit(candidate)
        except ValueError:
            continue
        if parts.scheme.lower() in ("http", "https") and parts.netloc:
            return candidate
    return None


def extract_html_title_hint(markup: str) -> str | None:
    """Extract a plain title hint from og:title, <h1>, or <title> (untrusted data)."""
    for m in _META_TAG_RE.finditer(markup or ""):
        attrs = _parse_attrs(m.group(1))
        prop = (attrs.get("property") or attrs.get("name") or "").lower()
        if prop == "og:title" and attrs.get("content"):
            text = re.sub(r"\s+", " ", attrs["content"]).strip()
            if text:
                return text[:200]
    for pattern in (_H1_TAG_RE, _TITLE_TAG_RE):
        m = pattern.search(markup or "")
        if m:
            raw = html.unescape(re.sub(r"(?s)<[^>]+>", " ", m.group(1)))
            text = re.sub(r"\s+", " ", raw).strip()
            if text:
                return text[:200]
    return None


def extract_job_jsonld(markup: str, *, max_bytes: int = MAX_JSON_SCRIPT_BYTES) -> dict[str, Any] | None:
    """Parse <script type='application/ld+json'> JobPosting schema before script stripping."""
    for m in _SCRIPT_TAG_RE.finditer(markup or ""):
        attrs = _parse_attrs(m.group(1))
        stype = (attrs.get("type") or "").split(";", 1)[0].strip().lower()
        if stype != "application/ld+json":
            continue
        body = m.group(2).strip()
        if not body or len(body.encode("utf-8", errors="replace")) > max_bytes:
            continue
        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            continue
        node = _find_job_posting_node(data)
        if node is None:
            continue
        title = node.get("title") or node.get("name")
        title_str = title.strip() if isinstance(title, str) and title.strip() else None
        raw_desc = node.get("description")
        desc_str = ""
        if isinstance(raw_desc, str) and raw_desc.strip():
            desc_str = raw_desc.strip()
            if "<" not in desc_str and ("&lt;" in desc_str or "&gt;" in desc_str):
                desc_str = html.unescape(desc_str)
        raw_url = node.get("url")
        url_str = None
        if isinstance(raw_url, str) and raw_url.strip():
            parts = urlsplit(raw_url.strip())
            if parts.scheme.lower() in ("http", "https") and parts.netloc:
                url_str = raw_url.strip()
        return {
            "title": title_str,
            "company": _extract_org_name(node.get("hiringOrganization")),
            "location": _extract_job_location(node.get("jobLocation"), node.get("jobLocationType")),
            "posted_date": _normalize_iso_date(node.get("datePosted")),
            "valid_through": _normalize_iso_date(node.get("validThrough")),
            "employment_type": normalize_employment_type(node.get("employmentType")),
            "description": desc_str,
            "url": url_str,
        }
    return None


def extract_next_data_text(
    markup: str,
    *,
    max_bytes: int = MAX_JSON_SCRIPT_BYTES,
    max_chars: int = MAX_NEXT_DATA_CHARS,
) -> str:
    """Bounded fallback extraction from <script id='__NEXT_DATA__'> when JSON-LD is absent."""
    for m in _SCRIPT_TAG_RE.finditer(markup or ""):
        attrs = _parse_attrs(m.group(1))
        if attrs.get("id") != "__NEXT_DATA__":
            continue
        body = m.group(2).strip()
        if not body or len(body.encode("utf-8", errors="replace")) > max_bytes:
            return ""
        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            return ""
        chunks: list[str] = []
        seen: set[str] = set()
        total_len = 0

        def walk(node: Any, key_name: str = "") -> None:
            nonlocal total_len
            if total_len >= max_chars:
                return
            if isinstance(node, dict):
                for k, v in node.items():
                    if str(k) in _NEXT_SKIP_KEYS:
                        continue
                    walk(v, str(k))
            elif isinstance(node, list):
                for item in node:
                    walk(item, key_name)
            elif isinstance(node, str):
                text = node.strip()
                if not text or _URL_ONLY_RE.match(text):
                    return
                if "<" in text and ">" in text:
                    text = _strip_html_plain(text, max_chars)
                else:
                    text = html.unescape(text)
                    text = re.sub(r"\s+", " ", text).strip()
                is_labeled = key_name.casefold() in _NEXT_LABEL_KEYS
                if len(text) < (3 if is_labeled else 20):
                    return
                if not any(ch.isalpha() for ch in text):
                    return
                if text not in seen:
                    seen.add(text)
                    line = f"{key_name}: {text}" if is_labeled and key_name else text
                    chunks.append(line)
                    total_len += len(line) + 1

        root_node = data.get("props", {}).get("pageProps", data) if isinstance(data, dict) else data
        walk(root_node)
        return "\n".join(chunks)[:max_chars].strip()
    return ""


def _strip_html_plain(markup: str, limit: int) -> str:
    text = re.sub(r"(?s)<!--.*?(?:-->|\Z)", " ", markup)
    text = re.sub(
        r"(?is)<(script|style|noscript|svg|template)\b[^>]*>.*?(?:</\1\s*>|\Z)",
        " ",
        text,
    )
    text = html.unescape(re.sub(r"(?s)<[^>]+>", " ", text))
    text = re.sub(r"[ \t\xa0]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    return text[:limit]


def extract_posting_from_html(markup: str, *, max_chars: int = MAX_NEXT_DATA_CHARS) -> dict[str, Any]:
    """Extract structured JobPosting JSON-LD first, then visible HTML / __NEXT_DATA__ fallback."""
    canonical_url = extract_canonical_url(markup)
    jsonld = extract_job_jsonld(markup)
    if jsonld and jsonld.get("description"):
        return {
            "source_kind": "jsonld",
            "canonical_url": canonical_url or jsonld.get("url"),
            "structured": {
                "title": jsonld.get("title"),
                "company": jsonld.get("company"),
                "location": jsonld.get("location"),
                "posted_date": jsonld.get("posted_date"),
                "deadline": jsonld.get("valid_through"),
                "employment_type": jsonld.get("employment_type"),
                "url": jsonld.get("url") or canonical_url,
            },
            "description_raw": jsonld["description"],
        }
    visible = _strip_html_plain(markup, max_chars)
    if len(visible) < 150:
        next_text = extract_next_data_text(markup, max_chars=max_chars)
        if next_text and len(next_text) > len(visible):
            return {
                "source_kind": "next_data",
                "canonical_url": canonical_url or (jsonld.get("url") if jsonld else None),
                "structured": {
                    "title": (jsonld.get("title") if jsonld else None) or extract_html_title_hint(markup),
                    "company": jsonld.get("company") if jsonld else None,
                    "location": jsonld.get("location") if jsonld else None,
                    "posted_date": jsonld.get("posted_date") if jsonld else None,
                    "deadline": jsonld.get("valid_through") if jsonld else None,
                    "employment_type": jsonld.get("employment_type") if jsonld else None,
                    "url": (jsonld.get("url") if jsonld else None) or canonical_url,
                },
                "description_raw": next_text,
            }
    return {
        "source_kind": "html",
        "canonical_url": canonical_url or (jsonld.get("url") if jsonld else None),
        "structured": {
            "title": (jsonld.get("title") if jsonld else None) or extract_html_title_hint(markup),
            "company": jsonld.get("company") if jsonld else None,
            "location": jsonld.get("location") if jsonld else None,
            "posted_date": jsonld.get("posted_date") if jsonld else None,
            "deadline": jsonld.get("valid_through") if jsonld else None,
            "employment_type": jsonld.get("employment_type") if jsonld else None,
            "url": (jsonld.get("url") if jsonld else None) or canonical_url,
        },
        "description_raw": markup,
    }


def strip_tags(markup: str, limit: int) -> str:
    """Plain text from HTML: parse JSON-LD JobPosting before dropping script/style/
    noscript/svg/template and comments, strip tags, unescape entities, fold whitespace.
    Falls back to bounded __NEXT_DATA__ text if JSON-LD is absent and visible body is short.
    """
    jsonld = extract_job_jsonld(markup)
    if jsonld and jsonld.get("description"):
        meta_lines = []
        for label, key in (
            ("Title", "title"),
            ("Company", "company"),
            ("Location", "location"),
            ("Posted", "posted_date"),
            ("Deadline", "valid_through"),
            ("Employment Type", "employment_type"),
        ):
            if jsonld.get(key):
                meta_lines.append(f"{label}: {jsonld[key]}")
        desc_plain = _strip_html_plain(jsonld["description"], limit)
        combined = ("\n".join(meta_lines) + "\n\n" + desc_plain).strip() if meta_lines else desc_plain
        return combined[:limit]
    text = _strip_html_plain(markup, limit)
    if len(text) < 150:
        next_text = extract_next_data_text(markup, max_chars=limit)
        if next_text and len(next_text) > len(text):
            return next_text[:limit]
    return text


def _default_out(url: str) -> Path:
    digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:12]
    return Path(tempfile.gettempdir()) / f"fetch_page_{digest}.html"


def _inside_temp(path: Path) -> bool:
    resolved = path.resolve()
    roots = {Path(tempfile.gettempdir()).resolve()}
    if os.name != "nt":
        roots.add(Path("/tmp").resolve())
    return any(resolved.is_relative_to(root) for root in roots)


def _inside_repo(path: Path) -> bool:
    # Compare by identity, not by spelling: on a case-insensitive filesystem
    # (macOS and Windows defaults) `/users/x/repo/notes.md` resolves to a
    # string that is not under ROOT yet lands in the repo. Walk up to the
    # nearest existing ancestor - the target itself is usually not there yet -
    # and ask the OS whether any ancestor is the repo root.
    candidate = path.expanduser()
    if not candidate.is_absolute():
        candidate = Path.cwd() / candidate
    probe = candidate
    while not probe.exists():
        parent = probe.parent
        if parent == probe:
            return False
        probe = parent
    for ancestor in (probe, *probe.parents):
        try:
            if os.path.samefile(ancestor, ROOT):
                return True
        except OSError:
            return False
    return False


def _force_utf8_output() -> None:
    """Write UTF-8 whatever the host's default encoding is.

    A piped stdout on Windows defaults to the ANSI code page (cp1252 on most
    Western installs), so printing a page with characters outside it raised
    UnicodeEncodeError before the workflow saw any output.
    """
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)  # absent on a StringIO under test
        if reconfigure:
            reconfigure(encoding="utf-8")


def main(argv=None) -> int:
    _force_utf8_output()
    parser = argparse.ArgumentParser(
        prog="fetch_page.py",
        description="GET a page with browser headers (robots.txt enforced); see module docstring.",
    )
    parser.add_argument("url")
    parser.add_argument("--out", type=Path, default=None,
                        help="where to save the body: the file and its directory must be in the system temp dir or /tmp (not on Windows), never inside the repo (default: system temp dir)")
    parser.add_argument("--text", action="store_true", help="also print the tag-stripped text")
    parser.add_argument("--max-chars", type=int, default=6000, help="cap for --text (default 6000)")
    args = parser.parse_args(argv)

    scheme = urlsplit(args.url).scheme.lower()
    if scheme not in ("http", "https"):
        print(f"fetch_page: only http(s) URLs are fetched, got scheme {scheme!r}", file=sys.stderr)
        return 2

    out = args.out if args.out is not None else _default_out(args.url)
    try:
        out = out.expanduser()
        in_repo = _inside_repo(out.resolve()) or _inside_repo(out.parent.resolve())
        in_temp = _inside_temp(out) and _inside_temp(out.parent)
    except (OSError, RuntimeError) as exc:
        print(f"fetch_page: cannot resolve the --out path ({out}): {exc}", file=sys.stderr)
        return 2
    if in_repo:
        print(
            f"fetch_page: refusing to write inside the repo ({out}); fetched content is "
            "untrusted and belongs in the session scratchpad or the temp directory",
            file=sys.stderr,
        )
        return 2
    if not in_temp:
        print(
            f"fetch_page: refusing to write outside the temp directory ({out}); fetched content "
            "is untrusted and belongs in the session scratchpad or the temp directory",
            file=sys.stderr,
        )
        return 2

    try:
        current = args.url
        deadline = None
        for redirects in range(MAX_REDIRECTS + 1):
            scheme = urlsplit(current).scheme.lower()
            if scheme not in ("http", "https"):
                raise RuntimeError("redirect target is not http(s)")
            rc, message = gate(current)
            print(message)
            if rc != 0:
                print(
                    "fetch_page: refused - robots.txt does not permit this path, so the "
                    "browser-header retry does not run. Go to escalation step 4: search for "
                    "the employer's own posting."
                )
                return 1
            if deadline is None:
                deadline = time.monotonic() + TIMEOUT_SECONDS
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("fetch exceeded the time limit")
            out.parent.mkdir(parents=True, exist_ok=True)
            fd, body_name = tempfile.mkstemp(dir=out.parent, prefix=".fetch_page.", suffix=".tmp")
            os.close(fd)  # curl may reopen the path on Windows
            body = Path(body_name)
            try:
                code, location = fetch_with_curl(current, body, remaining)
                if code in (301, 302, 303, 307, 308) and location:
                    if redirects == MAX_REDIRECTS:
                        raise RuntimeError(f"more than {MAX_REDIRECTS} redirects")
                    # Encode the header's raw bytes before resolving; preserve Unicode in the base URL.
                    current = urljoin(current, quote(location, encoding="iso-8859-1", safe=string.punctuation))
                    continue
                os.replace(body, out)
                status = f"HTTP {code} size={out.stat().st_size}"
                break
            finally:
                body.unlink(missing_ok=True)
    except Exception as exc:  # transport failures of any shape: report, exit 2
        # Only RuntimeError text is ours; other messages can quote a site-controlled URL.
        detail = f": {exc}" if type(exc) is RuntimeError else ""
        print(f"fetch_page: {type(exc).__name__}{detail}", file=sys.stderr)
        return 2

    print(f"{status} saved={out}")
    if args.text:
        print("--- text ---")
        print(strip_tags(decode_page(out.read_bytes()), args.max_chars))
    return 0


if __name__ == "__main__":
    sys.exit(main())
