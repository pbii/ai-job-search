"""Fase 4.1a: Grounded interview preparation material generator & per-user store."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Callable

from jobsearch import provider as provider_module
from jobsearch import tracker
from jobsearch.errors import JobSearchError

from . import approvals, billing, interview_practice, saas_db

OPEN_APPROVAL_STATUSES = frozenset({"approved", "applied", "interview", "offer", "hired"})
MISSING_COMPANY_INFO = "info tidak tersedia di lowongan"

_INVISIBLE_RE = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f"
    r"\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\U000e0000-\U000e007f]"
)
_HIDDEN_HTML_RE = re.compile(
    r"(?is)<(?:script|style|template)[^>]*>.*?</(?:script|style|template)>"
    r'|<[^>]+(?:\bhidden\b|style=["\'][^"\']*display\s*:\s*none[^"\']*["\'])[^>]*>.*?</[^>]+>'
)

# Canonical technical/domain keywords used to extract posting requirements cleanly.
_TECH_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("python", "Python"),
    ("fastapi", "FastAPI"),
    ("django", "Django"),
    ("flask", "Flask"),
    ("typescript", "TypeScript"),
    ("javascript", "JavaScript"),
    ("react", "React"),
    ("next.js", "Next.js"),
    ("node.js", "Node.js"),
    ("golang", "Go"),
    ("go ", "Go"),
    ("rust", "Rust"),
    ("java", "Java"),
    ("spring boot", "Spring Boot"),
    ("postgresql", "PostgreSQL"),
    ("postgres", "PostgreSQL"),
    ("mysql", "MySQL"),
    ("redis", "Redis"),
    ("mongodb", "MongoDB"),
    ("sql", "SQL"),
    ("docker", "Docker"),
    ("kubernetes", "Kubernetes"),
    ("k8s", "Kubernetes"),
    ("aws", "AWS"),
    ("gcp", "GCP"),
    ("azure", "Azure"),
    ("terraform", "Terraform"),
    ("graphql", "GraphQL"),
    ("grpc", "gRPC"),
    ("rest", "REST API"),
    ("microservices", "Microservices"),
    ("ci/cd", "CI/CD"),
    ("pytest", "Testing / Pytest"),
    ("kafka", "Kafka"),
    ("rabbitmq", "RabbitMQ"),
    ("llm", "LLM / AI Integration"),
    ("machine learning", "Machine Learning"),
    ("pytorch", "PyTorch"),
    ("system design", "System Design"),
    ("observability", "Observability"),
)

_COMPETENCY_SPECS: tuple[dict[str, Any], ...] = (
    {
        "id": "technical_delivery",
        "label": "Pengiriman Sistem & Arsitektur Teknis",
        "keywords": ("build", "built", "develop", "api", "backend", "frontend", "system", "service", "architecture", "pipeline", "feature", "bangun", "mengembangkan", "layanan", "sistem"),
        "use_for": ["Technical deep-dive", "System delivery & engineering judgment"],
        "behavioral_q": "Ceritakan proyek teknis paling menantang yang Anda bangun dan keputusan arsitektur yang Anda ambil.",
        "behavioral_reason": "Menilai kedalaman teknis dan kepemilikan atas sistem yang dibangun.",
    },
    {
        "id": "debugging_reliability",
        "label": "Debugging, Kualitas & Reliabilitas",
        "keywords": ("debug", "fix", "bug", "incident", "latency", "performance", "optimi", "test", "reliability", "uptime", "error", "perbaikan", "kinerja", "reliabilitas", "uji"),
        "use_for": ["Debugging / incident response", "Quality & performance optimization"],
        "behavioral_q": "Ceritakan saat Anda harus melacak bug atau bottleneck produksi yang sulit. Bagaimana pendekatan Anda?",
        "behavioral_reason": "Menguji cara Anda menganalisis akar masalah dan menjaga stabilitas produksi.",
    },
    {
        "id": "collaboration_communication",
        "label": "Kolaborasi Lintas Tim & Komunikasi Remote",
        "keywords": ("team", "collaborat", "cross", "stakeholder", "mentor", "review", "async", "remote", "product", "client", "tim", "kolaborasi", "komunikasi", "lintas"),
        "use_for": ["Cross-team collaboration", "Remote communication & alignment"],
        "behavioral_q": "Bagaimana Anda menyelaraskan keputusan teknis dengan anggota tim atau stakeholder non-teknis?",
        "behavioral_reason": "Kerja remote membutuhkan komunikasi asinkron yang jelas dan kolaborasi lintas fungsi.",
    },
    {
        "id": "ownership_constraints",
        "label": "Ownership & Eksekusi di Tengah Keterbatasan",
        "keywords": ("deadline", "owner", "migrat", "scale", "refactor", "deliver", "release", "automat", "otomatis", "migrasi", "skala", "tanggung jawab"),
        "use_for": ["Ownership & prioritization", "Delivering under constraints"],
        "behavioral_q": "Ceritakan situasi ketika Anda harus menyelesaikan target penting dengan ruang lingkup atau waktu yang ketat.",
        "behavioral_reason": "Mengukur prioritas, eksekusi mandiri, dan trade-off yang realistis.",
    },
    {
        "id": "leadership_mentoring",
        "label": "Kepemimpinan Teknis & Mentoring",
        "keywords": ("lead", "led", "mentor", "manage", "managed", "coach", "hiring", "tech lead", "memimpin", "bimbing", "manajemen tim"),
        "use_for": ["Technical leadership", "Mentoring & team growth"],
        "behavioral_q": "Ceritakan pengalaman Anda membimbing rekan tim atau memimpin inisiatif teknis lintas tim.",
        "behavioral_reason": "Mengukur kesiapan kepemimpinan jika peran menuntut pengaruh di luar kontribusi individual.",
    },
)


def strip_untrusted_text(raw: Any, *, max_chars: int = 20_000) -> str:
    text = str(raw or "")
    text = _HIDDEN_HTML_RE.sub(" ", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = _INVISIBLE_RE.sub("", text)
    lines = [" ".join(line.split()) for line in text.splitlines()]
    cleaned = "\n".join(line for line in lines if line)
    return cleaned[:max_chars]


def slug_part(value: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "_", str(value or "").strip().casefold()).strip("_")
    return cleaned or "item"


def make_prep_key(company: str, role: str) -> str:
    return f"{slug_part(company)}_{slug_part(role)}"[:120]


def _archive_dir(tenant_root: Path, company: str, role: str) -> Path:
    return Path(tenant_root) / "documents" / "applications" / make_prep_key(company, role)


def _normalize_profile_dict(profile: dict[str, Any]) -> dict[str, Any]:
    skills_raw = profile.get("skills") or []
    if isinstance(skills_raw, str):
        skills = [s.strip() for s in re.split(r"[,;\n]+", skills_raw) if s.strip()]
    elif isinstance(skills_raw, list):
        skills = [str(s).strip() for s in skills_raw if str(s).strip()]
    else:
        skills = []

    exp_raw = profile.get("experience") or []
    experiences: list[dict[str, Any]] = []
    if isinstance(exp_raw, str):
        for line in [ln.strip() for ln in exp_raw.splitlines() if ln.strip()]:
            experiences.append(
                {
                    "company": "",
                    "role": "",
                    "period": "",
                    "highlights": [line],
                    "text": line,
                }
            )
    elif isinstance(exp_raw, list):
        for item in exp_raw:
            if isinstance(item, dict):
                company = str(item.get("company") or item.get("organization") or "").strip()
                role = str(item.get("role") or item.get("title") or "").strip()
                period = str(item.get("period") or item.get("dates") or "").strip()
                raw_hl = item.get("highlights") or item.get("bullets") or item.get("achievements") or []
                if isinstance(raw_hl, str):
                    highlights = [h.strip() for h in raw_hl.splitlines() if h.strip()]
                elif isinstance(raw_hl, list):
                    highlights = [str(h).strip() for h in raw_hl if str(h).strip()]
                else:
                    highlights = []
                desc = str(item.get("description") or item.get("summary") or "").strip()
                if desc and desc not in highlights:
                    highlights.insert(0, desc)
                raw_skills = item.get("skills") or item.get("tech") or []
                item_skills = (
                    [str(s).strip() for s in raw_skills if str(s).strip()]
                    if isinstance(raw_skills, list)
                    else []
                )
                combined_text = " ".join([company, role, period, *highlights, *item_skills]).strip()
                if combined_text:
                    experiences.append(
                        {
                            "company": company,
                            "role": role,
                            "period": period,
                            "highlights": highlights,
                            "skills": item_skills,
                            "text": combined_text,
                        }
                    )
            elif isinstance(item, str) and item.strip():
                experiences.append(
                    {
                        "company": "",
                        "role": "",
                        "period": "",
                        "highlights": [item.strip()],
                        "skills": [],
                        "text": item.strip(),
                    }
                )

    return {
        "version": int(profile.get("version") or 1),
        "name": str(profile.get("name") or "").strip(),
        "summary": str(profile.get("summary") or "").strip(),
        "location": str(profile.get("location") or "").strip(),
        "skills": skills,
        "experience": experiences,
        "education": profile.get("education") or [],
        "languages": profile.get("languages") or [],
        "constraints": str(profile.get("constraints") or "").strip(),
    }


def load_candidate_profile(
    owner_root: Path, tenant_root: Path, user_id: str
) -> dict[str, Any]:
    """Load candidate profile strictly for *user_id* from saas_db (+ fallback profile md)."""
    raw_prof = (
        saas_db.get_profile(owner_root, user_id)
        if saas_db.get_user(owner_root, user_id) is not None
        else {}
    )
    normalized = _normalize_profile_dict(raw_prof)
    if normalized["experience"] or normalized["skills"] or normalized["summary"]:
        return normalized

    md_path = (
        Path(tenant_root)
        / ".claude"
        / "skills"
        / "job-application-assistant"
        / "01-candidate-profile.md"
    )
    if md_path.is_file():
        text = strip_untrusted_text(md_path.read_text(encoding="utf-8", errors="replace"))
        if text and "CANDIDATE_PROFILE_PLACEHOLDER" not in text:
            normalized["summary"] = text[:1200]
            lines = [
                ln.lstrip("-* ").strip()
                for ln in text.splitlines()
                if ln.strip().startswith(("-", "*")) and len(ln.strip()) > 12
            ]
            if lines:
                normalized["experience"] = [
                    {
                        "company": "",
                        "role": "",
                        "period": "",
                        "highlights": lines[:4],
                        "skills": [],
                        "text": " ".join(lines[:4]),
                    }
                ]
    return normalized


def load_posting_context(
    owner_root: Path,
    tenant_root: Path,
    user_id: str,
    *,
    company: str,
    role: str,
    url: str = "",
    posting_text_override: str = "",
) -> dict[str, Any]:
    """Load sanitized posting text + company cache + prior outcome feedback for this user."""
    text_parts: list[str] = []
    source_notes: list[str] = []

    if posting_text_override.strip():
        text_parts.append(strip_untrusted_text(posting_text_override))
        source_notes.append("input_form")

    arch_dir = _archive_dir(tenant_root, company, role)
    posting_md = arch_dir / "job_posting.md"
    if posting_md.is_file():
        text_parts.append(
            strip_untrusted_text(posting_md.read_text(encoding="utf-8", errors="replace"))
        )
        source_notes.append("archive_job_posting")

    # Check scraped_jobs + raw_postings for this user only
    if saas_db.get_user(owner_root, user_id) is not None:
        for job in saas_db.list_scraped_jobs(owner_root, user_id):
            same_url = url and str(job.get("url") or "").strip().rstrip("/") == url.strip().rstrip("/")
            same_pair = (
                company
                and role
                and str(job.get("company") or "").strip().casefold() == company.strip().casefold()
                and str(job.get("title") or "").strip().casefold() == role.strip().casefold()
            )
            if not (same_url or same_pair):
                continue
            raw_path_rel = str(job.get("raw_capture_path") or "").strip()
            if raw_path_rel:
                raw_path = Path(tenant_root) / raw_path_rel
                if raw_path.is_file():
                    try:
                        raw_doc = json.loads(raw_path.read_text(encoding="utf-8"))
                        raw_body = raw_doc.get("raw_text") or raw_doc.get("raw_html") or ""
                        if raw_body:
                            text_parts.append(strip_untrusted_text(raw_body))
                            source_notes.append("raw_capture")
                    except (OSError, json.JSONDecodeError):
                        pass
            if job.get("notes"):
                text_parts.append(strip_untrusted_text(job["notes"]))
            break

    prior_feedback = ""
    outcome_md = arch_dir / "outcome.md"
    if outcome_md.is_file():
        prior_feedback = strip_untrusted_text(
            outcome_md.read_text(encoding="utf-8", errors="replace"), max_chars=4000
        )

    cache_data: dict[str, Any] = {}
    cache_path = Path(tenant_root) / "company_research" / f"{slug_part(company)}.json"
    if cache_path.is_file():
        try:
            loaded = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cache_data = loaded
        except (OSError, json.JSONDecodeError):
            cache_data = {}

    combined_posting = "\n\n".join(p for p in text_parts if p).strip()
    return {
        "posting_text": combined_posting,
        "source_notes": source_notes,
        "prior_feedback": prior_feedback,
        "company_cache": cache_data,
    }


def compute_context_hash(posting_text: str, profile: dict[str, Any], stage: str) -> str:
    payload = json.dumps(
        {
            "posting_text": posting_text,
            "profile_version": profile.get("version", 1),
            "skills": profile.get("skills", []),
            "experience": profile.get("experience", []),
            "stage": stage,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def list_preparable_applications(
    owner_root: Path, tenant_root: Path, user_id: str
) -> list[dict[str, Any]]:
    """Return user's approved/tracked applications eligible for interview prep."""
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    order: list[tuple[str, str]] = []

    try:
        _, tracker_rows = tracker.load_tracker(Path(tenant_root))
    except JobSearchError:
        tracker_rows = []
    tracker_rows.sort(
        key=lambda row: (str(row.get("date") or ""), str(row.get("company") or "")),
        reverse=True,
    )

    for idx, row in enumerate(tracker_rows):
        company = str(row.get("company") or "").strip()
        role = str(row.get("role") or "").strip()
        if not (company or role):
            continue
        pair = (company.casefold(), role.casefold())
        prep_key = make_prep_key(company, role)
        merged[pair] = {
            "tracker_index": idx,
            "app_id": "",
            "prep_key": prep_key,
            "company": company,
            "role": role,
            "url": str(row.get("source") or "").strip(),
            "status": str(row.get("status") or "applied").strip(),
            "date": str(row.get("date") or "").strip(),
            "cv_file": str(row.get("cv_file") or "").strip(),
            "cover_letter_file": str(row.get("cover_letter_file") or "").strip(),
        }
        order.append(pair)

    approval_items = approvals.list_applications(
        Path(tenant_root), user_id=user_id, db_root=owner_root
    )
    for app in approval_items:
        status = str(app.get("status") or "").strip().lower()
        if status not in OPEN_APPROVAL_STATUSES:
            continue
        company = str(app.get("company") or "").strip()
        role = str(app.get("role") or "").strip()
        if not (company or role):
            continue
        pair = (company.casefold(), role.casefold())
        if pair in merged:
            if not merged[pair].get("app_id"):
                merged[pair]["app_id"] = str(app.get("id") or "")
            if not merged[pair].get("url"):
                merged[pair]["url"] = str(app.get("url") or "").strip()
            continue
        merged[pair] = {
            "tracker_index": None,
            "app_id": str(app.get("id") or ""),
            "prep_key": make_prep_key(company, role),
            "company": company,
            "role": role,
            "url": str(app.get("url") or "").strip(),
            "status": status,
            "date": str(app.get("updated_at") or app.get("created_at") or "")[:10],
            "cv_file": str(app.get("cv_file") or "").strip(),
            "cover_letter_file": str(app.get("cover_letter_file") or "").strip(),
        }
        order.append(pair)

    saved_map = (
        {
            item["prep_key"]: item
            for item in saas_db.list_interview_preps(owner_root, user_id)
        }
        if saas_db.get_user(owner_root, user_id) is not None
        else {}
    )
    results: list[dict[str, Any]] = []
    for pair in order:
        entry = merged[pair]
        saved = saved_map.get(entry["prep_key"])
        entry["has_prep"] = saved is not None
        entry["prep_updated_at"] = saved["updated_at"] if saved else None
        results.append(entry)
    return results


