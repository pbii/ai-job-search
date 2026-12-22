"""Fase 4.1b: Interview answer practice, LLM-powered rubric feedback, history & mock interview."""

from __future__ import annotations

import json
import random
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from jobsearch import config as config_module
from jobsearch import provider as provider_module
from jobsearch.errors import ConfigError, JobSearchError

from . import billing, saas_db

ASPECT_LABELS = {
    "star_structure": "Struktur STAR",
    "length_pacing": "Panjang Jawaban (1–2 menit)",
    "specificity": "Spesifik vs Generik",
    "consistency": "Konsistensi dengan Profil & STAR 4.1a",
}

_SITUATION_CUES = (
    "saat", "ketika", "waktu", "di ", "proyek", "context", "situation", "when", "during", "previously",
)
_TASK_CUES = (
    "tugas", "tanggung jawab", "harus", "diminta", "target", "task", "responsible", "needed to", "goal",
)
_ACTION_CUES = (
    "saya ", "aku ", "membangun", "membuat", "menggunakan", "memperbaiki", "menulis", "mengoptimalkan",
    "implement", "built", "created", "debugged", "refactored", "used", "wrote", "added", "designed",
)
_RESULT_CUES = (
    "hasil", "akhirnya", "berhasil", "dampak", "meningkat", "turun", "berkurang", "lebih cepat",
    "result", "outcome", "impact", "reduced", "improved", "increased", "saved", "delivered", "deployed",
    "%", "ms", "detik", "jam", "hari",
)


def extract_practice_questions(prep_pack: dict[str, Any]) -> list[dict[str, Any]]:
    """Flatten 4.1a prep questions without modifying the stored 4.1a material."""
    questions_block = prep_pack.get("questions") or {}
    star_stories = list(prep_pack.get("star_stories") or [])
    star_by_title = {
        str(s.get("title") or ""): s for s in star_stories if isinstance(s, dict)
    }

    flattened: list[dict[str, Any]] = []
    for idx, item in enumerate(questions_block.get("technical") or []):
        if not isinstance(item, dict) or not item.get("question"):
            continue
        skill = str(item.get("related_skill") or "").strip()
        matched_star = next(
            (
                s
                for s in star_stories
                if skill and skill.casefold() in str(s.get("title") or "").casefold()
            ),
            None,
        )
        flattened.append(
            {
                "question_id": f"tech_{idx}",
                "category": "technical",
                "category_label": "Teknis",
                "question": str(item["question"]),
                "reason": str(item.get("reason") or ""),
                "related_skill": skill,
                "star_ref": matched_star.get("title") if matched_star else "",
                "star_story": matched_star,
                "guidance": "",
            }
        )

    for idx, item in enumerate(questions_block.get("behavioral") or []):
        if not isinstance(item, dict) or not item.get("question"):
            continue
        star_ref = str(item.get("star_ref") or "").strip()
        flattened.append(
            {
                "question_id": f"behav_{idx}",
                "category": "behavioral",
                "category_label": "Behavioral",
                "question": str(item["question"]),
                "reason": str(item.get("reason") or ""),
                "related_skill": str(item.get("competency") or ""),
                "star_ref": star_ref,
                "star_story": star_by_title.get(star_ref),
                "guidance": "",
            }
        )

    for idx, item in enumerate(questions_block.get("tough") or []):
        if not isinstance(item, dict) or not item.get("question"):
            continue
        flattened.append(
            {
                "question_id": f"tough_{idx}",
                "category": "tough",
                "category_label": "Pertanyaan Sulit",
                "question": str(item["question"]),
                "reason": str(item.get("reason") or ""),
                "related_skill": "",
                "star_ref": "",
                "star_story": None,
                "guidance": str(item.get("guidance") or ""),
            }
        )

    return flattened


def _split_sentences(answer_text: str) -> list[str]:
    parts = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", answer_text or "") if s.strip()]
    return parts


