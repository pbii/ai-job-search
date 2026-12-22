"""Deterministic, offline local CV text parser (no LLM, stdlib-only).

Parses raw extracted text from a PDF or DOCX CV into the structured dictionary
consumed by ``portal.cv_profile.validate_extracted_profile``:
  - name, email, phone, location, summary, skills, languages,
    experience, education, github_url, extra_urls

Strictly avoids fabricating missing values or populating ``salary_expectation``,
``status``, or ``constraints``.
"""

from __future__ import annotations

import re
from typing import Any

# Supported bilingual section headings (lowercase normalized keys -> canonical section).
SUMMARY_HEADERS: tuple[str, ...] = (
    "ringkasan",
    "ringkasan profesional",
    "profil",
    "profil singkat",
    "tentang",
    "tentang saya",
    "summary",
    "professional summary",
    "executive summary",
    "profile",
    "career summary",
    "career profile",
    "about",
    "about me",
    "objective",
    "career objective",
    "overview",
)

EXPERIENCE_HEADERS: tuple[str, ...] = (
    "pengalaman",
    "pengalaman kerja",
    "riwayat kerja",
    "riwayat pekerjaan",
    "karir",
    "karier",
    "experience",
    "work experience",
    "professional experience",
    "work history",
    "employment",
    "employment history",
    "career history",
)

EDUCATION_HEADERS: tuple[str, ...] = (
    "pendidikan",
    "riwayat pendidikan",
    "latar belakang pendidikan",
    "akademik",
    "education",
    "educational background",
    "academic background",
    "academics",
    "qualifications",
)

SKILLS_HEADERS: tuple[str, ...] = (
    "keahlian",
    "keterampilan",
    "kemampuan",
    "kompetensi",
    "keahlian teknis",
    "skill",
    "skills",
    "technical skills",
    "core skills",
    "key skills",
    "competencies",
    "core competencies",
    "tech stack",
    "technologies",
    "tools & technologies",
)

LANGUAGES_HEADERS: tuple[str, ...] = (
    "bahasa",
    "kemampuan bahasa",
    "penguasaan bahasa",
    "languages",
    "language",
    "language skills",
    "languages spoken",
)

PROJECTS_HEADERS: tuple[str, ...] = (
    "proyek",
    "proyek pilihan",
    "portofolio proyek",
    "project",
    "projects",
    "key projects",
    "selected projects",
    "personal projects",
)

CERTIFICATIONS_HEADERS: tuple[str, ...] = (
    "sertifikasi",
    "sertifikat",
    "lisensi & sertifikasi",
    "pelatihan",
    "certifications",
    "certificates",
    "licenses & certifications",
    "courses",
    "training",
)

EXTRA_NON_PROFILE_HEADERS: tuple[str, ...] = (
    "penghargaan",
    "awards",
    "publikasi",
    "publications",
    "organisasi",
    "organizations",
    "volunteer",
    "minat",
    "interests",
    "hobi",
    "hobbies",
    "referensi",
    "references",
    "gaji",
    "ekspektasi gaji",
    "salary",
    "salary expectation",
    "expected salary",
    "status",
    "constraints",
    "kendala",
    "preferensi",
)

SECTION_HEADER_MAP: dict[str, str] = {}
for _sec_name, _aliases in (
    ("summary", SUMMARY_HEADERS),
    ("experience", EXPERIENCE_HEADERS),
    ("education", EDUCATION_HEADERS),
    ("skills", SKILLS_HEADERS),
    ("languages", LANGUAGES_HEADERS),
    ("projects", PROJECTS_HEADERS),
    ("certifications", CERTIFICATIONS_HEADERS),
    ("ignored", EXTRA_NON_PROFILE_HEADERS),
):
    for _alias in _aliases:
        SECTION_HEADER_MAP[_alias] = _sec_name