def _extract_posting_skills(posting_text: str, role: str) -> list[str]:
    corpus = f"{role}\n{posting_text}".lower()
    found: list[str] = []
    for needle, label in _TECH_KEYWORDS:
        pattern = rf"(?<![a-z0-9]){re.escape(needle.strip())}(?![a-z0-9])"
        if re.search(pattern, corpus):
            if label not in found:
                found.append(label)
    return found


def _profile_has_skill(profile: dict[str, Any], skill_label: str) -> bool:
    needle = skill_label.casefold()
    base_tokens = [tok for tok in re.split(r"[\s/]+", needle) if len(tok) >= 2]
    haystack_parts = [
        *[s.casefold() for s in profile.get("skills", [])],
        str(profile.get("summary") or "").casefold(),
        *[str(e.get("text") or "").casefold() for e in profile.get("experience", [])],
    ]
    haystack = " ".join(haystack_parts)
    if needle in haystack:
        return True
    return any(
        re.search(rf"(?<![a-z0-9]){re.escape(tok)}(?![a-z0-9])", haystack)
        for tok in base_tokens
        if tok not in {"api", "system", "design", "testing"}
    )


def _match_experience_for_keywords(
    experiences: list[dict[str, Any]], keywords: tuple[str, ...]
) -> dict[str, Any] | None:
    best_exp: dict[str, Any] | None = None
    best_score = 0
    for exp in experiences:
        blob = str(exp.get("text") or "").casefold()
        score = sum(1 for kw in keywords if kw in blob)
        if score > best_score:
            best_score = score
            best_exp = exp
    return best_exp if best_score > 0 else None