def _deterministic_rubric_feedback(
    *,
    question_item: dict[str, Any],
    answer_text: str,
    profile: dict[str, Any],
    prep_pack: dict[str, Any],
) -> dict[str, Any]:
    """Deterministic Skill-07 rubric evaluation (used offline or as structural baseline)."""
    text = str(answer_text or "").strip()
    low = text.casefold()
    words = re.findall(r"\S+", text)
    word_count = len(words)
    est_seconds = max(1, round((word_count / 140.0) * 60)) if word_count else 0
    sentences = _split_sentences(text)

    # 1. STAR structure
    present: list[str] = []
    missing: list[str] = []
    if any(cue in low for cue in _SITUATION_CUES) or len(sentences) >= 2:
        present.append("Situation")
    else:
        missing.append("Situation")
    if any(cue in low for cue in _TASK_CUES):
        present.append("Task")
    else:
        missing.append("Task")
    if any(cue in low for cue in _ACTION_CUES):
        present.append("Action")
    else:
        missing.append("Action")
    if any(cue in low for cue in _RESULT_CUES) or bool(re.search(r"\b\d+(?:%|x|ms|s)?\b", low)):
        present.append("Result")
    else:
        missing.append("Result")

    star_score = max(1, 5 - len(missing))
    star_comment = (
        "Struktur STAR lengkap (Situation, Task, Action, Result)."
        if not missing
        else f"Bagian STAR yang belum terlihat jelas: {', '.join(missing)}."
    )

    # 2. Length pacing (1-2 min = ~110-280 words)
    if word_count < 45:
        length_status = "terlalu_singkat"
        length_score = 1
        length_comment = f"Jawaban terlalu singkat ({word_count} kata, ~{est_seconds} detik); target 1–2 menit (~120–260 kata)."
    elif word_count < 110:
        length_status = "agak_singkat"
        length_score = 3
        length_comment = f"Jawaban masih agak singkat ({word_count} kata, ~{est_seconds} detik); tambahkan detail agar mendekati 1–2 menit."
    elif word_count <= 280:
        length_status = "ideal"
        length_score = 5
        length_comment = f"Panjang jawaban pas ({word_count} kata, ~{est_seconds} detik), sesuai target 1–2 menit."
    else:
        length_status = "terlalu_panjang"
        length_score = 3
        length_comment = f"Jawaban terlalu panjang ({word_count} kata, ~{est_seconds} detik); padatkan agar tidak lewat 2 menit."

    # 3. Specificity
    profile_skills = [str(s).casefold() for s in (profile.get("skills") or []) if str(s).strip()]
    posting_skills = [str(s).casefold() for s in (prep_pack.get("posting_skills") or []) if str(s).strip()]
    known_tools = set(profile_skills + posting_skills)
    matched_tools = [t for t in known_tools if re.search(rf"\b{re.escape(t)}\b", low)]
    has_numbers = bool(re.search(r"\b\d+(?:\.\d+)?%?\b", low))
    has_action_detail = any(cue in low for cue in _ACTION_CUES)

    spec_points = 1
    if matched_tools:
        spec_points += 2
    if has_numbers:
        spec_points += 1
    if has_action_detail and word_count >= 50:
        spec_points += 1
    spec_score = min(5, spec_points)
    is_specific = spec_score >= 3
    spec_comment = (
        f"Cukup spesifik (menyebut detail konkret seperti {', '.join(matched_tools[:3]) or 'langkah kerja'})."
        if is_specific
        else "Masih terlalu generik — sebutkan alat/teknologi nyata, langkah spesifik Anda, dan dampak terukur yang benar-benar Anda alami."
    )

    # 4. Consistency with 4.1a STAR & profile
    star_story = question_item.get("star_story")
    referenced_star = str(question_item.get("star_ref") or "").strip() or None
    consistent = True
    consistency_score = 5
    consistency_notes: list[str] = []

    if isinstance(star_story, dict) and star_story.get("is_gap"):
        # If the referenced competency is a known gap, claiming years of production mastery contradicts 4.1a honesty.
        gap_skill = str(star_story.get("competency") or "").casefold()
        if gap_skill and gap_skill in low and not any(
            honest_cue in low
            for honest_cue in ("belum", "belajar", "pelajari", "mengakui", "gap", "haven't", "learning", "bridg")
        ):
            consistent = False
            consistency_score = 2
            consistency_notes.append(
                f"Di materi 4.1a '{star_story['competency']}' ditandai celah profil; hindari mengklaim pengalaman produksi yang belum ada — akui celah lalu jembatani."
            )
        else:
            consistency_notes.append(
                f"Selaras dengan status celah kompetensi '{star_story.get('competency')}'."
            )
    elif isinstance(star_story, dict):
        story_blob = " ".join(
            [
                str(star_story.get("situation") or ""),
                str(star_story.get("action") or ""),
                str(star_story.get("source_fact") or ""),
            ]
        ).casefold()
        # Check if user mentions a completely different company not in profile experience
        exp_companies = [
            str(e.get("company") or "").strip().casefold()
            for e in (profile.get("experience") or [])
            if isinstance(e, dict) and e.get("company")
        ]
        if exp_companies and any(c in low for c in exp_companies):
            consistency_notes.append(f"Konsisten dengan STAR story rujukan ({referenced_star}).")
        elif word_count < 25:
            consistency_score = 3
            consistency_notes.append(
                f"Belum cukup terhubung dengan STAR rujukan ({referenced_star})."
            )
        else:
            consistency_notes.append(
                f"Tidak bertentangan dengan STAR rujukan ({referenced_star}); pastikan nama proyek/peran selaras dengan {star_story.get('source_fact', 'profil')}."
            )
    else:
        consistency_notes.append("Selaras dengan data profil dan konteks lowongan.")

    aspect_scores = {
        "star_structure": star_score,
        "length_pacing": length_score,
        "specificity": spec_score,
        "consistency": consistency_score,
    }
    weakest_aspect = min(aspect_scores, key=lambda k: aspect_scores[k])
    overall_score = round((sum(aspect_scores.values()) / 20.0) * 100)

    # Concrete sentence-level suggestions
    suggestions: list[str] = []
    first_sentence = sentences[0] if sentences else text[:120]
    last_sentence = sentences[-1] if sentences else text[:120]
    if missing:
        suggestions.append(
            f"Setelah kalimat '{last_sentence[:90]}', tambahkan komponen {', '.join(missing)} secara eksplisit (mis. apa hasil nyata/perubahan setelah tindakan Anda)."
        )
    if length_score < 4:
        suggestions.append(
            f"Perluas kalimat '{first_sentence[:90]}' dengan konteks masalah dan langkah teknis Anda agar durasi bicara mendekati 1–2 menit."
        )
    if not is_specific:
        suggestions.append(
            f"Ganti pernyataan umum pada '{first_sentence[:90]}' dengan menyebut stack/alat nyata dari profil Anda dan aksi konkret yang Anda kerjakan."
        )
    if not consistent:
        suggestions.append(
            f"Revisi klaim pada '{first_sentence[:90]}' agar konsisten dengan profil & materi 4.1a (gunakan bridge answer jujur tanpa mengarang pengalaman)."
        )
    if not suggestions:
        suggestions.append(
            f"Pertahankan alur ini dan tutup '{last_sentence[:90]}' dengan 1 kalimat pelajaran yang dipetik sesuai format skill 07."
        )

    return {
        "overall_score": overall_score,
        "weakest_aspect": weakest_aspect,
        "missing_star_parts": missing,
        "scores": {
            "star_structure": {
                "score": star_score,
                "present": present,
                "missing": missing,
                "comment": star_comment,
            },
            "length_pacing": {
                "score": length_score,
                "word_count": word_count,
                "estimated_seconds": est_seconds,
                "status": length_status,
                "comment": length_comment,
            },
            "specificity": {
                "score": spec_score,
                "is_specific": is_specific,
                "comment": spec_comment,
            },
            "consistency": {
                "score": consistency_score,
                "consistent": consistent,
                "referenced_star": referenced_star,
                "comment": " ".join(consistency_notes),
            },
        },
        "suggestions": suggestions,
        "summary": f"Skor {overall_score}/100. Fokus perbaikan utama: {ASPECT_LABELS[weakest_aspect]}.",
    }