# Month names (EN + ID) for date range anchors.
_MONTH_TOKEN = (
    r"(?:Jan(?:uari|uary)?|Feb(?:ruari|ruary)?|Mar(?:et|ch)?|Apr(?:il)?|"
    r"Mei|May|Jun(?:i|e)?|Jul(?:i|y)?|Agu(?:stus)?|Ags|Aug(?:ust)?|"
    r"Sep(?:t|tember)?|Okt(?:ober)?|Oct(?:ober)?|Nov(?:ember)?|Des(?:ember)?|Dec(?:ember)?)"
)
_START_DATE = rf"(?:(?:{_MONTH_TOKEN}[\s.,'-]+)?(?:19|20)\d{{2}}|(?:0?[1-9]|1[0-2])[/-](?:19|20)\d{{2}})"
_PRESENT_TOKEN = r"(?:Present|Current|Now|Ongoing|Sekarang|Saat\s+ini|Hingga\s+kini|Kini)"
_END_DATE = rf"(?:{_START_DATE}|{_PRESENT_TOKEN})"
_DATE_CONN = r"(?:\s*(?:-|–|—|to|s\.?d\.?|hingga|sampai)\s*)"

DATE_RANGE_RE = re.compile(
    rf"(?<![\d/])({_START_DATE}{_DATE_CONN}{_END_DATE})(?![\d/])",
    re.IGNORECASE,
)
SINGLE_YEAR_OR_MONTH_RE = re.compile(
    rf"(?<![\d/])((?:{_MONTH_TOKEN}[\s.,'-]+)?(?:19|20)\d{{2}})(?![\d/])",
    re.IGNORECASE,
)

SUPPORTED_DATE_PATTERNS: tuple[str, ...] = (
    "YYYY - YYYY / YYYY-YYYY / YYYY - Present / YYYY - Sekarang",
    "Mon YYYY - Mon YYYY / Mon YYYY - Present / Mon YYYY - Sekarang (EN & ID months)",
    "MM/YYYY - MM/YYYY / MM-YYYY - MM-YYYY / MM/YYYY - Present/Sekarang",
    "Single graduation year / Mon YYYY (education anchor)",
)

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
_FULL_URL_RE = re.compile(r"https?://[^\s<>()\[\],;\"']+")
_SCHEMELESS_URL_RE = re.compile(
    r"(?<![\w@/.])(?:www\.)?(?:github\.com|gitlab\.com|linkedin\.com/(?:in|pub))/[A-Za-z0-9_.\-/%]+",
    re.IGNORECASE,
)
_PHONE_LABEL_RE = re.compile(
    r"(?:Phone|Tel(?:ephone)?|Telepon|Telp|HP|Mobile|WA|WhatsApp)\s*[:\-]\s*([+\d(][\d\s().\-]{6,22}\d)",
    re.IGNORECASE,
)
_PHONE_INLINE_RE = re.compile(
    r"(?:\+\d{1,3}[\s.\-]?(?:\(\d{1,4}\)[\s.\-]?)?|\b0[2-9]\d{1,3}[\s.\-]|\(\+?\d{1,4}\)[\s.\-]?)\d[\d\s.\-()]{5,18}\d"
)

_BULLET_PREFIX_RE = re.compile(r"^\s*(?:[-*•◦▪‣–—]+|\d+[.)])\s+")
_PROTECTED_LINE_RE = re.compile(
    r"^\s*(?:expected\s+salary|salary(?:\s+expectation)?|ekspektasi\s+gaji|gaji|"
    r"notice\s+period|willingness\s+to\s+relocate|constraints|kendala|status\s*[:\-])",
    re.IGNORECASE,
)

_LOCATION_LABEL_RE = re.compile(
    r"^(?:Lokasi|Location|Domisili|Alamat|Address|Based\s+in|City)\s*[:\-]\s*(.+)$",
    re.IGNORECASE,
)
_EXPLICIT_CITY_COUNTRY_RE = re.compile(
    r"^([A-Za-z][A-Za-z .'-]{1,30}),\s*"
    r"(Indonesia|Malaysia|Singapore|Singapura|Thailand|Vietnam|Philippines|Japan|Jepang|"
    r"Germany|Jerman|Netherlands|Belanda|United\s+Kingdom|UK|United\s+States|USA|Australia|"
    r"Canada|France|India|South\s+Korea|DKI\s+Jakarta|Jawa\s+Barat|Jawa\s+Tengah|Jawa\s+Timur|"
    r"Bali|Banten|Yogyakarta|[A-Z]{2})$"
)

