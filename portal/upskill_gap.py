"""Fase 4.2a: Per-job skill gap analysis grounded in candidate profile & posting."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from jobsearch import provider as provider_module
from jobsearch import tracker
from jobsearch.errors import JobSearchError

from . import approvals, billing, interview_practice, interview_prep, saas_db

LEVEL_NOT_STATED = "tidak disebut"

_NICE_TO_HAVE_MARKERS = (
    "nice to have",
    "nice-to-have",
    "preferred",
    "bonus",
    "plus",
    "good to have",
    "nilai tambah",
    "diutamakan",
    "opsional",
)
_LEVEL_PATTERN = re.compile(
    r"(\b\d+\+?\s*(?:years?|yrs?|tahun)\b"
    r"|\b(?:senior|mid-level|mid|junior|entry|advanced|intermediate|basic|beginner|expert|proficient|fluent|native|production|dasar|menengah|mahir|lanjut)\b)",
    re.IGNORECASE,
)
_BASIC_MARKERS = ("basic", "dasar", "familiar", "beginner", "pemula", "learning", "belajar")


def list_analyzable_jobs(
    owner_root: Path, tenant_root: Path, user_id: str
) -> list[dict[str, Any]]:
    """List user's tracked/approved/ranked jobs eligible for per-job skill gap analysis."""
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    order: list[tuple[str, str]] = []

    def _add(entry: dict[str, Any]) -> None:
        comp = str(entry.get("company") or "").strip()
        role = str(entry.get("role") or "").strip()
        if not (comp or role):
            return
        pair = (comp.casefold(), role.casefold())
        gap_key = interview_prep.make_prep_key(comp, role)
        if pair in merged:
            for k in ("app_id", "url", "posting_text"):
                if not merged[pair].get(k) and entry.get(k):
                    merged[pair][k] = entry[k]
            return
        merged[pair] = {
            "gap_key": gap_key,
            "app_id": str(entry.get("app_id") or ""),
            "company": comp,
            "role": role,
            "url": str(entry.get("url") or "").strip(),
            "status": str(entry.get("status") or "-").strip(),
            "source_kind": str(entry.get("source_kind") or "tracker"),
            "posting_text": str(entry.get("posting_text") or ""),
        }
        order.append(pair)

    try:
        _, tracker_rows = tracker.load_tracker(Path(tenant_root))
    except JobSearchError:
        tracker_rows = []
    for row in sorted(
        tracker_rows,
        key=lambda r: (str(r.get("date") or ""), str(r.get("company") or "")),
        reverse=True,
    ):
        _add(
            {
                "company": row.get("company"),
                "role": row.get("role"),
                "url": row.get("source"),
                "status": row.get("status") or "applied",
                "source_kind": "tracker",
            }
        )

    for app in approvals.list_applications(
        Path(tenant_root), user_id=user_id, db_root=owner_root
    ):
        if str(app.get("status") or "").lower() == "skipped":
            continue
        _add(
            {
                "app_id": app.get("id"),
                "company": app.get("company"),
                "role": app.get("role"),
                "url": app.get("url"),
                "status": app.get("status"),
                "source_kind": "approval",
            }
        )

    if saas_db.get_user(owner_root, user_id) is not None:
        for job in saas_db.list_scraped_jobs(owner_root, user_id):
            _add(
                {
                    "company": job.get("company"),
                    "role": job.get("title"),
                    "url": job.get("url"),
                    "status": job.get("status") or "scraped",
                    "source_kind": "scraped",
                }
            )
        saved_map = {
            item["gap_key"]: item
            for item in saas_db.list_skill_gap_analyses(owner_root, user_id)
        }
    else:
        saved_map = {}

    results: list[dict[str, Any]] = []
    for pair in order:
        item = merged[pair]
        saved = saved_map.get(item["gap_key"])
        item["has_analysis"] = saved is not None
        item["updated_at"] = saved["updated_at"] if saved else None
        results.append(item)
    return results