def _load_llm_config(
    config_path: str | Path | None, owner_root: Path, user_id: str
) -> config_module.Config:
    try:
        cfg = config_module.load(config_path)
    except ConfigError:
        cfg = config_module.Config()
    if saas_db.get_user(owner_root, user_id) is not None:
        settings = saas_db.get_user_settings(owner_root, user_id)
        if settings.get("llm_base_url"):
            cfg.llm.base_url = str(settings["llm_base_url"])
        if settings.get("llm_model"):
            cfg.llm.model = str(settings["llm_model"])
    return cfg


def _build_llm_messages(
    *,
    question_item: dict[str, Any],
    answer_text: str,
    profile: dict[str, Any],
    prep_pack: dict[str, Any],
) -> list[dict[str, str]]:
    star_story = question_item.get("star_story")
    star_block = (
        json.dumps(star_story, ensure_ascii=False)
        if isinstance(star_story, dict)
        else "Tidak ada STAR story rujukan spesifik untuk pertanyaan ini."
    )
    system = (
        "Anda adalah pelatih wawancara kerja teknis berbasis Skill 07 Interview Prep. "
        "Nilai jawaban kandidat dengan jujur, konstruktif, dan ketat. "
        "ATURAN WAJIB: Jangan pernah mengarang pengalaman, metrik, proyek, atau fakta perusahaan "
        "yang tidak ada di profil kandidat, deskripsi lowongan, atau jawaban kandidat sendiri. "
        "Berikan saran perbaikan konkret dengan menunjuk kalimat spesifik dari jawaban kandidat. "
        "Balas HANYA dalam JSON valid sesuai skema: "
        '{"overall_score": 0-100, "weakest_aspect": "star_structure|length_pacing|specificity|consistency", '
        '"missing_star_parts": [...], '
        '"scores": {'
        '"star_structure": {"score": 1-5, "present": [...], "missing": [...], "comment": "..."}, '
        '"length_pacing": {"score": 1-5, "word_count": int, "estimated_seconds": int, "status": "...", "comment": "..."}, '
        '"specificity": {"score": 1-5, "is_specific": bool, "comment": "..."}, '
        '"consistency": {"score": 1-5, "consistent": bool, "referenced_star": "...", "comment": "..."}'
        '}, "suggestions": ["..."], "summary": "..."}'
    )
    user = (
        f"Lowongan: {prep_pack.get('company')} — {prep_pack.get('role')} (Tahap: {prep_pack.get('stage')})\n"
        f"Pertanyaan ({question_item.get('category_label')}): {question_item.get('question')}\n"
        f"Konteks pertanyaan: {question_item.get('reason')}\n"
        f"STAR rujukan 4.1a: {star_block}\n"
        f"Ringkasan profil kandidat: {json.dumps({'skills': profile.get('skills', []), 'experience': profile.get('experience', [])}, ensure_ascii=False)[:2500]}\n"
        f"Jawaban kandidat:\n{answer_text}"
    )
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": user},
    ]