_NAME_LABEL_RE = re.compile(r"^(?:Nama(?:\s+Lengkap)?|Full\s*Name|Name)\s*[:\-]\s*(.+)$", re.IGNORECASE)
_NON_NAME_WORDS = {
    "cv",
    "resume",
    "curriculum",
    "vitae",
    "daftar",
    "riwayat",
    "hidup",
    "profil",
    "profile",
    "engineer",
    "developer",
    "manager",
    "designer",
    "analyst",
    "consultant",
    "architect",
    "director",
    "specialist",
    "intern",
    "backend",
    "frontend",
    "fullstack",
    "software",
}

_COMPANY_HINT_RE = re.compile(
    r"\b(?:PT|CV|Inc\.?|Corp\.?|Corporation|Ltd\.?|LLC|GmbH|Tbk|Lab|Labs|Studio|"
    r"Bank|Teknologi|Solutions|Systems|Group|Digital|Media|Software|Consulting|Co\.)\b",
    re.IGNORECASE,
)
_DEGREE_HINT_RE = re.compile(
    r"\b(?:S\.?\s*[123]|D[1-4]|Sarjana|Magister|Doktor|Diploma|"
    r"B\.?\s*Sc\.?|B\.?\s*Eng\.?|B\.?\s*A\.?|B\.?\s*Com\.?|"
    r"M\.?\s*Sc\.?|M\.?\s*Eng\.?|M\.?\s*B\.?A\.?|M\.?\s*Kom\.?|S\.?\s*Kom\.?|S\.?\s*T\.?|"
    r"Ph\.?\s*D\.?|Bachelor(?:'s)?|Master(?:'s)?|Associate|Doctorate|High\s+School|SMK|SMA)\b",
    re.IGNORECASE,
)
_INSTITUTION_HINT_RE = re.compile(
    r"\b(?:Universitas|Institut|Sekolah\s+Tinggi|Politeknik|Akademi|"
    r"University|Institute|College|School|Academy|Polytechnic|Univ\.?)\b",
    re.IGNORECASE,
)
_TOPICS_LABEL_RE = re.compile(
    r"^(?:Topik|Konsentrasi|Fokus|Skripsi|Thesis|Topics?|Coursework|Focus|Major|GPA|IPK)\s*[:\-]\s*(.+)$",
    re.IGNORECASE,
)
_SKILL_CATEGORY_RE = re.compile(
    r"^(?:Languages|Programming(?:\s+Languages)?|Frameworks|Libraries|Databases|Tools|"
    r"Cloud|DevOps|Backend|Frontend|Mobile|Other|Core|Technical|Bahasa\s+Pemrograman|Alat)\s*:\s*(.+)$",
    re.IGNORECASE,
)


def _normalize_header_token(line: str) -> str:
    cleaned = re.sub(r"^[#*\s\-_=|•▪]+", "", line.strip())
    cleaned = re.sub(r"[\s:.\-_=|]+$", "", cleaned)
    return " ".join(cleaned.lower().split())