def _build_star_stories(
    *,
    profile: dict[str, Any],
    posting_skills: list[str],
    role: str,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Build 4-6 STAR stories strictly from real profile facts; mark missing competencies as gaps."""
    experiences = list(profile.get("experience") or [])
    candidate_skills = list(profile.get("skills") or [])
    missing_skills = [sk for sk in posting_skills if not _profile_has_skill(profile, sk)]

    stories: list[dict[str, Any]] = []
    gap_competencies: list[str] = []

    def _adjacent_hint() -> str:
        if candidate_skills:
            return ", ".join(candidate_skills[:3])
        if experiences:
            return experiences[0].get("role") or experiences[0].get("company") or "pengalaman yang ada"
        return "pengalaman dasar Anda saat ini"

    for spec in _COMPETENCY_SPECS:
        matched_exp = _match_experience_for_keywords(experiences, spec["keywords"])
        if matched_exp is not None:
            comp_name = matched_exp.get("company") or "Pengalaman Kerja"
            role_name = matched_exp.get("role") or (role or "Kandidat")
            period = matched_exp.get("period") or "periode tercatat di profil"
            highlights = list(matched_exp.get("highlights") or [])
            exp_skills = list(matched_exp.get("skills") or [])
            used_tools = ", ".join(exp_skills or candidate_skills[:4]) or "tools yang tercatat di profil"

            situation = (
                f"Saat bekerja sebagai {role_name} di {comp_name} ({period}), "
                f"konteks pekerjaan meliputi: {highlights[0] if highlights else matched_exp['text']}."
            )
            task = (
                f"Bertanggung jawab langsung pada bagian {spec['label'].lower()} "
                f"sebagai {role_name} sesuai cakupan di profil."
            )
            action = (
                f"Langkah yang dilakukan berdasarkan catatan profil: "
                f"{'; '.join(highlights[:2]) if highlights else matched_exp['text']} "
                f"(menggunakan {used_tools})."
            )
            result = (
                f"Hasil yang tercatat di profil: {highlights[-1] if highlights else matched_exp['text']}. "
                "(Pertahankan durasi 1–2 menit; hanya sebutkan angka tambahan bila memang Anda miliki.)"
            )
            lesson = (
                "Pelajaran / yang akan dilakukan berbeda: dokumentasikan keputusan teknis dan "
                "validasi dampaknya sejak awal bersama tim."
            )
            stories.append(
                {
                    "number": len(stories) + 1,
                    "competency": spec["label"],
                    "title": f"{comp_name} — {role_name} ({spec['label']})",
                    "is_gap": False,
                    "status": "siap",
                    "situation": situation,
                    "task": task,
                    "action": action,
                    "result": result,
                    "lesson": lesson,
                    "use_for": list(spec["use_for"]),
                    "source_fact": f"Profil: {comp_name} ({role_name})",
                }
            )
        else:
            gap_competencies.append(spec["label"])
            stories.append(
                {
                    "number": len(stories) + 1,
                    "competency": spec["label"],
                    "title": f"Celah Kompetensi: {spec['label']}",
                    "is_gap": True,
                    "status": "celah",
                    "situation": (
                        f"BELUM ADA DI PROFIL — belum ditemukan pengalaman atau proyek untuk kompetensi '{spec['label']}'."
                    ),
                    "task": (
                        "Jangan mengarang proyek, metrik, atau pencapaian baru. "
                        "Gunakan format jawaban jujur bila topik ini muncul."
                    ),
                    "action": (
                        f"Akui keterbatasan pengalaman secara lugas, lalu hubungkan ke pengalaman nyata "
                        f"terdekat Anda ({_adjacent_hint()}) dan jelaskan rencana belajar yang konkret."
                    ),
                    "result": "Ditandai sebagai celah kompetensi agar persiapan tetap 100% jujur dan konsisten dengan CV.",
                    "lesson": "Siapkan contoh langkah belajar nyata bila kompetensi ini menjadi prioritas tim.",
                    "use_for": [f"Pertanyaan tentang {spec['label']}", "Gap / learning agility"],
                    "source_fact": "Tidak ada di profil (ditandai celah)",
                }
            )

    # Ensure 4–6 STAR entries; add one slot for primary missing posting skill when present and < 6 stories
    if len(stories) < 6 and missing_skills:
        gap_skill = missing_skills[0]
        gap_competencies.append(gap_skill)
        stories.append(
            {
                "number": len(stories) + 1,
                "competency": gap_skill,
                "title": f"Celah Skill Lowongan: {gap_skill}",
                "is_gap": True,
                "status": "celah",
                "situation": (
                    f"Lowongan menyebut '{gap_skill}', namun skill/pengalaman ini belum tercatat di profil kandidat."
                ),
                "task": "Siapkan bridge answer yang jujur sesuai aturan skill 07 ('You don't have [skill]').",
                "action": (
                    f"Akui bahwa Anda belum memakai {gap_skill} di produksi, kaitkan dengan "
                    f"pengalaman terdekat ({_adjacent_hint()}), dan sebutkan langkah belajar yang sudah/akan dilakukan."
                ),
                "result": "Menjaga kejujuran penuh tanpa mengarang pengalaman pada wawancara.",
                "lesson": "Tunjukkan kesiapan ramp-up cepat dan dasar konsep yang sudah dikuasai.",
                "use_for": [f"You don't have {gap_skill}", "Gap teknis dari deskripsi lowongan"],
                "source_fact": "Skill lowongan belum ada di profil (celah)",
            }
        )

    return stories[:6], gap_competencies


def _extract_company_research(
    *,
    company: str,
    posting_text: str,
    company_cache: dict[str, Any],
) -> dict[str, Any]:
    """Summarize company facts strictly from posting_text / cache; never fabricate."""
    sentences = [
        s.strip()
        for s in re.split(r"(?<=[.!?])\s+|\n+", posting_text or "")
        if len(s.strip()) >= 15
    ]

    def _pick(patterns: tuple[str, ...]) -> str:
        hits = [
            s
            for s in sentences
            if any(re.search(pat, s, re.IGNORECASE) for pat in patterns)
        ]
        if hits:
            return " ".join(hits[:2])[:450]
        return ""

    projects = _pick(
        (
            r"\b(?:building|builds|develops|operates)\s+(?:a|an|the|our)\b",
            r"\b(?:our|company|flagship)\s+(?:product|platform|project|app)\b",
            r"\b(?:produk|proyek|platform)\s+(?:kami|utama)\b",
        )
    )
    values = _pick(
        (
            r"\b(?:our|core|company|engineering)\s+(?:values|culture|mission|principles)\b",
            r"\bremote-first\b",
            r"\b(?:nilai|budaya|misi)\s+(?:kami|perusahaan|kerja)\b",
        )
    )
    market = _pick(
        (
            r"\b(?:market\s+position|serving\s+\d+|our\s+customers|across\s+southeast\s+asia)\b",
            r"\b(?:industry|sector|pasar|pelanggan\s+kami)\b",
        )
    )
    team = _pick(
        (
            r"\b(?:team\s+of\s+\d+|distributed\s+(?:engineering\s+)?team|product\s+squads|report(?:s|ing)?\s+to)\b",
            r"\b(?:struktur\s+tim|tim\s+(?:engineering|kami)\s+terdiri)\b",
        )
    )

    if not projects and isinstance(company_cache.get("projects"), str) and company_cache["projects"].strip():
        projects = strip_untrusted_text(company_cache["projects"], max_chars=400)
    if not values and isinstance(company_cache.get("values"), str) and company_cache["values"].strip():
        values = strip_untrusted_text(company_cache["values"], max_chars=400)
    if not market and isinstance(company_cache.get("market_position"), str) and company_cache["market_position"].strip():
        market = strip_untrusted_text(company_cache["market_position"], max_chars=400)
    if not team and isinstance(company_cache.get("team_structure"), str) and company_cache["team_structure"].strip():
        team = strip_untrusted_text(company_cache["team_structure"], max_chars=400)

    has_any = any([projects, values, market, team])
    summary = (
        f"Ringkasan {company or 'perusahaan'} berdasarkan informasi yang tertulis di deskripsi lowongan."
        if has_any
        else f"{MISSING_COMPANY_INFO.capitalize()} — deskripsi lowongan tidak memuat detail perusahaan. Cek situs resmi {company or 'perusahaan'} secara langsung sebelum menjawab 'Why this company?'."
    )
    return {
        "company": company or "-",
        "has_info": has_any,
        "summary": summary,
        "projects": projects or MISSING_COMPANY_INFO,
        "values": values or MISSING_COMPANY_INFO,
        "market_position": market or MISSING_COMPANY_INFO,
        "team_structure": team or MISSING_COMPANY_INFO,
    }


def _build_questions(
    *,
    company: str,
    role: str,
    stage: str,
    posting_text: str,
    posting_skills: list[str],
    profile: dict[str, Any],
    star_stories: list[dict[str, Any]],
    company_research: dict[str, Any],
    prior_feedback: str,
) -> dict[str, list[dict[str, Any]]]:
    technical: list[dict[str, Any]] = []
    for skill in posting_skills[:5]:
        has_ev = _profile_has_skill(profile, skill)
        reason = (
            f"Lowongan menyebut '{skill}' dan skill ini tercatat di profil Anda — siap-siap membahas contoh nyata dan trade-off-nya."
            if has_ev
            else f"Lowongan mensyaratkan '{skill}', namun belum terlihat di profil Anda — kemungkinan ditanyakan untuk menguji pemahaman dasar atau rencana belajar."
        )
        technical.append(
            {
                "question": f"Bagaimana pengalaman Anda menerapkan {skill} pada proyek produksi untuk peran {role or 'ini'}?",
                "reason": reason,
                "related_skill": skill,
                "has_evidence": has_ev,
            }
        )

    if not technical:
        for skill in list(profile.get("skills") or [])[:3]:
            technical.append(
                {
                    "question": f"Bagaimana Anda menggunakan {skill} dalam pekerjaan Anda sebelumnya dan masalah apa yang diselesaikan?",
                    "reason": f"Detail deskripsi lowongan terbatas; pertanyaan menggali kecocokan skill '{skill}' dari profil Anda.",
                    "related_skill": skill,
                    "has_evidence": True,
                }
            )
    if not technical:
        technical.append(
            {
                "question": f"Pendekatan teknis apa yang Anda gunakan saat merancang dan menguji fitur utama untuk peran {role or 'ini'}?",
                "reason": "Deskripsi lowongan belum merinci stack spesifik, sehingga pewawancara biasanya menggali fondasi engineering dan testing.",
                "related_skill": role or "Core engineering",
                "has_evidence": bool(profile.get("experience")),
            }
        )

    behavioral: list[dict[str, Any]] = []
    for spec, story in zip(_COMPETENCY_SPECS[:4], star_stories[:4]):
        behavioral.append(
            {
                "question": spec["behavioral_q"],
                "reason": f"{spec['behavioral_reason']} (Tahap: {stage or 'general'}).",
                "competency": spec["label"],
                "star_ref": story["title"],
                "is_gap": bool(story.get("is_gap")),
            }
        )

    if prior_feedback:
        behavioral.insert(
            0,
            {
                "question": "Menindaklanjuti catatan tahap sebelumnya, bagaimana Anda menjelaskan atau membuktikan area yang sempat ditanyakan?",
                "reason": "Diambil dari catatan outcome tahap sebelumnya — hal yang belum tuntas hampir selalu ditanyakan kembali.",
                "competency": "Tindak lanjut feedback tahap sebelumnya",
                "star_ref": star_stories[0]["title"] if star_stories else "-",
                "is_gap": False,
            },
        )

    experiences = list(profile.get("experience") or [])
    prev_company = next(
        (e["company"] for e in experiences if e.get("company")),
        "perusahaan sebelumnya",
    )
    missing_skills = [sk for sk in posting_skills if not _profile_has_skill(profile, sk)]
    missing_skill_label = missing_skills[0] if missing_skills else "pengalaman spesifik tertentu di lowongan"
    adjacent = ", ".join(list(profile.get("skills") or [])[:3]) or "fondasi peran Anda saat ini"

    why_company_guidance = (
        f"Rujuk detail nyata yang ditemukan di lowongan: proyek ({company_research['projects'][:140]}) "
        f"atau nilai/tim ({company_research['values'][:140]}). Hindari jawaban generik."
        if company_research.get("has_info")
        else f"Info perusahaan tidak tersedia di lowongan ({MISSING_COMPANY_INFO}). Cek situs resmi {company or 'perusahaan'} sebelum menjawab agar tidak generik dan tidak mengarang fakta."
    )

    tough = [
        {
            "question": f'"Why did you leave {prev_company}?"',
            "reason": "Pertanyaan klasik untuk memastikan motivasi pindah kerja tetap positif, jujur, dan berorientasi ke depan.",
            "guidance": "Jawab jujur dan fokus ke arah pertumbuhan peran ini; jangan menjelekkan tempat kerja sebelumnya.",
        },
        {
            "question": f'"You don\'t have {missing_skill_label}."',
            "reason": (
                f"Lowongan menyebut '{missing_skill_label}' yang belum tampak di profil Anda."
                if missing_skills
                else "Menguji cara Anda menghadapi gap skill secara jujur tanpa melebih-lebihkan."
            ),
            "guidance": f"Akui celah dengan jujur → hubungkan ke pengalaman terdekat ({adjacent}) → jelaskan langkah belajar Anda.",
        },
        {
            "question": '"Where do you see yourself in 5 years?"',
            "reason": "Menilai keselarasan ambisi karier Anda dengan jalur pertumbuhan di peran ini.",
            "guidance": f"Hubungkan target perkembangan Anda dengan kontribusi jangka panjang di peran {role or 'ini'}.",
        },
        {
            "question": '"What\'s your biggest weakness?"',
            "reason": "Menguji kesadaran diri (self-awareness) dan langkah mitigasi nyata.",
            "guidance": "Pilih kelemahan nyata yang relevan (bukan klise) dan jelaskan kebiasaan/alat yang Anda pakai untuk memitigasinya.",
        },
        {
            "question": '"Why this company specifically?"',
            "reason": "Memastikan Anda memahami konteks perusahaan dan tidak melamar secara acak.",
            "guidance": why_company_guidance,
        },
    ]

    return {
        "technical": technical,
        "behavioral": behavioral,
        "tough": tough,
    }


def _build_questions_to_ask(
    *,
    role: str,
    stage: str,
    posting_text: str,
    posting_skills: list[str],
    company_research: dict[str, Any],
) -> list[dict[str, str]]:
    """Select 4-6 reverse questions from skill 07, omitting points already answered in the posting."""
    low = (posting_text or "").casefold()
    stack_hint = posting_skills[0] if posting_skills else "area utama peran ini"
    candidates = [
        {
            "category": "Tentang Peran",
            "question": "What does success look like in the first 6 months?",
            "skip_if": "first 6 months" in low or "90 days" in low,
        },
        {
            "category": "Tentang Peran",
            "question": "What's the biggest challenge the team is facing right now?",
            "skip_if": False,
        },
        {
            "category": "Tentang Tim",
            "question": "How big is the team, and how do you divide work?",
            "skip_if": company_research.get("team_structure") != MISSING_COMPANY_INFO and "team size" in low,
        },
        {
            "category": "Tentang Tim",
            "question": "What does the development/project lifecycle look like, from idea to production?",
            "skip_if": False,
        },
        {
            "category": "Teknologi & Pertumbuhan",
            "question": f"What's your current tech stack and architecture priorities for {stack_hint}?",
            "skip_if": False,
        },
        {
            "category": "Budaya Kerja",
            "question": "How do you coordinate async communication and onboarding for remote team members?",
            "skip_if": False,
        },
    ]
    selected = [
        {"category": c["category"], "question": c["question"]}
        for c in candidates
        if not c["skip_if"]
    ]
    if stage.lower() == "final":
        selected.append(
            {
                "category": "Budaya Kerja",
                "question": "What do people who thrive here have in common?",
            }
        )
    return selected[:6]


def render_prep_markdown(pack: dict[str, Any]) -> str:
    """Render structured interview prep pack into Markdown matching skill 07."""
    lines: list[str] = [
        f"# Interview Prep — {pack['company']} ({pack['role']})",
        "",
        f"- **Tahap:** {pack.get('stage') or 'general'}",
        f"- **Tanggal:** {pack.get('interview_date') or '-'}",
        f"- **Format:** {pack.get('interview_format') or '-'}",
        f"- **Pewawancara:** {pack.get('interviewers') or '-'}",
        "",
        "## 1. Ringkasan Riset Perusahaan",
    ]
    cr = pack["company_research"]
    lines.extend(
        [
            cr["summary"],
            f"- **Proyek / Produk:** {cr['projects']}",
            f"- **Nilai / Budaya:** {cr['values']}",
            f"- **Posisi Pasar:** {cr['market_position']}",
            f"- **Struktur Tim:** {cr['team_structure']}",
            "",
            "## 2. Pertanyaan yang Mungkin Ditanyakan",
            "### Pertanyaan Teknis",
        ]
    )
    for item in pack["questions"]["technical"]:
        lines.append(f"- **{item['question']}** — _{item['reason']}_")
    lines.extend(["", "### Pertanyaan Behavioral"])
    for item in pack["questions"]["behavioral"]:
        lines.append(f"- **{item['question']}** — _{item['reason']}_ (STAR: {item['star_ref']})")
    lines.extend(["", "### Pertanyaan Sulit (Skill 07)"])
    for item in pack["questions"]["tough"]:
        lines.append(f"- **{item['question']}** — _{item['reason']}_ | Panduan: {item['guidance']}")

    lines.extend(["", "## 3. STAR Stories (1–2 menit, dari pengalaman nyata di profil)"])
    for story in pack["star_stories"]:
        tag = " [CELAH KOMPETENSI]" if story.get("is_gap") else ""
        lines.extend(
            [
                f"### {story['number']}. {story['title']}{tag}",
                f"**S:** {story['situation']}",
                f"**T:** {story['task']}",
                f"**A:** {story['action']}",
                f"**R:** {story['result']}",
                f"**Pelajaran:** {story['lesson']}",
                f"**Use for:** {', '.join(repr(u) for u in story['use_for'])}",
                "",
            ]
        )

    lines.append("## 4. Pertanyaan untuk Ditanyakan ke Interviewer")
    for item in pack["questions_to_ask"]:
        lines.append(f"- **[{item['category']}]** {item['question']}")

    return "\n".join(lines).strip() + "\n"


def _write_prep_markdown_atomic(
    tenant_root: Path, company: str, role: str, stage: str, content: str
) -> str:
    arch_dir = _archive_dir(tenant_root, company, role)
    arch_dir.mkdir(parents=True, exist_ok=True)
    stage_slug = slug_part(stage or "general")
    target = arch_dir / f"interview_prep_{stage_slug}.md"
    fd, tmp_name = tempfile.mkstemp(prefix=".prep_", suffix=".md", dir=str(arch_dir))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        tmp_path.write_text(content, encoding="utf-8")
        os.replace(tmp_path, target)
    finally:
        tmp_path.unlink(missing_ok=True)
    return target.relative_to(Path(tenant_root)).as_posix()


def _build_llm_messages(
    *,
    company: str,
    role: str,
    stage: str,
    posting_text: str,
    posting_skills: list[str],
    profile: dict[str, Any],
    prior_feedback: str,
) -> list[dict[str, str]]:
    system = (
        "Anda menyusun materi persiapan wawancara berdasarkan Skill 07 Interview Prep. "
        "ATURAN KEJUJURAN WAJIB:\n"
        "1) STAR stories HANYA boleh memakai proyek, perusahaan, peran, dan metrik yang benar-benar ada di profil kandidat. "
        "JANGAN mengarang proyek, perusahaan, atau angka metrik.\n"
        "2) Jika profil kandidat tidak memiliki pengalaman untuk suatu kompetensi atau skill, tandai is_gap=true (celah), jangan diisi karangan.\n"
        "3) Ringkasan riset perusahaan HANYA boleh berasal dari deskripsi lowongan. Jika tidak ada di lowongan, tulis tepat: 'info tidak tersedia di lowongan'.\n"
        "4) Balas HANYA JSON valid dengan struktur: "
        '{"company_research": {"summary": "...", "projects": "...", "values": "...", "market_position": "...", "team_structure": "..."}, '
        '"questions": {"technical": [{"question": "...", "reason": "...", "related_skill": "...", "has_evidence": true}], '
        '"behavioral": [{"question": "...", "reason": "...", "competency": "...", "star_ref": "..."}], '
        '"tough": [{"question": "...", "reason": "...", "guidance": "..."}]}, '
        '"star_stories": [{"competency": "...", "title": "...", "is_gap": false, "situation": "...", "task": "...", "action": "...", "result": "...", "lesson": "...", "use_for": ["..."], "source_fact": "..."}], '
        '"questions_to_ask": [{"category": "...", "question": "..."}]}'
    )
    user = (
        f"Lowongan: {company} — {role} (Tahap: {stage or 'general'})\n"
        f"Skill terdeteksi dari lowongan: {json.dumps(posting_skills, ensure_ascii=False)}\n"
        f"Deskripsi lowongan:\n{posting_text[:5000] or '(kosong)'}\n\n"
        f"Feedback tahap sebelumnya:\n{prior_feedback[:1500] or '(tidak ada)'}\n\n"
        f"Profil kandidat:\n{json.dumps(profile, ensure_ascii=False)[:4000]}"
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def _profile_grounding_tokens(profile: dict[str, Any]) -> tuple[set[str], set[str]]:
    """Return (known_companies_lower, meaningful_experience_tokens_lower) from profile."""
    companies: set[str] = set()
    tokens: set[str] = set()
    for exp in profile.get("experience") or []:
        if not isinstance(exp, dict):
            continue
        comp = str(exp.get("company") or "").strip().casefold()
        if comp:
            companies.add(comp)
            for part in re.findall(r"[a-z0-9]{3,}", comp):
                tokens.add(part)
        for field in (exp.get("role"), exp.get("text")):
            for tok in re.findall(r"[a-z0-9]{4,}", str(field or "").casefold()):
                tokens.add(tok)
    for sk in profile.get("skills") or []:
        for tok in re.findall(r"[a-z0-9]{3,}", str(sk).casefold()):
            tokens.add(tok)
    return companies, tokens


def _star_is_grounded_in_profile(
    story: dict[str, Any],
    *,
    profile: dict[str, Any],
    posting_skills: list[str],
    known_companies: set[str],
    exp_tokens: set[str],
) -> bool:
    """Reject LLM STAR stories that fabricate projects/companies or lack profile competency evidence."""
    experiences = list(profile.get("experience") or [])
    if not experiences:
        return False

    blob = " ".join(
        [
            str(story.get("title") or ""),
            str(story.get("situation") or ""),
            str(story.get("task") or ""),
            str(story.get("action") or ""),
            str(story.get("result") or ""),
            str(story.get("source_fact") or ""),
        ]
    )
    low_blob = blob.casefold()

    # Check if the story claims a company/project prefix (PT/CV/Project/Proyek) not present in profile
    for org_m in re.finditer(r"\b(?:PT|CV|Project|Proyek)\s+[A-Z][A-Za-z0-9]*(?:\s+[A-Z][A-Za-z0-9]*){0,3}", blob):
        phrase = org_m.group(0).strip().casefold()
        if not any(phrase in comp or comp in phrase for comp in known_companies) and not any(
            phrase in str(exp.get("text") or "").casefold() for exp in experiences
        ):
            return False

    # Must overlap with at least one known company or >= 2 meaningful profile experience tokens
    has_company = any(comp in low_blob for comp in known_companies if comp)
    blob_tokens = set(re.findall(r"[a-z0-9]{4,}", low_blob))
    overlap = len(blob_tokens & exp_tokens)
    if not has_company and overlap < 2:
        return False

    # Competency check: if story targets a _COMPETENCY_SPECS competency or posting skill, profile must back it
    comp_label = str(story.get("competency") or story.get("title") or "").casefold()
    for spec in _COMPETENCY_SPECS:
        spec_words = {w for w in re.findall(r"[a-z0-9]{4,}", spec["label"].casefold())}
        if spec_words & set(re.findall(r"[a-z0-9]{4,}", comp_label)):
            if _match_experience_for_keywords(experiences, spec["keywords"]) is None:
                return False

    for pskill in posting_skills:
        if pskill.casefold() in comp_label and not _profile_has_skill(profile, pskill):
            return False

    return True


def _validate_llm_prep(
    raw_llm: dict[str, Any],
    *,
    company: str,
    posting_text: str,
    posting_skills: list[str],
    profile: dict[str, Any],
    base_company_research: dict[str, Any],
    base_star_stories: list[dict[str, Any]],
    base_questions: dict[str, list[dict[str, Any]]],
    base_questions_to_ask: list[dict[str, str]],
) -> tuple[
    dict[str, Any],
    list[dict[str, Any]],
    list[str],
    dict[str, list[dict[str, Any]]],
    list[dict[str, str]],
]:
    """Validate LLM output strictly against profile & posting; replace ungrounded claims."""
    # 1. Company research validation
    raw_cr = raw_llm.get("company_research") if isinstance(raw_llm.get("company_research"), dict) else {}
    posting_tokens = set(re.findall(r"[a-z0-9]{4,}", (posting_text or "").casefold()))
    cr_out = dict(base_company_research)
    for field in ("projects", "values", "market_position", "team_structure"):
        if base_company_research.get(field) == MISSING_COMPANY_INFO:
            # Posting has no evidence for this field -> never allow fabricated LLM text!
            cr_out[field] = MISSING_COMPANY_INFO
            continue
        cand = strip_untrusted_text(raw_cr.get(field) or "", max_chars=450)
        cand_tokens = set(re.findall(r"[a-z0-9]{4,}", cand.casefold()))
        if cand and cand != MISSING_COMPANY_INFO and len(cand_tokens & posting_tokens) >= 2:
            cr_out[field] = cand
        else:
            cr_out[field] = base_company_research[field]

    cr_out["has_info"] = any(
        cr_out[f] != MISSING_COMPANY_INFO
        for f in ("projects", "values", "market_position", "team_structure")
    )
    if cr_out["has_info"] and isinstance(raw_cr.get("summary"), str) and raw_cr["summary"].strip():
        cand_sum = strip_untrusted_text(raw_cr["summary"], max_chars=400)
        cand_sum_tokens = set(re.findall(r"[a-z0-9]{4,}", cand_sum.casefold()))
        if (cand_sum_tokens & posting_tokens) or company.casefold() in cand_sum.casefold():
            cr_out["summary"] = cand_sum
    elif not cr_out["has_info"]:
        cr_out["summary"] = base_company_research["summary"]

    # 2. STAR stories validation
    known_companies, exp_tokens = _profile_grounding_tokens(profile)
    raw_stars = raw_llm.get("star_stories") if isinstance(raw_llm.get("star_stories"), list) else []
    validated_stars: list[dict[str, Any]] = []
    gap_competencies: list[str] = []

    for idx, item in enumerate(raw_stars[:6]):
        if not isinstance(item, dict):
            continue
        comp_name = str(item.get("competency") or item.get("title") or f"Kompetensi {idx + 1}").strip()
        is_gap = bool(item.get("is_gap"))
        if not is_gap and not _star_is_grounded_in_profile(
            item,
            profile=profile,
            posting_skills=posting_skills,
            known_companies=known_companies,
            exp_tokens=exp_tokens,
        ):
            # Fabricated or unsupported STAR -> discard and mark competency as a gap!
            is_gap = True
            gap_competencies.append(comp_name)
            validated_stars.append(
                {
                    "number": len(validated_stars) + 1,
                    "competency": comp_name,
                    "title": f"Celah Kompetensi: {comp_name}",
                    "is_gap": True,
                    "status": "celah",
                    "situation": f"BELUM ADA DI PROFIL — tidak ditemukan pengalaman terverifikasi di profil untuk '{comp_name}'.",
                    "task": "Jangan mengarang proyek, metrik, atau perusahaan. Akui celah ini secara jujur jika ditanyakan.",
                    "action": "Jembatani secara jujur ke pengalaman nyata terdekat di profil dan jelaskan rencana belajar Anda.",
                    "result": "Ditandai sebagai celah kompetensi untuk menjaga kejujuran penuh.",
                    "lesson": "Siapkan contoh langkah belajar nyata bila kompetensi ini dibutuhkan.",
                    "use_for": [f"Pertanyaan tentang {comp_name}", "Gap / learning agility"],
                    "source_fact": "Tidak ada di profil (ditandai celah)",
                }
            )
            continue

        if is_gap:
            gap_competencies.append(comp_name)
        use_for = item.get("use_for") if isinstance(item.get("use_for"), list) else ["Interview pertanyaan perilaku"]
        validated_stars.append(
            {
                "number": len(validated_stars) + 1,
                "competency": comp_name,
                "title": str(item.get("title") or comp_name).strip(),
                "is_gap": is_gap,
                "status": "celah" if is_gap else "siap",
                "situation": strip_untrusted_text(item.get("situation") or "", max_chars=600) or "-",
                "task": strip_untrusted_text(item.get("task") or "", max_chars=400) or "-",
                "action": strip_untrusted_text(item.get("action") or "", max_chars=600) or "-",
                "result": strip_untrusted_text(item.get("result") or "", max_chars=400) or "-",
                "lesson": strip_untrusted_text(item.get("lesson") or "", max_chars=300)
                or "Target durasi 1–2 menit; akhiri dengan pelajaran yang dipetik.",
                "use_for": [str(u).strip() for u in use_for if str(u).strip()] or ["Interview"],
                "source_fact": str(item.get("source_fact") or ("Tidak ada di profil (ditandai celah)" if is_gap else "Profil kandidat")),
            }
        )

    # Ensure every base gap competency from profile check is also respected and length stays 4-6
    for base_story in base_star_stories:
        if len(validated_stars) >= 6:
            break
        base_comp = str(base_story.get("competency") or "")
        already = any(
            base_comp.casefold() in str(v.get("competency") or "").casefold()
            or str(v.get("competency") or "").casefold() in base_comp.casefold()
            for v in validated_stars
        )
        if not already and (len(validated_stars) < 4 or base_story.get("is_gap")):
            copy_story = dict(base_story)
            copy_story["number"] = len(validated_stars) + 1
            validated_stars.append(copy_story)
            if copy_story.get("is_gap") and base_comp not in gap_competencies:
                gap_competencies.append(base_comp)

    if len(validated_stars) < 4:
        validated_stars = list(base_star_stories)
        gap_competencies = [
            str(s.get("competency") or "") for s in validated_stars if s.get("is_gap")
        ]
    else:
        for i, s in enumerate(validated_stars[:6], start=1):
            s["number"] = i
        validated_stars = validated_stars[:6]

    # 3. Questions validation
    raw_q = raw_llm.get("questions") if isinstance(raw_llm.get("questions"), dict) else {}
    tech_out = [
        {
            "question": str(q.get("question") or "").strip(),
            "reason": str(q.get("reason") or "Relevan dengan syarat lowongan.").strip(),
            "related_skill": str(q.get("related_skill") or "").strip(),
            "has_evidence": bool(q.get("has_evidence")),
        }
        for q in (raw_q.get("technical") or [])
        if isinstance(q, dict) and str(q.get("question") or "").strip()
    ] or list(base_questions["technical"])

    behav_out = [
        {
            "question": str(q.get("question") or "").strip(),
            "reason": str(q.get("reason") or "Mengukur kompetensi perilaku peran.").strip(),
            "competency": str(q.get("competency") or "").strip(),
            "star_ref": str(q.get("star_ref") or (validated_stars[0]["title"] if validated_stars else "-")).strip(),
            "is_gap": bool(q.get("is_gap")),
        }
        for q in (raw_q.get("behavioral") or [])
        if isinstance(q, dict) and str(q.get("question") or "").strip()
    ] or list(base_questions["behavioral"])

    tough_raw = [
        {
            "question": str(q.get("question") or "").strip(),
            "reason": str(q.get("reason") or "Pertanyaan sulit umum (Skill 07).").strip(),
            "guidance": str(q.get("guidance") or "").strip(),
        }
        for q in (raw_q.get("tough") or [])
        if isinstance(q, dict) and str(q.get("question") or "").strip()
    ]
    tough_out = tough_raw if len(tough_raw) >= 5 else list(base_questions["tough"])

    questions_out = {
        "technical": tech_out,
        "behavioral": behav_out,
        "tough": tough_out,
    }

    # 4. Questions to ask validation
    raw_ask = raw_llm.get("questions_to_ask") if isinstance(raw_llm.get("questions_to_ask"), list) else []
    ask_out = [
        {
            "category": str(item.get("category") or "Tentang Peran").strip(),
            "question": str(item.get("question") or "").strip(),
        }
        for item in raw_ask
        if isinstance(item, dict) and str(item.get("question") or "").strip()
    ]
    if len(ask_out) < 3:
        ask_out = list(base_questions_to_ask)

    return cr_out, validated_stars, gap_competencies, questions_out, ask_out[:6]


def generate_interview_prep(
    owner_root: Path,
    tenant_root: Path,
    user_id: str,
    *,
    company: str,
    role: str,
    app_id: str = "",
    url: str = "",
    stage: str = "general",
    interview_date: str = "",
    interview_format: str = "",
    interviewers: str = "",
    posting_text_override: str = "",
    config_path: str | Path | None = None,
    provider: Any | None = None,
    generator_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Generate and persist grounded Fase 4.1a interview prep per job & per user."""
    if not str(company or "").strip() or not str(role or "").strip():
        raise ValueError("Perusahaan dan posisi wajib diisi untuk menyiapkan materi interview.")

    profile = load_candidate_profile(owner_root, tenant_root, user_id)
    ctx = load_posting_context(
        owner_root,
        tenant_root,
        user_id,
        company=company,
        role=role,
        url=url,
        posting_text_override=posting_text_override,
    )
    posting_text = ctx["posting_text"]
    posting_skills = _extract_posting_skills(posting_text, role)

    base_company_research = _extract_company_research(
        company=company,
        posting_text=posting_text,
        company_cache=ctx["company_cache"],
    )
    base_star_stories, base_gap_competencies = _build_star_stories(
        profile=profile, posting_skills=posting_skills, role=role
    )
    base_questions = _build_questions(
        company=company,
        role=role,
        stage=stage,
        posting_text=posting_text,
        posting_skills=posting_skills,
        profile=profile,
        star_stories=base_star_stories,
        company_research=base_company_research,
        prior_feedback=ctx["prior_feedback"],
    )
    base_questions_to_ask = _build_questions_to_ask(
        role=role,
        stage=stage,
        posting_text=posting_text,
        posting_skills=posting_skills,
        company_research=base_company_research,
    )

    generation_source = "deterministic_offline"
    est_tokens = 0
    company_research = base_company_research
    star_stories = base_star_stories
    gap_competencies = base_gap_competencies
    questions = base_questions
    questions_to_ask = base_questions_to_ask

    if generator_fn is not None:
        generation_source = "custom_generator"
        custom = generator_fn(
            {
                "company": company,
                "role": role,
                "stage": stage,
                "posting_text": posting_text,
                "profile": profile,
                "posting_skills": posting_skills,
            }
        )
        company_research = custom.get("company_research") or base_company_research
        star_stories = custom.get("star_stories") or base_star_stories
        gap_competencies = [
            s.get("competency", "") for s in star_stories if s.get("is_gap")
        ]
        questions = custom.get("questions") or base_questions
        questions_to_ask = custom.get("questions_to_ask") or base_questions_to_ask
    else:
        cfg = interview_practice._load_llm_config(config_path, owner_root, user_id)
        active_provider = provider
        if active_provider is None and cfg.api_key():
            active_provider = provider_module.OpenAICompatibleProvider(cfg)

        if active_provider is not None:
            billing.enforce_llm_quota(owner_root, user_id)
            messages = _build_llm_messages(
                company=company,
                role=role,
                stage=stage,
                posting_text=posting_text,
                posting_skills=posting_skills,
                profile=profile,
                prior_feedback=ctx["prior_feedback"],
            )
            try:
                assistant_msg = active_provider.chat(messages)
                content = str((assistant_msg or {}).get("content") or "").strip()
                if content.startswith("```"):
                    content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.S).strip()
                parsed = json.loads(content)
                if isinstance(parsed, dict):
                    (
                        company_research,
                        star_stories,
                        gap_competencies,
                        questions,
                        questions_to_ask,
                    ) = _validate_llm_prep(
                        parsed,
                        company=company,
                        posting_text=posting_text,
                        posting_skills=posting_skills,
                        profile=profile,
                        base_company_research=base_company_research,
                        base_star_stories=base_star_stories,
                        base_questions=base_questions,
                        base_questions_to_ask=base_questions_to_ask,
                    )
                    generation_source = "llm"
                    est_tokens = max(
                        1,
                        (sum(len(m["content"]) for m in messages) + len(content)) // 4,
                    )
                else:
                    generation_source = "deterministic_fallback"
            except (JobSearchError, json.JSONDecodeError, TypeError, ValueError):
                generation_source = "deterministic_fallback"

    prep_key = make_prep_key(company, role)
    posting_hash = compute_context_hash(posting_text, profile, stage or "general")
    pack: dict[str, Any] = {
        "prep_key": prep_key,
        "app_id": app_id,
        "company": company.strip(),
        "role": role.strip(),
        "url": url.strip(),
        "stage": (stage or "general").strip() or "general",
        "interview_date": interview_date.strip(),
        "interview_format": interview_format.strip(),
        "interviewers": interviewers.strip(),
        "generation_source": generation_source,
        "posting_hash": posting_hash,
        "posting_sources": ctx["source_notes"],
        "posting_skills": posting_skills,
        "gap_competencies": gap_competencies,
        "company_research": company_research,
        "questions": questions,
        "star_stories": star_stories,
        "questions_to_ask": questions_to_ask,
    }
    markdown = render_prep_markdown(pack)
    prep_file = _write_prep_markdown_atomic(
        Path(tenant_root), company, role, pack["stage"], markdown
    )
    pack["prep_file"] = prep_file
    pack["markdown"] = markdown

    if est_tokens > 0 and saas_db.get_user(owner_root, user_id) is not None:
        billing.record_usage(owner_root, user_id, llm_tokens=est_tokens)

    if saas_db.get_user(owner_root, user_id) is not None:
        return saas_db.upsert_interview_prep(owner_root, user_id, pack)
    return pack