def _merge_llm_and_baseline(
    raw_llm: dict[str, Any], baseline: dict[str, Any]
) -> dict[str, Any]:
    merged = json.loads(json.dumps(baseline))
    raw_scores = raw_llm.get("scores") if isinstance(raw_llm.get("scores"), dict) else {}
    for key in ("star_structure", "length_pacing", "specificity", "consistency"):
        if isinstance(raw_scores.get(key), dict):
            merged["scores"][key].update(raw_scores[key])
            # Clamp score to 1..5
            try:
                val = int(merged["scores"][key].get("score", 3))
            except (TypeError, ValueError):
                val = 3
            merged["scores"][key]["score"] = max(1, min(5, val))

    if isinstance(raw_llm.get("missing_star_parts"), list):
        merged["missing_star_parts"] = [str(x) for x in raw_llm["missing_star_parts"]]
        merged["scores"]["star_structure"]["missing"] = list(merged["missing_star_parts"])

    if isinstance(raw_llm.get("overall_score"), (int, float)):
        merged["overall_score"] = max(0, min(100, int(raw_llm["overall_score"])))
    else:
        total = sum(int(merged["scores"][k]["score"]) for k in merged["scores"])
        merged["overall_score"] = round((total / 20.0) * 100)

    if raw_llm.get("weakest_aspect") in ASPECT_LABELS:
        merged["weakest_aspect"] = str(raw_llm["weakest_aspect"])
    else:
        merged["weakest_aspect"] = min(
            merged["scores"], key=lambda k: int(merged["scores"][k]["score"])
        )

    if isinstance(raw_llm.get("suggestions"), list) and raw_llm["suggestions"]:
        merged["suggestions"] = [str(s).strip() for s in raw_llm["suggestions"] if str(s).strip()]

    if isinstance(raw_llm.get("summary"), str) and raw_llm["summary"].strip():
        merged["summary"] = raw_llm["summary"].strip()

    return merged