def _detect_section_line(line: str) -> tuple[str | None, str]:
    """Return ``(section_name, inline_content)`` if *line* is a section heading or ``Section: inline``."""
    stripped = line.strip()
    if not stripped or _BULLET_PREFIX_RE.match(stripped):
        return None, ""

    # 1. Exact standalone header (e.g., "PENGALAMAN KERJA", "Work Experience:", "## Skills")
    norm = _normalize_header_token(stripped)
    if norm in SECTION_HEADER_MAP:
        return SECTION_HEADER_MAP[norm], ""

    # 2. Inline single-line section prefix: "Skills: Python, Go" or "Ringkasan: ..."
    if ":" in stripped and not stripped.lower().startswith(("http:", "https:", "mailto:")):
        left, right = stripped.split(":", 1)
        left_norm = _normalize_header_token(left)
        if left_norm in SECTION_HEADER_MAP:
            return SECTION_HEADER_MAP[left_norm], right.strip()

    # 3. Unknown short ALL-CAPS or trailing-colon heading (so unknown sections don't pollute neighbors)
    if (
        len(stripped) <= 45
        and not _EMAIL_RE.search(stripped)
        and not _FULL_URL_RE.search(stripped)
        and not DATE_RANGE_RE.search(stripped)
        and "@" not in stripped
        and "|" not in stripped
    ):
        words = norm.split()
        is_explicit_heading = (stripped.endswith(":") or stripped.isupper()) and 1 <= len(words) <= 4
        if (
            is_explicit_heading
            and words[0] not in {"email", "e-mail", "phone", "tel", "telepon", "hp", "wa", "whatsapp", "lokasi", "location", "domisili", "alamat", "address", "nama", "name", "github", "linkedin", "portfolio"}
            and not _PROTECTED_LINE_RE.match(stripped)
        ):
            return "ignored", ""

    return None, ""


def _extract_email(text: str) -> str:
    match = _EMAIL_RE.search(text)
    return match.group(0).strip()[:254] if match else ""


def _extract_urls(text: str) -> tuple[str, list[str]]:
    found: list[str] = []
    seen: set[str] = set()

    def _add(url: str) -> None:
        cleaned = url.strip().rstrip(".,;:)>]}")
        if not cleaned or "@" in cleaned.split("/")[0]:
            return
        if not cleaned.lower().startswith(("http://", "https://")):
            cleaned = f"https://{cleaned}"
        key = cleaned.casefold()
        if key not in seen:
            seen.add(key)
            found.append(cleaned[:300])

    for m in _FULL_URL_RE.finditer(text):
        _add(m.group(0))
    for m in _SCHEMELESS_URL_RE.finditer(text):
        _add(m.group(0))

    github_url = ""
    extra_urls: list[str] = []
    for url in found:
        low = url.lower()
        if not github_url and ("github.com/" in low or low.endswith("github.com")):
            github_url = url[:240]
        else:
            extra_urls.append(url)
    return github_url, extra_urls[:20]


def _is_valid_phone(candidate: str) -> bool:
    cleaned = candidate.strip()
    if DATE_RANGE_RE.search(cleaned):
        return False
    digits = re.sub(r"\D", "", cleaned)
    if not (8 <= len(digits) <= 15):
        return False
    if len(set(digits)) <= 1:
        return False
    return True


def _extract_phone(lines: list[str]) -> str:
    for line in lines:
        m = _PHONE_LABEL_RE.search(line)
        if m and _is_valid_phone(m.group(1)):
            return " ".join(m.group(1).split())[:60]
    for line in lines[:15]:
        for m in _PHONE_INLINE_RE.finditer(line):
            cand = " ".join(m.group(0).split())
            if _is_valid_phone(cand):
                return cand[:60]
    return ""


def _clean_contact_segment(seg: str) -> str:
    cleaned = _EMAIL_RE.sub("", seg)
    cleaned = _FULL_URL_RE.sub("", cleaned)
    cleaned = _SCHEMELESS_URL_RE.sub("", cleaned)
    cleaned = _PHONE_LABEL_RE.sub("", cleaned)
    return " ".join(cleaned.strip(" |•·/-").split())


def _extract_location(header_lines: list[str], all_lines: list[str]) -> str:
    # 1. Explicit label anywhere in top 25 lines
    for line in all_lines[:25]:
        for seg in re.split(r"\s*[|•·]\s*", line):
            m = _LOCATION_LABEL_RE.match(seg.strip())
            if m:
                val = " ".join(m.group(1).split()).strip(" .;,|")
                if val and not _EMAIL_RE.search(val) and "http" not in val.lower() and not _PROTECTED_LINE_RE.match(val):
                    return val[:160]

    # 2. Explicit City, Country / Province pattern inside top header lines
    for line in header_lines[:10]:
        if _PROTECTED_LINE_RE.match(line):
            continue
        for seg in re.split(r"\s*[|•·]\s*", line):
            cand = _clean_contact_segment(seg)
            if not cand or len(cand) > 55 or len(cand.split()) > 5:
                continue
            if _COMPANY_HINT_RE.search(cand) or _DEGREE_HINT_RE.search(cand) or _INSTITUTION_HINT_RE.search(cand):
                continue
            if _EXPLICIT_CITY_COUNTRY_RE.match(cand):
                return cand[:160]
    return ""


