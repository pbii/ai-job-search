"""Fase 4.2b: Prioritized learning recommendations & progress tracking per 4.2a skill gap."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from jobsearch import provider as provider_module
from jobsearch.errors import JobSearchError

from . import billing, interview_practice, interview_prep, saas_db

PROGRESS_STATUS_LABELS = {
    "belum_mulai": "Belum mulai",
    "sedang_dipelajari": "Sedang dipelajari",
    "selesai": "Selesai",
}

_URL_RE = re.compile(r"(?:https?://\S+|www\.\S+)", re.IGNORECASE)
_CERT_RE = re.compile(
    r"\b(?:wajib\s+punya\s+sertifikat|sertifikasi\s+resmi|certification\s+required|certified\s+[a-z0-9]+)\b",
    re.IGNORECASE,
)

# Prerequisite edges: child_skill_lower -> tuple of prerequisite_skill_lower
_PREREQUISITES: dict[str, tuple[str, ...]] = {
    "kubernetes": ("docker",),
    "terraform": ("docker", "aws", "ci/cd"),
    "fastapi": ("python",),
    "django": ("python",),
    "flask": ("python",),
    "pytorch": ("python",),
    "typescript": ("javascript",),
    "react": ("javascript",),
    "next.js": ("react", "typescript"),
    "postgresql": ("sql",),
    "mysql": ("sql",),
    "graphql": ("rest api",),
    "grpc": ("rest api",),
}

_KNOWN_OFFICIAL_DOCS: dict[str, str] = {
    "docker": "Dokumentasi resmi Docker",
    "kubernetes": "Dokumentasi resmi Kubernetes",
    "python": "Dokumentasi resmi Python",
    "fastapi": "Dokumentasi resmi FastAPI",
    "django": "Dokumentasi resmi Django",
    "postgresql": "Dokumentasi resmi PostgreSQL",
    "mysql": "Dokumentasi resmi MySQL",
    "redis": "Dokumentasi resmi Redis",
    "graphql": "Dokumentasi resmi GraphQL",
    "javascript": "MDN Web Docs (JavaScript)",
    "typescript": "Dokumentasi resmi TypeScript",
    "react": "Dokumentasi resmi React",
    "next.js": "Dokumentasi resmi Next.js",
    "go": "Dokumentasi resmi Go",
    "aws": "Dokumentasi resmi AWS",
    "terraform": "Dokumentasi resmi Terraform",
    "pytest": "Dokumentasi resmi Pytest",
    "grpc": "Dokumentasi resmi gRPC",
}

_TOPIC_BLUEPRINTS: dict[str, list[str]] = {
    "docker": [
        "Docker: konsep image, container, dan Dockerfile dasar",
        "Manajemen port, environment variable, dan volume persisten",
        "Docker Compose untuk orkestrasi multi-container lokal",
        "Praktik membuat image ringkas (multi-stage build) & debugging container",
    ],
    "kubernetes": [
        "Arsitektur cluster, Pod, Deployment, dan Service",
        "ConfigMap, Secret, serta manajemen environment aplikasi",
        "Health probe (readiness/liveness) dan scaling dasar",
        "Troubleshooting pod crash, log, dan port-forward lokal",
    ],
    "graphql": [
        "Schema Definition Language (SDL): type, query, dan mutation",
        "Desain resolver & penanganan error terstruktur",
        "Pencegahan N+1 query (batching/DataLoader)",
        "Integrasi autentikasi dan pengujian endpoint GraphQL",
    ],
    "postgresql": [
        "Pemodelan relasi, tipe data, dan constraint dasar",
        "Query lanjutan (JOIN, CTE, agregasi) dan transaksi ACID",
        "Indeksing & pembacaan EXPLAIN ANALYZE untuk optimasi latensi",
        "Migrasi skema aman dan backup/restore dasar",
    ],
    "aws": [
        "Konsep akun, IAM least-privilege, dan region/AZ",
        "Compute & storage inti (EC2/ECS, S3, RDS)",
        "Jaringan dasar (VPC, subnet, security group)",
        "Logging, monitoring, dan kontrol biaya dasar",
    ],
    "ci/cd": [
        "Alur pipeline build, lint, dan automated testing",
        "Manajemen secrets & variabel lingkungan per stage",
        "Strategi artifact build dan deployment otomatis bertahap",
    ],
    "terraform": [
        "Konsep Infrastructure as Code, provider, dan state",
        "Penulisan resource, variable, dan output modular",
        "Alur plan, apply, serta pengamanan remote state",
    ],
    "typescript": [
        "Sistem tipe dasar, union, interface, dan type narrowing",
        "Generics dan utility types untuk kode reusable",
        "Konfigurasi tsconfig dan integrasi dengan proyek API/frontend",
    ],
}

_SEVERITY_RANK = {"kritis": 0, "sedang": 1, "ringan": 2}


def _strip_urls(text: str) -> str:
    cleaned = _URL_RE.sub("", str(text or ""))
    return " ".join(cleaned.split()).strip(" ,;-")


def _strip_ungrounded_certs(text: str, allow_cert: bool) -> str:
    if allow_cert:
        return text
    return _CERT_RE.sub("penguasaan praktik langsung", text)


def _default_effort_estimate(severity: str, candidate_level: str) -> str:
    if candidate_level == "punya dasar":
        return "Estimasi kasar: ~4–8 jam (sekitar 2–4 hari latihan terarah, bukan angka pasti)."
    if severity == "kritis":
        return "Estimasi kasar: ~10–16 jam (sekitar 1–2 minggu latihan bertahap, bukan angka pasti)."
    return "Estimasi kasar: ~4–6 jam (sekitar 2–3 hari pengenalan & latihan mini, bukan angka pasti)."


def _ensure_estimate_phrasing(raw_effort: str, severity: str, candidate_level: str) -> str:
    cleaned = _strip_urls(raw_effort)
    if not cleaned:
        return _default_effort_estimate(severity, candidate_level)
    low = cleaned.casefold()
    if "estimasi" not in low and "perkiraan" not in low and "kasar" not in low:
        cleaned = f"Estimasi kasar: {cleaned}"
    if "bukan" not in low and "kasar" not in low:
        cleaned = f"{cleaned} (perkiraan kasar)."
    return cleaned


def _default_topics(skill: str, candidate_level: str) -> list[str]:
    blueprint = _TOPIC_BLUEPRINTS.get(skill.casefold())
    if blueprint:
        return list(blueprint)
    if candidate_level == "punya dasar":
        return [
            f"{skill}: penguatan konsep inti dan pola penggunaan produksi",
            f"{skill}: penanganan error, pengujian, dan praktik terbaik",
            f"{skill}: proyek latihan mini terintegrasi dengan stack Anda",
        ]
    return [
        f"{skill}: fondasi konsep, arsitektur, dan terminologi utama",
        f"{skill}: setup lingkungan lokal & contoh implementasi dasar",
        f"{skill}: latihan proyek kecil untuk membuktikan pemahaman praktis",
    ]


def _default_resources(skill: str) -> list[str]:
    official = _KNOWN_OFFICIAL_DOCS.get(skill.casefold())
    if official:
        return [
            official,
            f"Tutorial terstruktur (alur dasar ke praktik {skill})",
            f"Latihan / proyek kecil mandiri menggunakan {skill}",
        ]
    return [
        f"Dokumentasi resmi terkait {skill} (jika tersedia)",
        "Tutorial pengantar terstruktur (konsep dasar & contoh kode)",
        f"Latihan / proyek mini mandiri untuk mempraktikkan {skill}",
    ]


def _order_gaps_with_dependencies(
    items_by_key: dict[str, dict[str, Any]],
    base_order_keys: list[str],
) -> list[dict[str, Any]]:
    """Order gaps by severity (kritis->sedang->ringan) while guaranteeing dependencies come first."""
    emitted: set[str] = set()
    visiting: set[str] = set()
    ordered: list[dict[str, Any]] = []

    def _emit(key: str) -> None:
        if key in emitted or key in visiting or key not in items_by_key:
            return
        visiting.add(key)
        item = items_by_key[key]
        for dep_key in item.get("_dep_keys", []):
            if dep_key in items_by_key and dep_key not in emitted:
                _emit(dep_key)
        visiting.discard(key)
        emitted.add(key)
        ordered.append(item)

    for key in base_order_keys:
        _emit(key)

    for idx, item in enumerate(ordered, start=1):
        item.pop("_dep_keys", None)
        item["priority_order"] = idx
    return ordered


def _sanitize_learning_item(
    *,
    gap: dict[str, Any],
    raw_rec: dict[str, Any] | None,
    available_gap_keys: dict[str, str],
    allow_cert: bool,
) -> dict[str, Any]:
    skill = str(gap["skill"])
    skill_key = interview_prep.slug_part(skill)
    severity = str(gap.get("severity") or "sedang")
    importance = str(gap.get("importance") or "wajib")
    candidate_level = str(gap.get("candidate_level") or "belum pernah")

    topics: list[str] = []
    if isinstance(raw_rec, dict) and isinstance(raw_rec.get("topics"), list):
        for t in raw_rec["topics"]:
            cleaned = _strip_ungrounded_certs(_strip_urls(str(t)), allow_cert)
            if cleaned and cleaned.casefold() != skill.casefold() and cleaned.casefold() != f"belajar {skill.casefold()}":
                topics.append(cleaned)
    if len(topics) < 2:
        topics = _default_topics(skill, candidate_level)

    learning_sequence: list[str] = []
    if isinstance(raw_rec, dict) and isinstance(raw_rec.get("learning_sequence"), list):
        for idx, step in enumerate(raw_rec["learning_sequence"], start=1):
            cleaned = _strip_ungrounded_certs(_strip_urls(str(step)), allow_cert)
            if cleaned:
                learning_sequence.append(cleaned)
    if not learning_sequence:
        learning_sequence = [f"{i}. {t}" for i, t in enumerate(topics, start=1)]

    resource_types: list[str] = []
    if isinstance(raw_rec, dict) and isinstance(raw_rec.get("resource_types"), list):
        for r in raw_rec["resource_types"]:
            cleaned = _strip_ungrounded_certs(_strip_urls(str(r)), allow_cert)
            if cleaned:
                resource_types.append(cleaned)
    if not resource_types:
        resource_types = _default_resources(skill)

    raw_effort = str(raw_rec.get("effort_estimate") or "") if isinstance(raw_rec, dict) else ""
    effort_estimate = _ensure_estimate_phrasing(raw_effort, severity, candidate_level)

    # Dependencies: combine static known prerequisites + valid LLM depends_on inside gap list
    dep_keys: list[str] = []
    for prereq_name in _PREREQUISITES.get(skill.casefold(), ()):
        pk = interview_prep.slug_part(prereq_name)
        if pk in available_gap_keys and pk != skill_key and pk not in dep_keys:
            dep_keys.append(pk)

    if isinstance(raw_rec, dict) and isinstance(raw_rec.get("depends_on"), list):
        for dep in raw_rec["depends_on"]:
            dk = interview_prep.slug_part(str(dep))
            if dk in available_gap_keys and dk != skill_key and dk not in dep_keys:
                dep_keys.append(dk)

    depends_on_names = [available_gap_keys[dk] for dk in dep_keys]
    dependency_note = ""
    if depends_on_names:
        dependency_note = (
            f"Ketergantungan belajar: pelajari dasar {', '.join(depends_on_names)} terlebih dahulu sebelum {skill}."
        )

    return {
        "skill": skill,
        "skill_key": skill_key,
        "severity": severity,
        "importance": importance,
        "candidate_level": candidate_level,
        "required_level": str(gap.get("required_level") or "tidak disebut"),
        "topics": topics,
        "learning_sequence": learning_sequence,
        "effort_estimate": effort_estimate,
        "resource_types": resource_types,
        "depends_on": depends_on_names,
        "dependency_note": dependency_note,
        "_dep_keys": dep_keys,
    }


def _build_llm_messages(analysis: dict[str, Any]) -> list[dict[str, str]]:
    system = (
        "Anda menyusun rekomendasi belajar per celah skill berdasarkan hasil analisis 4.2a. "
        "ATURAN KEJUJURAN WAJIB:\n"
        "1) JANGAN mengarang URL kursus, tutorial, atau artikel apa pun. Sebutkan JENIS sumber atau nama dokumentasi resmi terkenal TANPA URL.\n"
        "2) JANGAN mengarang syarat sertifikasi.\n"
        "3) Setiap celah wajib punya topik spesifik bertahap (bukan sekadar 'belajar X'), urutan belajar dasar->lanjutan, dan estimasi usaha kasar (jelas berlabel estimasi).\n"
        "4) Bila celah B bergantung pada dasar celah A, cantumkan A di depends_on.\n"
        "5) Balas HANYA JSON valid: "
        '{"recommendations": [{"skill": "...", "topics": ["..."], "learning_sequence": ["1. ..."], '
        '"effort_estimate": "Estimasi kasar: ...", "resource_types": ["..."], "depends_on": ["..."]}]}'
    )
    user = (
        f"Lowongan: {analysis.get('company')} — {analysis.get('role')}\n"
        f"Daftar celah 4.2a:\n{json.dumps(analysis.get('gaps') or [], ensure_ascii=False)}"
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def generate_learning_plan(
    owner_root: Path,
    user_id: str,
    *,
    gap_key: str,
    config_path: str | Path | None = None,
    provider: Any | None = None,
) -> dict[str, Any]:
    """Generate and persist prioritized 4.2b learning recommendations from saved 4.2a gaps."""
    analysis = saas_db.get_skill_gap_analysis(owner_root, user_id, gap_key)
    if analysis is None:
        raise LookupError("Analisis celah skill 4.2a tidak ditemukan untuk akun ini.")

    gaps = list(analysis.get("gaps") or [])
    if not gaps:
        plan = saas_db.upsert_learning_plan(
            owner_root,
            user_id,
            gap_key=gap_key,
            plan_source="empty_gaps",
            items=[],
        )
        return merge_plan_with_progress(owner_root, user_id, gap_key, plan)

    sorted_gaps = sorted(
        gaps,
        key=lambda g: (_SEVERITY_RANK.get(str(g.get("severity")), 9), str(g.get("skill", "")).casefold()),
    )
    available_gap_keys = {
        interview_prep.slug_part(str(g["skill"])): str(g["skill"])
        for g in sorted_gaps
    }
    allow_cert = any(
        "certif" in str(g.get("evidence") or "").casefold() or "sertif" in str(g.get("evidence") or "").casefold()
        for g in sorted_gaps
    )

    cfg = interview_practice._load_llm_config(config_path, owner_root, user_id)
    active_provider = provider
    if active_provider is None and cfg.api_key():
        active_provider = provider_module.OpenAICompatibleProvider(cfg)

    raw_by_skill: dict[str, dict[str, Any]] = {}
    plan_source = "deterministic_offline"
    est_tokens = 0

    if active_provider is not None:
        billing.enforce_llm_quota(owner_root, user_id)
        messages = _build_llm_messages(analysis)
        try:
            assistant_msg = active_provider.chat(messages)
            content = str((assistant_msg or {}).get("content") or "").strip()
            if content.startswith("```"):
                content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.S).strip()
            parsed = json.loads(content)
            recs = parsed.get("recommendations") if isinstance(parsed, dict) else None
            if isinstance(recs, list):
                for rec in recs:
                    if isinstance(rec, dict) and rec.get("skill"):
                        raw_by_skill[interview_prep.slug_part(str(rec["skill"]))] = rec
                plan_source = "llm"
                est_tokens = max(
                    1,
                    (sum(len(m["content"]) for m in messages) + len(content)) // 4,
                )
            else:
                plan_source = "deterministic_fallback"
        except (JobSearchError, json.JSONDecodeError):
            plan_source = "deterministic_fallback"

    items_by_key: dict[str, dict[str, Any]] = {}
    base_order_keys: list[str] = []
    for gap in sorted_gaps:
        sk = interview_prep.slug_part(str(gap["skill"]))
        sanitized = _sanitize_learning_item(
            gap=gap,
            raw_rec=raw_by_skill.get(sk),
            available_gap_keys=available_gap_keys,
            allow_cert=allow_cert,
        )
        items_by_key[sk] = sanitized
        base_order_keys.append(sk)

    ordered_items = _order_gaps_with_dependencies(items_by_key, base_order_keys)

    if est_tokens > 0 and saas_db.get_user(owner_root, user_id) is not None:
        billing.record_usage(owner_root, user_id, llm_tokens=est_tokens)

    saved_plan = saas_db.upsert_learning_plan(
        owner_root,
        user_id,
        gap_key=gap_key,
        plan_source=plan_source,
        items=ordered_items,
    )
    return merge_plan_with_progress(owner_root, user_id, gap_key, saved_plan)


def merge_plan_with_progress(
    owner_root: Path,
    user_id: str,
    gap_key: str,
    plan: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Attach per-skill progress status onto a learning plan without mutating 4.2a gaps."""
    target = plan if plan is not None else saas_db.get_learning_plan(owner_root, user_id, gap_key)
    if target is None:
        return None
    progress_map = saas_db.list_skill_gap_progress(owner_root, user_id, gap_key)
    enriched_items: list[dict[str, Any]] = []
    counts = {"belum_mulai": 0, "sedang_dipelajari": 0, "selesai": 0}
    for item in target.get("items") or []:
        skey = str(item.get("skill_key") or interview_prep.slug_part(str(item.get("skill") or "")))
        prog = progress_map.get(skey)
        status = prog["status"] if prog else "belum_mulai"
        counts[status] = counts.get(status, 0) + 1
        enriched_items.append(
            {
                **item,
                "skill_key": skey,
                "progress_status": status,
                "progress_label": PROGRESS_STATUS_LABELS.get(status, status),
                "progress_updated_at": prog["updated_at"] if prog else None,
            }
        )
    return {
        **target,
        "items": enriched_items,
        "progress_counts": counts,
    }


def update_gap_progress(
    owner_root: Path,
    user_id: str,
    *,
    gap_key: str,
    skill_key: str,
    status: str,
) -> dict[str, Any]:
    """Update user's learning progress for one gap skill without changing 4.2a analysis."""
    analysis = saas_db.get_skill_gap_analysis(owner_root, user_id, gap_key)
    if analysis is None:
        raise LookupError("Analisis celah skill tidak ditemukan untuk akun ini.")

    target_gap = next(
        (
            g
            for g in (analysis.get("gaps") or [])
            if interview_prep.slug_part(str(g.get("skill") or "")) == skill_key.strip()
        ),
        None,
    )
    if target_gap is None:
        raise LookupError("Celah skill tidak ditemukan pada analisis lowongan ini.")

    return saas_db.set_skill_gap_progress(
        owner_root,
        user_id,
        gap_key=gap_key,
        skill_key=interview_prep.slug_part(str(target_gap["skill"])),
        skill_name=str(target_gap["skill"]),
        status=status,
    )