def _detect_candidate_level(skill_label: str, profile: dict[str, Any]) -> tuple[str, str]:
    """Return ('pernah pakai'|'punya dasar'|'belum pernah', evidence) strictly from profile."""
    needle = skill_label.casefold()
    raw_skills = [str(s).strip() for s in (profile.get("skills") or []) if str(s).strip()]
    experiences = list(profile.get("experience") or [])
    summary = str(profile.get("summary") or "").strip()

    def _matches(text: str) -> bool:
        low = text.casefold()
        if needle in low:
            return True
        tokens = [
            t
            for t in re.split(r"[\s/]+", needle)
            if len(t) >= 2 and t not in {"api", "system", "design", "testing"}
        ]
        return any(
            re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", low)
            for t in tokens
        )

    matched_skill_entry = next((s for s in raw_skills if _matches(s)), None)
    matched_exp = next(
        (e for e in experiences if _matches(str(e.get("text") or ""))),
        None,
    )
    matched_summary = _matches(summary)

    if matched_skill_entry and any(m in matched_skill_entry.casefold() for m in _BASIC_MARKERS):
        return "punya dasar", f"Tercatat di profil sebagai dasar ({matched_skill_entry})."

    if matched_exp is not None:
        comp = matched_exp.get("company") or "pengalaman kerja"
        return "pernah pakai", f"Tercatat pada pengalaman di {comp}."

    if matched_skill_entry is not None:
        return "punya dasar", f"Tercatat di daftar skill profil ({matched_skill_entry}), belum terlihat detailnya di riwayat pengalaman."

    if matched_summary:
        return "punya dasar", "Disebut di ringkasan profil."

    return "belum pernah", "Belum tercatat di skill maupun pengalaman profil."


def _extract_level_from_posting_lines(skill_label: str, posting_text: str) -> str:
    """Return explicit level stated near *skill_label* in posting, else LEVEL_NOT_STATED."""
    needle = skill_label.casefold()
    tokens = [
        t
        for t in re.split(r"[\s/]+", needle)
        if len(t) >= 2 and t not in {"api", "system", "design", "testing"}
    ]
    for line in (posting_text or "").splitlines():
        low_line = line.casefold()
        if needle in low_line or any(
            re.search(rf"(?<![a-z0-9]){re.escape(t)}(?![a-z0-9])", low_line)
            for t in tokens
        ):
            m = _LEVEL_PATTERN.search(line)
            if m:
                return m.group(1).strip()
    return LEVEL_NOT_STATED


def _extract_posting_requirements(posting_text: str, role: str) -> list[dict[str, str]]:
    """Extract required vs nice-to-have skills and stated levels directly from posting text."""
    lines = [ln.strip() for ln in (posting_text or "").splitlines() if ln.strip()]
    in_nice_section = False
    found: dict[str, dict[str, str]] = {}
    order: list[str] = []

    for line in lines:
        low_line = line.casefold()
        if any(m in low_line for m in _NICE_TO_HAVE_MARKERS) and len(line) < 90:
            in_nice_section = True
        elif any(
            hdr in low_line
            for hdr in ("requirements", "required", "qualifications", "must have", "syarat wajib", "kualifikasi")
        ) and len(line) < 90:
            in_nice_section = False

        line_is_nice = in_nice_section or any(m in low_line for m in _NICE_TO_HAVE_MARKERS)
        importance = "nice-to-have" if line_is_nice else "wajib"

        for needle, label in interview_prep._TECH_KEYWORDS:
            pat = rf"(?<![a-z0-9]){re.escape(needle.strip())}(?![a-z0-9])"
            if re.search(pat, low_line):
                level_match = _LEVEL_PATTERN.search(line)
                req_level = level_match.group(1).strip() if level_match else LEVEL_NOT_STATED
                key = label.casefold()
                if key not in found:
                    found[key] = {
                        "skill": label,
                        "required_level": req_level,
                        "importance": importance,
                        "posting_line": line[:240],
                    }
                    order.append(key)
                else:
                    if found[key]["required_level"] == LEVEL_NOT_STATED and req_level != LEVEL_NOT_STATED:
                        found[key]["required_level"] = req_level
                    if importance == "wajib":
                        found[key]["importance"] = "wajib"

    # Also inspect role title when posting has minimal lines
    role_low = (role or "").casefold()
    for needle, label in interview_prep._TECH_KEYWORDS:
        pat = rf"(?<![a-z0-9]){re.escape(needle.strip())}(?![a-z0-9])"
        if re.search(pat, role_low):
            key = label.casefold()
            if key not in found:
                found[key] = {
                    "skill": label,
                    "required_level": LEVEL_NOT_STATED,
                    "importance": "wajib",
                    "posting_line": role,
                }
                order.append(key)

    return [found[k] for k in order]