def _looks_like_name_candidate(raw_line: str) -> str:
    line = raw_line.lstrip("#* ").strip()
    m = _NAME_LABEL_RE.match(line)
    if m:
        val = " ".join(m.group(1).split()).strip()
        if 2 <= len(val) <= 80 and not any(ch.isdigit() for ch in val) and "@" not in val:
            return val
        return ""
    if not line or len(line) > 55 or ":" in line or "@" in line or "|" in line or "," in line:
        return ""
    if _BULLET_PREFIX_RE.match(raw_line) or _FULL_URL_RE.search(line) or _SCHEMELESS_URL_RE.search(line):
        return ""
    if any(ch.isdigit() for ch in line):
        return ""
    if _detect_section_line(line)[0] is not None:
        return ""
    if _EXPLICIT_CITY_COUNTRY_RE.match(line):
        return ""
    if _COMPANY_HINT_RE.search(line) or _INSTITUTION_HINT_RE.search(line) or _PROTECTED_LINE_RE.match(line):
        return ""

    words = line.split()
    if not (1 <= len(words) <= 5):
        return ""
    if any(w.lower().strip(".,") in _NON_NAME_WORDS for w in words):
        return ""
    # Every token must consist of letters (plus optional internal hyphen/apostrophe/dot)
    for w in words:
        if not re.match(r"^[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ'.\-]*\.?$", w):
            return ""
    return " ".join(words)


def _extract_name(header_lines: list[str]) -> str:
    for line in header_lines[:10]:
        cand = _looks_like_name_candidate(line)
        if cand:
            return cand[:160]
    return ""


def _clean_segment_tokens(text: str) -> list[str]:
    # Split on pipes or em/en-dashes used as column dividers
    parts = [p.strip(" ,;|-–—") for p in re.split(r"\s*\|\s*|\s+[–—]\s+", text)]
    return [p for p in parts if p]


def _extract_location_from_segments(segments: list[str]) -> tuple[str, list[str]]:
    loc = ""
    rest: list[str] = []
    for seg in segments:
        if not loc and _EXPLICIT_CITY_COUNTRY_RE.match(seg):
            loc = seg
        else:
            rest.append(seg)
    return loc, rest


def _parse_experience_header(header_lines: list[str], period: str) -> dict[str, Any]:
    """Extract title, company, period, location from a work entry's header lines."""
    entry: dict[str, Any] = {}
    if period:
        entry["period"] = period[:240]

    cleaned_lines: list[str] = []
    for line in header_lines:
        no_date = DATE_RANGE_RE.sub("", line)
        no_date = re.sub(
            r"\(\s*,?\s*([^()]*?)\s*\)",
            lambda m: f", {m.group(1).strip()}" if m.group(1).strip() else "",
            no_date,
        )
        no_date = " ".join(no_date.strip(" ,;|()[]–—-").split())
        if no_date:
            cleaned_lines.append(no_date)

    # Flatten header segments
    segments: list[str] = []
    for line in cleaned_lines:
        segments.extend(_clean_segment_tokens(line))

    # Extract explicit "Title at Company" or "Title di Company"
    if len(segments) == 1 and re.search(r"\s+(?:at|di)\s+", segments[0], re.IGNORECASE):
        left, right = re.split(r"\s+(?:at|di)\s+", segments[0], maxsplit=1, flags=re.IGNORECASE)
        entry["title"] = left.strip()[:240]
        # Check if right has ", Location"
        if "," in right:
            comp_part, maybe_loc = [p.strip() for p in right.rsplit(",", 1)]
            if len(maybe_loc.split()) <= 3 and not _COMPANY_HINT_RE.search(maybe_loc):
                entry["company"] = comp_part[:240]
                entry["location"] = maybe_loc[:240]
                return entry
        entry["company"] = right.strip()[:240]
        return entry

    # Extract inline trailing ", City" inside header line when location not yet found
    loc, rem = _extract_location_from_segments(segments)

    if len(rem) >= 2:
        first, second = rem[0], rem[1]
        # Swap if company clearly came first on line 1 (e.g. "PT Awan Biru" / "Backend Engineer")
        if _COMPANY_HINT_RE.search(first) and not _COMPANY_HINT_RE.search(second):
            entry["company"] = first[:240]
            entry["title"] = second[:240]
        else:
            entry["title"] = first[:240]
            entry["company"] = second[:240]
        if len(rem) >= 3 and not loc:
            loc = rem[2]
    elif len(rem) == 1:
        single = rem[0]
        if "," in single:
            p1, p2 = [p.strip() for p in single.split(",", 1)]
            if _COMPANY_HINT_RE.search(p2):
                entry["title"] = p1[:240]
                entry["company"] = p2[:240]
            elif _COMPANY_HINT_RE.search(p1):
                entry["company"] = p1[:240]
                entry["title"] = p2[:240]
            else:
                entry["title"] = single[:240]
        else:
            entry["title"] = single[:240]

    if loc:
        entry["location"] = loc[:240]
    return entry


