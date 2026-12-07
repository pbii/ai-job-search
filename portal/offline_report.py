"""Fase 4.5: Standalone offline HTML dashboard report per user.

Generates a single self-contained static HTML file from persisted portal data
(scraped jobs, applications/tracker pipeline, and optional Phase 4.1/4.2 data)
with inline CSS and zero external fonts, scripts, images, or URLs.
"""

from __future__ import annotations

import html
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from . import notion_sync, saas_db

OFFLINE_REPORT_CSP = (
    "default-src 'none'; "
    "style-src 'unsafe-inline'; "
    "base-uri 'none'; "
    "form-action 'none'; "
    "frame-ancestors 'none'"
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _esc(value: Any) -> str:
    return html.escape(str(value or ""), quote=True)


def _offline_source_label(raw: Any) -> str:
    text = " ".join(str(raw or "").split()).strip()
    if not text:
        return "portal"
    lowered = text.casefold()
    if lowered.startswith(("http://", "https://", "//")):
        parsed = urlparse(text if "://" in text else f"https:{text}")
        host = (parsed.hostname or "").strip().lower()
        return host or "web"
    return text


def collect_offline_report_data(owner_root: Path, user_id: str) -> dict[str, Any]:
    """Collect stored, user-scoped portal data only (no live fetches, no fabrication)."""
    uid = saas_db.validate_user_id(user_id)
    prof = saas_db.get_profile(owner_root, uid)
    user_rec = saas_db.get_user(owner_root, uid) or {}
    candidate_name = str(prof.get("name") or user_rec.get("name") or "").strip()
    scraped_jobs = saas_db.list_scraped_jobs(owner_root, uid)
    raw_apps = notion_sync.collect_portal_applications(owner_root, uid)

    applications: list[dict[str, str]] = []
    status_counts: Counter[str] = Counter()
    source_counts: Counter[str] = Counter()

    for app in raw_apps:
        mapped = notion_sync.map_application_to_notion_row(app)
        source_label = _offline_source_label(mapped["source"])
        status_label = mapped["status"] or "drafted"
        applications.append(
            {
                "company": mapped["company"],
                "role": mapped["role"],
                "status": status_label,
                "date": mapped["date"],
                "source": source_label,
            }
        )
        status_counts[status_label] += 1
        source_counts[source_label] += 1

    job_source_counts: Counter[str] = Counter()
    shortlisted_jobs = 0
    for job in scraped_jobs:
        if job.get("score_shortlisted"):
            shortlisted_jobs += 1
        src = (
            job.get("portal")
            or job.get("source")
            or job.get("url")
            or "scrape"
        )
        src_label = _offline_source_label(src)
        job_source_counts[src_label] += 1
        if not applications:
            source_counts[src_label] += 1

    # Phase 4.1 interview prep summary (only if present in DB for this user)
    preps_raw = saas_db.list_interview_preps(owner_root, uid)
    interview_preps: list[dict[str, Any]] = []
    for prep in preps_raw:
        q_block = prep.get("questions") or {}
        q_total = sum(
            len(q_block.get(cat) or [])
            for cat in ("technical", "behavioral", "company")
            if isinstance(q_block, dict)
        )
        interview_preps.append(
            {
                "company": str(prep.get("company") or ""),
                "role": str(prep.get("role") or ""),
                "stage": str(prep.get("stage") or "-"),
                "question_count": q_total,
                "star_count": len(prep.get("star_stories") or []),
                "reverse_count": len(prep.get("reverse_questions") or []),
                "updated_date": str(prep.get("updated_at") or "")[:10],
            }
        )

    # Phase 4.2 skill gap analysis summary (only if present in DB for this user)
    gaps_raw = saas_db.list_skill_gap_analyses(owner_root, uid)
    skill_gaps: list[dict[str, Any]] = []
    for gap in gaps_raw:
        summary = gap.get("summary") or {}
        skill_gaps.append(
            {
                "company": str(gap.get("company") or ""),
                "role": str(gap.get("role") or ""),
                "critical": int(summary.get("critical") or 0),
                "medium": int(summary.get("medium") or 0),
                "light": int(summary.get("light") or 0),
                "matched": int(summary.get("matched_count") or 0),
                "updated_date": str(gap.get("updated_at") or "")[:10],
            }
        )

    by_status = sorted(status_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    by_source = sorted(source_counts.items(), key=lambda kv: (-kv[1], kv[0]))

    return {
        "user_id": uid,
        "candidate_name": candidate_name,
        "generated_at": _utc_now(),
        "stats": {
            "total_applications": len(applications),
            "total_jobs": len(scraped_jobs),
            "shortlisted_jobs": shortlisted_jobs,
            "unique_statuses": len(by_status),
            "unique_sources": len(by_source),
            "by_status": by_status,
            "by_source": by_source,
            "jobs_by_source": sorted(
                job_source_counts.items(), key=lambda kv: (-kv[1], kv[0])
            ),
        },
        "applications": applications,
        "interview_preps": interview_preps,
        "skill_gaps": skill_gaps,
    }


_INLINE_CSS = """
:root {
  color-scheme: light;
  --bg: #f6f7f9;
  --card: #ffffff;
  --border: #dfe3ea;
  --text: #151b26;
  --muted: #5a6578;
  --accent: #1d4ed8;
  --accent-bg: #eff6ff;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  padding: 24px;
  font-family: system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  background: var(--bg);
  color: var(--text);
  line-height: 1.5;
}
.container { max-width: 1080px; margin: 0 auto; }
header {
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 20px 24px;
  margin-bottom: 20px;
}
h1 { margin: 0 0 6px; font-size: 1.5rem; }
h2 { margin: 0 0 12px; font-size: 1.15rem; }
.meta { color: var(--muted); font-size: 0.9rem; margin: 0; }
.stat-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 12px;
  margin-bottom: 20px;
}
.stat-card {
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 14px 16px;
}
.stat-label { display: block; color: var(--muted); font-size: 0.85rem; }
.stat-value { display: block; font-size: 1.6rem; font-weight: 700; margin-top: 4px; }
.grid-2 {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
  gap: 16px;
  margin-bottom: 20px;
}
.card {
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 18px 20px;
  margin-bottom: 20px;
}
table { width: 100%; border-collapse: collapse; font-size: 0.92rem; }
th, td {
  text-align: left;
  padding: 9px 10px;
  border-bottom: 1px solid var(--border);
  vertical-align: top;
}
th { color: var(--muted); font-weight: 600; font-size: 0.82rem; text-transform: uppercase; letter-spacing: 0.03em; }
.badge {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 0.8rem;
  font-weight: 600;
  background: var(--accent-bg);
  color: var(--accent);
}
.empty { color: var(--muted); font-style: italic; margin: 6px 0; }
footer { color: var(--muted); font-size: 0.82rem; text-align: center; margin-top: 24px; }
@media print {
  body { background: #ffffff; padding: 0; }
  .card, header, .stat-card { break-inside: avoid; }
}
""".strip()


def _render_kv_table(rows: list[tuple[str, int]], key_header: str, empty_msg: str) -> str:
    if not rows:
        return f'<p class="empty">{_esc(empty_msg)}</p>'
    body = "\n".join(
        f"<tr><td>{_esc(label)}</td><td><strong>{count}</strong></td></tr>"
        for label, count in rows
    )
    return (
        "<table>"
        f"<thead><tr><th>{_esc(key_header)}</th><th>Jumlah</th></tr></thead>"
        f"<tbody>{body}</tbody>"
        "</table>"
    )


def render_offline_report_html(report_data: dict[str, Any]) -> str:
    """Render standalone single-file HTML report with inline CSS and zero external URLs."""
    stats = report_data["stats"]
    apps = report_data["applications"]
    preps = report_data["interview_preps"]
    gaps = report_data["skill_gaps"]

    candidate_label = report_data.get("candidate_name") or report_data.get("user_id") or "Kandidat"

    if apps:
        app_rows_html = "\n".join(
            "<tr>"
            f"<td>{_esc(row['company'])}</td>"
            f"<td>{_esc(row['role'])}</td>"
            f"<td><span class=\"badge\">{_esc(row['status'])}</span></td>"
            f"<td>{_esc(row['date'] or '-')}</td>"
            f"<td>{_esc(row['source'])}</td>"
            "</tr>"
            for row in apps
        )
        apps_section_body = (
            "<table>"
            "<thead><tr><th>Perusahaan</th><th>Posisi</th><th>Status</th><th>Tanggal</th><th>Sumber</th></tr></thead>"
            f"<tbody>{app_rows_html}</tbody>"
            "</table>"
        )
    else:
        apps_section_body = '<p class="empty">Belum ada data lamaran yang tersimpan.</p>'

    optional_sections: list[str] = []
    if preps:
        prep_rows = "\n".join(
            "<tr>"
            f"<td>{_esc(p['company'])}</td>"
            f"<td>{_esc(p['role'])}</td>"
            f"<td>{_esc(p['stage'])}</td>"
            f"<td>{int(p['question_count'])}</td>"
            f"<td>{int(p['star_count'])}</td>"
            f"<td>{int(p['reverse_count'])}</td>"
            f"<td>{_esc(p['updated_date'] or '-')}</td>"
            "</tr>"
            for p in preps
        )
        optional_sections.append(
            "<section class=\"card\" id=\"interview-prep-summary\">"
            "<h2>Ringkasan Materi Interview (Fase 4.1)</h2>"
            "<table>"
            "<thead><tr><th>Perusahaan</th><th>Posisi</th><th>Tahap</th><th>Pertanyaan</th><th>Cerita STAR</th><th>Pertanyaan Balik</th><th>Diperbarui</th></tr></thead>"
            f"<tbody>{prep_rows}</tbody>"
            "</table>"
            "</section>"
        )

    if gaps:
        gap_rows = "\n".join(
            "<tr>"
            f"<td>{_esc(g['company'])}</td>"
            f"<td>{_esc(g['role'])}</td>"
            f"<td>{int(g['critical'])}</td>"
            f"<td>{int(g['medium'])}</td>"
            f"<td>{int(g['light'])}</td>"
            f"<td>{int(g['matched'])}</td>"
            f"<td>{_esc(g['updated_date'] or '-')}</td>"
            "</tr>"
            for g in gaps
        )
        optional_sections.append(
            "<section class=\"card\" id=\"skill-gap-summary\">"
            "<h2>Ringkasan Analisis Celah Skill (Fase 4.2)</h2>"
            "<table>"
            "<thead><tr><th>Perusahaan</th><th>Posisi</th><th>Kritis</th><th>Sedang</th><th>Ringan</th><th>Cocok</th><th>Diperbarui</th></tr></thead>"
            f"<tbody>{gap_rows}</tbody>"
            "</table>"
            "</section>"
        )

    return f"""<!DOCTYPE html>
<html lang="id">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Laporan Dashboard Offline — {_esc(candidate_label)}</title>
  <style>{_INLINE_CSS}</style>
</head>
<body>
  <main class="container">
    <header>
      <h1>Laporan Dashboard Lamaran (Offline)</h1>
      <p class="meta">Akun: <strong>{_esc(candidate_label)}</strong> · Dibuat pada: {_esc(report_data['generated_at'])} · Dokumen mandiri tanpa resource eksternal</p>
    </header>

    <section class="stat-grid" aria-label="Ringkasan statistik">
      <article class="stat-card">
        <span class="stat-label">Total lamaran</span>
        <strong class="stat-value">{int(stats['total_applications'])}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">Lowongan tersimpan</span>
        <strong class="stat-value">{int(stats['total_jobs'])}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">Shortlist</span>
        <strong class="stat-value">{int(stats['shortlisted_jobs'])}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">Variasi status</span>
        <strong class="stat-value">{int(stats['unique_statuses'])}</strong>
      </article>
      <article class="stat-card">
        <span class="stat-label">Variasi sumber</span>
        <strong class="stat-value">{int(stats['unique_sources'])}</strong>
      </article>
    </section>

    <section class="grid-2">
      <article class="card">
        <h2>Statistik Per Status</h2>
        {_render_kv_table(stats['by_status'], 'Status Pipeline', 'Belum ada status lamaran tersimpan.')}
      </article>
      <article class="card">
        <h2>Statistik Per Sumber</h2>
        {_render_kv_table(stats['by_source'], 'Sumber', 'Belum ada sumber lamaran tersimpan.')}
      </article>
    </section>

    <section class="card" id="applications-table">
      <h2>Daftar Lamaran</h2>
      {apps_section_body}
    </section>

    {"".join(optional_sections)}

    <footer>Laporan HTML statis offline — dihasilkan on demand dari data tersimpan milik pengguna.</footer>
  </main>
</body>
</html>
"""


def generate_offline_report_html(owner_root: Path, user_id: str) -> tuple[str, dict[str, Any]]:
    """Build complete offline HTML dashboard report and metadata for *user_id*."""
    data = collect_offline_report_data(owner_root, user_id)
    return render_offline_report_html(data), data