def _compute_severity(importance: str, candidate_level: str) -> str:
    if importance == "nice-to-have":
        return "ringan"
    if candidate_level == "belum pernah":
        return "kritis"
    return "sedang"


def _level_meets_requirement(required_level: str, candidate_level: str) -> bool:
    if candidate_level == "belum pernah":
        return False
    if candidate_level == "pernah pakai":
        # If posting asks explicitly for senior/expert/5+ years and candidate only has general exp,
        # keep it matched unless marked basic, or let explicit LLM note higher bar.
        return True
    # candidate_level == "punya dasar": meets nice-to-have only if level isn't advanced/senior
    return False


def _deterministic_gap_analysis(
    *,
    profile: dict[str, Any],
    posting_text: str,
    role: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    reqs = _extract_posting_requirements(posting_text, role)
    gaps: list[dict[str, Any]] = []
    matched: list[dict[str, Any]] = []

    for req in reqs:
        skill = req["skill"]
        req_level = req["required_level"] or LEVEL_NOT_STATED
        importance = req["importance"]
        cand_level, evidence = _detect_candidate_level(skill, profile)

        if cand_level == "pernah pakai":
            matched.append(
                {
                    "skill": skill,
                    "required_level": req_level,
                    "candidate_level": cand_level,
                    "importance": importance,
                    "evidence": evidence,
                }
            )
            continue

        severity = _compute_severity(importance, cand_level)
        gaps.append(
            {
                "skill": skill,
                "required_level": req_level,
                "candidate_level": cand_level,
                "importance": importance,
                "severity": severity,
                "evidence": f"Syarat '{importance}' di lowongan. {evidence}",
            }
        )

    severity_rank = {"kritis": 0, "sedang": 1, "ringan": 2}
    gaps.sort(key=lambda g: (severity_rank.get(g["severity"], 9), g["skill"].casefold()))
    return gaps, matched


def _validate_and_normalize_analysis(
    *,
    raw_gaps: list[Any],
    raw_matched: list[Any],
    profile: dict[str, Any],
    posting_text: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Enforce honesty rules on LLM output: no guessed levels, no fabricated candidate skills."""
    gaps: list[dict[str, Any]] = []
    matched: list[dict[str, Any]] = []
    seen_skills: set[str] = set()

    for item in raw_matched:
        if not isinstance(item, dict):
            continue
        skill = str(item.get("skill") or "").strip()
        if not skill or skill.casefold() in seen_skills:
            continue
        cand_level, evidence = _detect_candidate_level(skill, profile)
        stated_level = _extract_level_from_posting_lines(skill, posting_text)
        raw_req_level = str(item.get("required_level") or "").strip()
        req_level = (
            raw_req_level
            if stated_level != LEVEL_NOT_STATED and raw_req_level
            else stated_level
        )
        imp = "nice-to-have" if str(item.get("importance") or "").lower() == "nice-to-have" else "wajib"

        if cand_level == "belum pernah":
            # LLM hallucinated a match -> move to gaps honestly!
            gaps.append(
                {
                    "skill": skill,
                    "required_level": req_level,
                    "candidate_level": "belum pernah",
                    "importance": imp,
                    "severity": _compute_severity(imp, "belum pernah"),
                    "evidence": evidence,
                }
            )
            seen_skills.add(skill.casefold())
            continue

        matched.append(
            {
                "skill": skill,
                "required_level": req_level,
                "candidate_level": cand_level,
                "importance": imp,
                "evidence": str(item.get("evidence") or evidence),
            }
        )
        seen_skills.add(skill.casefold())

    for item in raw_gaps:
        if not isinstance(item, dict):
            continue
        skill = str(item.get("skill") or "").strip()
        if not skill or skill.casefold() in seen_skills:
            continue
        cand_level, evidence = _detect_candidate_level(skill, profile)
        stated_level = _extract_level_from_posting_lines(skill, posting_text)
        raw_req_level = str(item.get("required_level") or "").strip()
        # Honesty: never keep a guessed level if posting didn't state any level for this skill.
        if stated_level == LEVEL_NOT_STATED:
            req_level = LEVEL_NOT_STATED
        else:
            req_level = raw_req_level or stated_level
        imp = "nice-to-have" if str(item.get("importance") or "").lower() == "nice-to-have" else "wajib"

        if cand_level == "pernah pakai" and stated_level == LEVEL_NOT_STATED:
            matched.append(
                {
                    "skill": skill,
                    "required_level": req_level,
                    "candidate_level": cand_level,
                    "importance": imp,
                    "evidence": evidence,
                }
            )
            seen_skills.add(skill.casefold())
            continue

        effective_level = "punya dasar" if cand_level == "pernah pakai" else cand_level
        severity = _compute_severity(imp, effective_level)
        gaps.append(
            {
                "skill": skill,
                "required_level": req_level,
                "candidate_level": effective_level,
                "importance": imp,
                "severity": severity,
                "evidence": str(item.get("evidence") or evidence),
            }
        )
        seen_skills.add(skill.casefold())

    severity_rank = {"kritis": 0, "sedang": 1, "ringan": 2}
    gaps.sort(key=lambda g: (severity_rank.get(g["severity"], 9), g["skill"].casefold()))
    return gaps, matched


def _build_llm_messages(
    *,
    company: str,
    role: str,
    posting_text: str,
    profile: dict[str, Any],
) -> list[dict[str, str]]:
    system = (
        "Anda menganalisis celah skill antara profil kandidat dan satu deskripsi lowongan. "
        "ATURAN KEJUJURAN WAJIB:\n"
        "1) Hanya gunakan skill yang benar-benar ada di profil dan syarat yang tertulis di lowongan.\n"
        "2) Bila deskripsi lowongan TIDAK menyebut level untuk suatu skill, isi required_level dengan tepat: 'tidak disebut'. Jangan menebak!\n"
        "3) Bila profil TIDAK menyebut suatu skill, isi candidate_level dengan tepat: 'belum pernah'.\n"
        "4) Hanya buat analisis celah — JANGAN buat rekomendasi kursus/belajar.\n"
        "5) Balas HANYA JSON valid: "
        '{"gaps": [{"skill": "...", "required_level": "...", "candidate_level": "punya dasar|belum pernah", '
        '"importance": "wajib|nice-to-have", "severity": "kritis|sedang|ringan", "evidence": "..."}], '
        '"matched_skills": [{"skill": "...", "required_level": "...", "candidate_level": "pernah pakai|punya dasar", '
        '"importance": "wajib|nice-to-have", "evidence": "..."}]}'
    )
    user = (
        f"Lowongan: {company} — {role}\n"
        f"Deskripsi lowongan:\n{posting_text[:6000]}\n\n"
        f"Profil kandidat:\n{json.dumps({'skills': profile.get('skills', []), 'experience': profile.get('experience', []), 'summary': profile.get('summary', '')}, ensure_ascii=False)[:4000]}"
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def analyze_skill_gaps(
    owner_root: Path,
    tenant_root: Path,
    user_id: str,
    *,
    company: str,
    role: str,
    app_id: str = "",
    url: str = "",
    posting_text_override: str = "",
    config_path: str | Path | None = None,
    provider: Any | None = None,
) -> dict[str, Any]:
    """Analyze skill gaps for one job against candidate profile & persist per job + per user."""
    if not str(company or "").strip() or not str(role or "").strip():
        raise ValueError("Perusahaan dan posisi wajib diisi untuk analisis celah skill.")

    profile = interview_prep.load_candidate_profile(owner_root, tenant_root, user_id)
    ctx = interview_prep.load_posting_context(
        owner_root,
        tenant_root,
        user_id,
        company=company,
        role=role,
        url=url,
        posting_text_override=posting_text_override,
    )
    posting_text = ctx["posting_text"]
    if not posting_text.strip():
        raise ValueError(
            "Deskripsi lowongan belum tersedia. Tempel deskripsi lowongan agar analisis tidak menebak-nebak."
        )

    cfg = interview_practice._load_llm_config(config_path, owner_root, user_id)
    active_provider = provider
    if active_provider is None and cfg.api_key():
        active_provider = provider_module.OpenAICompatibleProvider(cfg)

    analysis_source = "deterministic_offline"
    est_tokens = 0
    gaps: list[dict[str, Any]]
    matched_skills: list[dict[str, Any]]

    if active_provider is not None:
        billing.enforce_llm_quota(owner_root, user_id)
        messages = _build_llm_messages(
            company=company,
            role=role,
            posting_text=posting_text,
            profile=profile,
        )
        try:
            assistant_msg = active_provider.chat(messages)
            content = str((assistant_msg or {}).get("content") or "").strip()
            if content.startswith("```"):
                content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.S).strip()
            parsed = json.loads(content)
            if isinstance(parsed, dict) and (
                isinstance(parsed.get("gaps"), list)
                or isinstance(parsed.get("matched_skills"), list)
            ):
                gaps, matched_skills = _validate_and_normalize_analysis(
                    raw_gaps=list(parsed.get("gaps") or []),
                    raw_matched=list(parsed.get("matched_skills") or []),
                    profile=profile,
                    posting_text=posting_text,
                )
                analysis_source = "llm"
                est_tokens = max(
                    1,
                    (sum(len(m["content"]) for m in messages) + len(content)) // 4,
                )
            else:
                gaps, matched_skills = _deterministic_gap_analysis(
                    profile=profile, posting_text=posting_text, role=role
                )
                analysis_source = "deterministic_fallback"
        except (JobSearchError, json.JSONDecodeError):
            gaps, matched_skills = _deterministic_gap_analysis(
                profile=profile, posting_text=posting_text, role=role
            )
            analysis_source = "deterministic_fallback"
    else:
        gaps, matched_skills = _deterministic_gap_analysis(
            profile=profile, posting_text=posting_text, role=role
        )

    summary = {
        "critical": sum(1 for g in gaps if g["severity"] == "kritis"),
        "medium": sum(1 for g in gaps if g["severity"] == "sedang"),
        "light": sum(1 for g in gaps if g["severity"] == "ringan"),
        "total_gaps": len(gaps),
        "matched_count": len(matched_skills),
    }

    gap_key = interview_prep.make_prep_key(company, role)
    posting_hash = interview_prep.compute_context_hash(posting_text, profile, "skill_gap")
    record: dict[str, Any] = {
        "gap_key": gap_key,
        "app_id": app_id,
        "company": company.strip(),
        "role": role.strip(),
        "url": url.strip(),
        "posting_hash": posting_hash,
        "profile_version": int(profile.get("version") or 1),
        "analysis_source": analysis_source,
        "summary": summary,
        "gaps": gaps,
        "matched_skills": matched_skills,
    }

    if est_tokens > 0 and saas_db.get_user(owner_root, user_id) is not None:
        billing.record_usage(owner_root, user_id, llm_tokens=est_tokens)

    if saas_db.get_user(owner_root, user_id) is not None:
        return saas_db.upsert_skill_gap_analysis(owner_root, user_id, record)
    return record