def _parse_experience_section(lines: list[str]) -> list[dict[str, Any]]:
    cleaned = [line.strip() for line in lines if line.strip() and not _PROTECTED_LINE_RE.match(line)]
    if not cleaned:
        return []

    date_indices = [
        idx
        for idx, line in enumerate(cleaned)
        if not _BULLET_PREFIX_RE.match(line) and DATE_RANGE_RE.search(line)
    ]

    if not date_indices:
        # Clear section without date anchors: capture as one clean entry without inventing dates.
        bullets: list[str] = []
        headers: list[str] = []
        for line in cleaned:
            if _BULLET_PREFIX_RE.match(line):
                bullets.append(_BULLET_PREFIX_RE.sub("", line).strip())
            elif not bullets and len(headers) < 2 and len(line) <= 100:
                headers.append(line)
            else:
                bullets.append(line)
        entry = _parse_experience_header(headers, period="")
        if bullets:
            entry["bullets"] = bullets[:10]
        return [entry] if entry else []

    blocks: list[tuple[list[str], str, list[str]]] = []
    # Determine start index (header start) for each date anchor.
    starts: list[int] = []
    for d_idx in date_indices:
        prev_bound = date_indices[len(starts) - 1] + 1 if starts else 0
        h_start = d_idx
        # Look back up to 2 short non-bullet header lines not containing sentence end or already belonging to bullets
        back = d_idx - 1
        while back >= prev_bound and (d_idx - back) <= 2:
            cand = cleaned[back]
            if _BULLET_PREFIX_RE.match(cand) or len(cand) > 95 or cand.endswith("."):
                break
            h_start = back
            back -= 1
        starts.append(h_start)

    for b_idx, d_idx in enumerate(date_indices):
        h_start = starts[b_idx]
        next_start = starts[b_idx + 1] if (b_idx + 1) < len(starts) else len(cleaned)
        header_lines = cleaned[h_start : d_idx + 1]
        m = DATE_RANGE_RE.search(cleaned[d_idx])
        period = m.group(1).strip() if m else ""

        # Handle inline "- Bullet description" appended right after "(2022 - Present, Bandung) - Built..."
        body_bullets: list[str] = []
        inline_bullet = re.search(r"\)\s*[-–—]\s+(.+)$", cleaned[d_idx])
        if inline_bullet:
            body_bullets.append(inline_bullet.group(1).strip())
            # Strip trailing inline bullet from header copy so it stays clean
            header_lines[-1] = cleaned[d_idx][: inline_bullet.start() + 1]

        for line in cleaned[d_idx + 1 : next_start]:
            if _BULLET_PREFIX_RE.match(line):
                txt = _BULLET_PREFIX_RE.sub("", line).strip()
            else:
                txt = line
            if txt:
                body_bullets.append(txt[:300])

        blocks.append((header_lines, period, body_bullets[:10]))

    entries: list[dict[str, Any]] = []
    for header_lines, period, bullets in blocks[:20]:
        entry = _parse_experience_header(header_lines, period=period)
        if bullets:
            entry["bullets"] = bullets
        if entry:
            entries.append(entry)
    return entries