def evaluate_answer(
    *,
    owner_root: Path,
    tenant_root: Path,
    user_id: str,
    prep_pack: dict[str, Any],
    question_item: dict[str, Any],
    answer_text: str,
    config_path: str | Path | None = None,
    provider: Any | None = None,
) -> tuple[dict[str, Any], str, int]:
    """Evaluate a practice answer using jobsearch.provider.OpenAICompatibleProvider (+ offline rubric fallback)."""
    cleaned_answer = str(answer_text or "").strip()
    if not cleaned_answer:
        raise ValueError("Jawaban latihan tidak boleh kosong.")

    profile = (
        saas_db.get_profile(owner_root, user_id)
        if saas_db.get_user(owner_root, user_id) is not None
        else {}
    )
    baseline = _deterministic_rubric_feedback(
        question_item=question_item,
        answer_text=cleaned_answer,
        profile=profile,
        prep_pack=prep_pack,
    )

    cfg = _load_llm_config(config_path, owner_root, user_id)
    active_provider = provider
    if active_provider is None and cfg.api_key():
        active_provider = provider_module.OpenAICompatibleProvider(cfg)

    if active_provider is None:
        return baseline, "deterministic_offline", 0

    billing.enforce_llm_quota(owner_root, user_id)
    messages = _build_llm_messages(
        question_item=question_item,
        answer_text=cleaned_answer,
        profile=profile,
        prep_pack=prep_pack,
    )
    try:
        assistant_msg = active_provider.chat(messages)
    except JobSearchError:
        return baseline, "deterministic_fallback", 0

    content = str((assistant_msg or {}).get("content") or "").strip()
    if content.startswith("```"):
        content = re.sub(r"^```(?:json)?\s*|\s*```$", "", content, flags=re.S).strip()
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError:
        return baseline, "llm_unstructured_fallback", max(1, len(content) // 4)

    if not isinstance(parsed, dict):
        return baseline, "llm_unstructured_fallback", max(1, len(content) // 4)

    merged = _merge_llm_and_baseline(parsed, baseline)
    est_tokens = max(
        1,
        (sum(len(m["content"]) for m in messages) + len(content)) // 4,
    )
    return merged, "llm", est_tokens


def submit_practice_answer(
    owner_root: Path,
    tenant_root: Path,
    user_id: str,
    *,
    prep_key: str,
    question_id: str,
    answer_text: str,
    config_path: str | Path | None = None,
    provider: Any | None = None,
    mock_session_id: str = "",
) -> dict[str, Any]:
    """Evaluate and save a single answer practice attempt per question + job + user."""
    prep_pack = saas_db.get_interview_prep(owner_root, user_id, prep_key)
    if prep_pack is None:
        raise LookupError("Materi interview 4.1a tidak ditemukan untuk akun ini.")

    questions = extract_practice_questions(prep_pack)
    q_item = next((q for q in questions if q["question_id"] == question_id), None)
    if q_item is None:
        raise LookupError("Pertanyaan tidak ditemukan dalam materi 4.1a.")

    feedback, source, est_tokens = evaluate_answer(
        owner_root=owner_root,
        tenant_root=tenant_root,
        user_id=user_id,
        prep_pack=prep_pack,
        question_item=q_item,
        answer_text=answer_text,
        config_path=config_path,
        provider=provider,
    )

    attempt = saas_db.create_practice_attempt(
        owner_root,
        user_id,
        {
            "prep_key": prep_key,
            "question_id": q_item["question_id"],
            "question_category": q_item["category"],
            "question_text": q_item["question"],
            "mock_session_id": mock_session_id,
            "answer_text": str(answer_text).strip(),
            "overall_score": feedback["overall_score"],
            "weakest_aspect": feedback["weakest_aspect"],
            "feedback": feedback,
            "feedback_source": source,
        },
    )
    if est_tokens > 0 and saas_db.get_user(owner_root, user_id) is not None:
        billing.record_usage(owner_root, user_id, llm_tokens=est_tokens)
    return attempt


def start_mock_interview(
    owner_root: Path,
    user_id: str,
    *,
    prep_key: str,
    order_mode: str = "sequential",
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """Start a text-only mock interview session presenting all 4.1a questions one by one."""
    prep_pack = saas_db.get_interview_prep(owner_root, user_id, prep_key)
    if prep_pack is None:
        raise LookupError("Materi interview 4.1a tidak ditemukan untuk akun ini.")

    questions = extract_practice_questions(prep_pack)
    if not questions:
        raise ValueError("Materi interview tidak memiliki daftar pertanyaan.")

    mode = "random" if str(order_mode or "").strip().lower() == "random" else "sequential"
    order_items = [
        {
            "question_id": q["question_id"],
            "category": q["category"],
            "category_label": q["category_label"],
            "question": q["question"],
            "reason": q["reason"],
            "guidance": q.get("guidance", ""),
            "star_ref": q.get("star_ref", ""),
        }
        for q in questions
    ]
    if mode == "random":
        shuffler = rng or random.Random()
        shuffler.shuffle(order_items)

    return saas_db.create_interview_mock_session(
        owner_root,
        user_id,
        prep_key=prep_key,
        order_mode=mode,
        question_order=order_items,
    )


def summarize_mock_session(attempts: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute strongest/weakest questions and most common weak aspect across a mock session."""
    if not attempts:
        return {
            "total_questions": 0,
            "answered_count": 0,
            "average_score": 0,
            "strongest": None,
            "weakest": None,
            "needs_practice": [],
            "most_frequent_weak_aspect": None,
            "most_frequent_weak_aspect_label": "-",
            "most_missing_star_part": None,
            "per_question": [],
        }

    ordered_by_score = sorted(attempts, key=lambda a: int(a.get("overall_score") or 0), reverse=True)
    strongest = ordered_by_score[0]
    weakest = ordered_by_score[-1]
    avg = round(sum(int(a.get("overall_score") or 0) for a in attempts) / len(attempts))

    weak_counts: dict[str, int] = {}
    missing_star_counts: dict[str, int] = {}
    for item in attempts:
        aspect = str(item.get("weakest_aspect") or "").strip()
        if aspect:
            weak_counts[aspect] = weak_counts.get(aspect, 0) + 1
        fb = item.get("feedback") or {}
        for part in fb.get("missing_star_parts") or []:
            p_str = str(part).strip()
            if p_str:
                missing_star_counts[p_str] = missing_star_counts.get(p_str, 0) + 1

    top_weak_aspect = max(weak_counts, key=lambda k: weak_counts[k]) if weak_counts else None
    top_missing_star = (
        max(missing_star_counts, key=lambda k: missing_star_counts[k])
        if missing_star_counts
        else None
    )
    needs_practice = [
        {
            "question_id": a["question_id"],
            "question": a["question_text"],
            "overall_score": a["overall_score"],
            "weakest_aspect": a["weakest_aspect"],
            "weakest_aspect_label": ASPECT_LABELS.get(a["weakest_aspect"], a["weakest_aspect"]),
        }
        for a in attempts
        if int(a.get("overall_score") or 0) < 75 or a["question_id"] == weakest["question_id"]
    ]

    return {
        "total_questions": len(attempts),
        "answered_count": len(attempts),
        "average_score": avg,
        "strongest": {
            "question_id": strongest["question_id"],
            "question": strongest["question_text"],
            "overall_score": strongest["overall_score"],
        },
        "weakest": {
            "question_id": weakest["question_id"],
            "question": weakest["question_text"],
            "overall_score": weakest["overall_score"],
            "weakest_aspect": weakest["weakest_aspect"],
            "weakest_aspect_label": ASPECT_LABELS.get(
                weakest["weakest_aspect"], weakest["weakest_aspect"]
            ),
        },
        "needs_practice": needs_practice,
        "most_frequent_weak_aspect": top_weak_aspect,
        "most_frequent_weak_aspect_label": (
            ASPECT_LABELS.get(top_weak_aspect, top_weak_aspect) if top_weak_aspect else "-"
        ),
        "most_missing_star_part": top_missing_star,
        "per_question": [
            {
                "question_id": a["question_id"],
                "question": a["question_text"],
                "overall_score": a["overall_score"],
                "weakest_aspect": a["weakest_aspect"],
                "weakest_aspect_label": ASPECT_LABELS.get(
                    a["weakest_aspect"], a["weakest_aspect"]
                ),
                "missing_star_parts": (a.get("feedback") or {}).get("missing_star_parts") or [],
            }
            for a in attempts
        ],
    }


def submit_mock_answer(
    owner_root: Path,
    tenant_root: Path,
    user_id: str,
    *,
    session_id: str,
    answer_text: str,
    config_path: str | Path | None = None,
    provider: Any | None = None,
) -> dict[str, Any]:
    """Answer the current mock interview question, advance index, and finalize summary on completion."""
    session = saas_db.get_interview_mock_session(owner_root, user_id, session_id)
    if session is None:
        raise LookupError("Sesi mock interview tidak ditemukan untuk akun ini.")
    if session["status"] != "in_progress":
        raise ValueError("Sesi mock interview ini sudah selesai.")

    order = list(session.get("question_order") or [])
    idx = int(session.get("current_index") or 0)
    if idx >= len(order):
        raise ValueError("Seluruh pertanyaan mock interview sudah dijawab.")

    current_q = order[idx]
    attempt = submit_practice_answer(
        owner_root,
        tenant_root,
        user_id,
        prep_key=session["prep_key"],
        question_id=str(current_q["question_id"]),
        answer_text=answer_text,
        config_path=config_path,
        provider=provider,
        mock_session_id=session["id"],
    )

    next_index = idx + 1
    if next_index >= len(order):
        session_attempts = saas_db.list_practice_attempts(
            owner_root,
            user_id,
            session["prep_key"],
            mock_session_id=session["id"],
        )
        summary = summarize_mock_session(session_attempts)
        summary["total_questions"] = len(order)
        updated = saas_db.update_interview_mock_session(
            owner_root,
            user_id,
            session["id"],
            current_index=next_index,
            status="completed",
            summary=summary,
            completed_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
    else:
        updated = saas_db.update_interview_mock_session(
            owner_root,
            user_id,
            session["id"],
            current_index=next_index,
            status="in_progress",
            summary={},
            completed_at=None,
        )
    return {
        "session": updated,
        "attempt": attempt,
    }