def _split_edu_record(raw: str) -> dict[str, str]:
    text = _BULLET_PREFIX_RE.sub("", raw).strip()
    if not text or _PROTECTED_LINE_RE.match(text):
        return {}

    period = ""
    m = DATE_RANGE_RE.search(text)
    if m:
        period = m.group(1).strip()
        text = (text[: m.start()] + " " + text[m.end() :]).strip()
    else:
        ym = SINGLE_YEAR_OR_MONTH_RE.search(text)
        if ym:
            period = ym.group(1).strip()
            text = (text[: ym.start()] + " " + text[ym.end() :]).strip()

    text = re.sub(r"\(\s*\)|\[\s*\]", "", text).strip(" ,;|-–—")

    # Extract explicit topics/IPK fragment if labeled
    topics = ""
    parts = [p.strip() for p in re.split(r"\s*\|\s*|\s+[–—]\s+|;\s*", text) if p.strip()]
    kept_parts: list[str] = []
    for part in parts:
        tm = _TOPICS_LABEL_RE.match(part)
        if tm:
            topics = tm.group(1).strip()
        else:
            kept_parts.append(part)

    # Further split comma-separated degree & institution if still one chunk
    if len(kept_parts) == 1 and "," in kept_parts[0]:
        sub = [p.strip() for p in kept_parts[0].split(",") if p.strip()]
        # Merge sub-parts if splitting mid-degree unless one side clearly has institution marker
        if len(sub) >= 2 and any(_INSTITUTION_HINT_RE.search(s) for s in sub):
            kept_parts = sub

    degree = ""
    institution = ""
    extra: list[str] = []
    for part in kept_parts:
        if not institution and _INSTITUTION_HINT_RE.search(part):
            institution = part
        elif not degree and _DEGREE_HINT_RE.search(part):
            degree = part
        else:
            extra.append(part)

    for rem in extra:
        if not degree:
            degree = rem
        elif not institution:
            institution = rem
        elif not topics:
            topics = rem

    entry: dict[str, str] = {}
    if degree:
        entry["degree"] = degree[:240]
    if period:
        entry["period"] = period[:240]
    if institution:
        entry["institution"] = institution[:240]
    if topics:
        entry["topics"] = topics[:240]
    return entry


def _parse_education_section(lines: list[str]) -> list[dict[str, str]]:
    cleaned = [line.strip() for line in lines if line.strip() and not _PROTECTED_LINE_RE.match(line)]
    if not cleaned:
        return []

    # Merge two-line entries when one line has institution/degree only and next line has period/topics
    merged_records: list[str] = []
    for line in cleaned:
        has_anchor = bool(
            DATE_RANGE_RE.search(line)
            or SINGLE_YEAR_OR_MONTH_RE.search(line)
            or _INSTITUTION_HINT_RE.search(line)
            or _DEGREE_HINT_RE.search(line)
        )
        tm = _TOPICS_LABEL_RE.match(_BULLET_PREFIX_RE.sub("", line).strip())
        if merged_records and (tm or (_BULLET_PREFIX_RE.match(line) and not has_anchor)):
            merged_records[-1] = f"{merged_records[-1]} | {_BULLET_PREFIX_RE.sub('', line).strip()}"
        elif merged_records and not has_anchor and not (DATE_RANGE_RE.search(merged_records[-1]) or SINGLE_YEAR_OR_MONTH_RE.search(merged_records[-1])):
            merged_records[-1] = f"{merged_records[-1]} | {line}"
        else:
            merged_records.append(line)

    entries: list[dict[str, str]] = []
    for rec in merged_records[:20]:
        entry = _split_edu_record(rec)
        if entry:
            entries.append(entry)
    return entries


def _parse_skills_section(lines: list[str]) -> list[str]:
    skills: list[str] = []
    seen: set[str] = set()
    for line in lines:
        if _PROTECTED_LINE_RE.match(line):
            continue
        txt = _BULLET_PREFIX_RE.sub("", line).strip()
        if not txt:
            continue
        cat_match = _SKILL_CATEGORY_RE.match(txt)
        if cat_match:
            txt = cat_match.group(1).strip()
        for token in re.split(r"[,;|•·]+", txt):
            cleaned = " ".join(token.strip(" -–—").split())
            if not cleaned or len(cleaned) > 60 or len(cleaned.split()) > 6:
                continue
            key = cleaned.casefold()
            if key not in seen:
                seen.add(key)
                skills.append(cleaned[:100])
                if len(skills) >= 60:
                    return skills
    return skills


def _parse_languages_section(lines: list[str]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for raw_line in lines:
        if _PROTECTED_LINE_RE.match(raw_line):
            continue
        line = _BULLET_PREFIX_RE.sub("", raw_line).strip()
        if not line:
            continue
        # Split comma/semicolon-delimited items unless it is inside parentheses
        items = re.split(r"\s*[,;|]\s*(?![^()]*\))", line)
        for item in items:
            item = item.strip()
            if not item or len(item) > 100:
                continue
            lang = ""
            level = ""
            if ":" in item:
                lang, level = [p.strip() for p in item.split(":", 1)]
            elif re.match(r"^(.+?)\s*\(([^()]{2,40})\)\s*$", item):
                pm = re.match(r"^(.+?)\s*\(([^()]{2,40})\)\s*$", item)
                assert pm is not None
                lang, level = pm.group(1).strip(), pm.group(2).strip()
            elif re.search(r"\s+[-–—]\s+", item):
                lang, level = [p.strip() for p in re.split(r"\s+[-–—]\s+", item, maxsplit=1)]
            else:
                if len(item.split()) <= 3:
                    lang = item
            if lang and lang.casefold() not in seen:
                seen.add(lang.casefold())
                out.append(
                    {
                        "language": lang[:80],
                        "level": level[:80] if level else "",
                    }
                )
                if len(out) >= 20:
                    return out
    return out


def parse_cv_text(text: str) -> dict[str, Any]:
    """Deterministically parse plain CV text into a candidate profile dictionary."""
    normalized_text = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    raw_lines = [line.rstrip() for line in normalized_text.splitlines()]

    # Partition lines into header block + named sections
    header_lines: list[str] = []
    sections: dict[str, list[str]] = {
        "summary": [],
        "experience": [],
        "education": [],
        "skills": [],
        "languages": [],
        "projects": [],
        "certifications": [],
        "ignored": [],
    }
    current_section: str | None = None
    for raw_line in raw_lines:
        stripped = raw_line.strip()
        if not stripped:
            continue
        sec, inline = _detect_section_line(stripped)
        if sec is not None:
            current_section = sec
            if inline:
                sections[sec].append(inline)
            continue
        if current_section is None:
            header_lines.append(stripped)
        else:
            sections[current_section].append(stripped)

    all_non_empty = [line.strip() for line in raw_lines if line.strip()]
    email = _extract_email(normalized_text)
    phone = _extract_phone(header_lines + all_non_empty)
    github_url, extra_urls = _extract_urls(normalized_text)
    location = _extract_location(header_lines, all_non_empty)
    name = _extract_name(header_lines)

    summary_lines = [
        l for l in sections["summary"] if not _PROTECTED_LINE_RE.match(l)
    ]
    summary = " ".join(summary_lines).strip()[:1500]
    skills = _parse_skills_section(sections["skills"])
    languages = _parse_languages_section(sections["languages"])
    experience = _parse_experience_section(sections["experience"])
    education = _parse_education_section(sections["education"])

    return {
        "name": name,
        "email": email,
        "phone": phone,
        "location": location,
        "summary": summary,
        "skills": skills,
        "languages": languages,
        "experience": experience,
        "education": education,
        "github_url": github_url,
        "extra_urls": extra_urls,
    }
