"""Multi-user SQLite store and per-tenant data isolation for the SaaS portal.

All tenant-owned tables carry a ``user_id`` column referencing ``users(id)``
with ``ON DELETE CASCADE``. Queries are strictly scoped by ``user_id`` so one
user can never read or mutate another user's profile, search criteria, scraped
jobs, applications, documents, notifications, Gmail proposals, extension tokens,
settings, or job logs.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from . import profile_parser

OWNER_USER_ID = "user-1"
DEFAULT_OWNER_EMAIL = "owner@local.invalid"
DEFAULT_OWNER_NAME = "Administrator"
DB_RELATIVE_PATH = Path("job_scraper") / "saas.db"

SCRYPT_N = 2**14
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 64

_EMAIL_RE = re.compile(r"^[^@\s\r\n]+@[^@\s\r\n]+\.[^@\s\r\n]+$")
_USER_ID_RE = re.compile(r"^user-(?:1|[0-9a-f]{16})$")

_LOCK = threading.RLock()

DEFAULT_CRITERIA_PRESET: dict[str, Any] = {
    "preset_name": "Remote ASEAN (junior/mid)",
    "roles": ["Backend Engineer", "Software Engineer", "Full-Stack Developer"],
    "skills": ["Python", "Java", "Node.js", "PostgreSQL", "Docker"],
    "locations": [
        "Indonesia",
        "Singapore",
        "Malaysia",
        "Thailand",
        "Vietnam",
        "Philippines",
        "ASEAN",
        "Remote APAC",
        "Worldwide",
    ],
    "remote_only": True,
    "min_salary": "",
    "experience_level": "junior/mid",
    "employment_type": "full-time",
    "fresh_days": 14,
}

EMPTY_CRITERIA: dict[str, Any] = {
    "preset_name": "",
    "roles": [],
    "skills": [],
    "locations": [],
    "remote_only": False,
    "min_salary": "",
    "experience_level": "",
    "employment_type": "",
    "fresh_days": 14,
}

CRITERIA_PRESETS: dict[str, dict[str, Any]] = {
    "remote_asean_junior_mid": dict(DEFAULT_CRITERIA_PRESET),
}

VALID_EXPERIENCE_LEVELS = ("junior", "mid", "junior/mid", "senior")
VALID_EMPLOYMENT_TYPES = ("full-time", "contract", "both")


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def db_path(root: Path) -> Path:
    return Path(root) / DB_RELATIVE_PATH


def validate_user_id(user_id: str) -> str:
    cleaned = str(user_id or "").strip()
    if not _USER_ID_RE.fullmatch(cleaned):
        raise ValueError("user_id tidak valid.")
    return cleaned


def normalize_email(email: str) -> str:
    return " ".join(str(email or "").split()).strip().lower()


def validate_email(email: str) -> str:
    cleaned = normalize_email(email)
    if not cleaned or len(cleaned) > 254 or not _EMAIL_RE.fullmatch(cleaned):
        raise ValueError("Format email tidak valid.")
    return cleaned


def hash_password_scrypt(password: str, salt: bytes | None = None) -> str:
    if not isinstance(password, str) or not password.strip():
        raise ValueError("Password tidak boleh kosong.")
    salt_bytes = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt_bytes,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
    )
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt_bytes.hex()}${digest.hex()}"


def verify_password_scrypt(password: str, stored_hash: str) -> bool:
    if not isinstance(password, str) or not isinstance(stored_hash, str):
        return False
    parts = stored_hash.split("$")
    if len(parts) != 6 or parts[0] != "scrypt":
        return False
    try:
        n_val = int(parts[1])
        r_val = int(parts[2])
        p_val = int(parts[3])
        salt = bytes.fromhex(parts[4])
        expected = bytes.fromhex(parts[5])
    except ValueError:
        return False
    try:
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n_val,
            r=r_val,
            p=p_val,
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


@contextmanager
def _connect(root: Path) -> Iterator[sqlite3.Connection]:
    path = db_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK:
        conn = sqlite3.connect(str(path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA foreign_keys = ON")
            _ensure_schema(conn)
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
        if os.name != "nt" and path.exists():
            try:
                os.chmod(path, 0o600)
            except OSError:
                pass


def _ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY,
            email TEXT NOT NULL UNIQUE COLLATE NOCASE,
            name TEXT NOT NULL DEFAULT '',
            password_hash TEXT NOT NULL,
            is_owner INTEGER NOT NULL DEFAULT 0,
            email_verified INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS profiles (
            user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            version INTEGER NOT NULL DEFAULT 1,
            name TEXT NOT NULL DEFAULT '',
            email TEXT NOT NULL DEFAULT '',
            phone TEXT NOT NULL DEFAULT '',
            location TEXT NOT NULL DEFAULT '',
            summary TEXT NOT NULL DEFAULT '',
            experience_json TEXT NOT NULL DEFAULT '[]',
            education_json TEXT NOT NULL DEFAULT '[]',
            skills_json TEXT NOT NULL DEFAULT '[]',
            languages_json TEXT NOT NULL DEFAULT '[]',
            salary_expectation TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT '',
            constraints TEXT NOT NULL DEFAULT '',
            github_url TEXT NOT NULL DEFAULT '',
            extra_urls_json TEXT NOT NULL DEFAULT '[]',
            expanded_sections_json TEXT NOT NULL DEFAULT '{}',
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS search_criteria (
            user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            preset_name TEXT NOT NULL DEFAULT '',
            roles_json TEXT NOT NULL DEFAULT '[]',
            skills_json TEXT NOT NULL DEFAULT '[]',
            locations_json TEXT NOT NULL DEFAULT '[]',
            remote_only INTEGER NOT NULL DEFAULT 0,
            min_salary TEXT NOT NULL DEFAULT '',
            experience_level TEXT NOT NULL DEFAULT '',
            employment_type TEXT NOT NULL DEFAULT '',
            fresh_days INTEGER NOT NULL DEFAULT 14,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS scraped_jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            job_key TEXT NOT NULL,
            url TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL DEFAULT '',
            company TEXT NOT NULL DEFAULT '',
            location TEXT NOT NULL DEFAULT '',
            posted_date TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'new',
            rank_score REAL,
            rank_verdict TEXT NOT NULL DEFAULT '',
            score_shortlisted INTEGER NOT NULL DEFAULT 0,
            score_weights_json TEXT NOT NULL DEFAULT '{}',
            score_reasons_json TEXT NOT NULL DEFAULT '{}',
            guard TEXT NOT NULL DEFAULT '',
            payload_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(user_id, job_key)
        );
        CREATE INDEX IF NOT EXISTS idx_scraped_jobs_user ON scraped_jobs(user_id);

        CREATE TABLE IF NOT EXISTS applications (
            id TEXT NOT NULL,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            company TEXT NOT NULL,
            role TEXT NOT NULL,
            url TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'drafted',
            tracker_status TEXT NOT NULL DEFAULT '',
            cv_file TEXT NOT NULL DEFAULT '',
            cover_letter_file TEXT NOT NULL DEFAULT '',
            fit_rating TEXT,
            tailoring_decisions_json TEXT NOT NULL DEFAULT '[]',
            revision_note TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            approved_at TEXT,
            applied_at TEXT,
            skipped_at TEXT,
            queued_for_quota INTEGER NOT NULL DEFAULT 0,
            quota_reason TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (user_id, id)
        );
        CREATE INDEX IF NOT EXISTS idx_applications_user ON applications(user_id);

        CREATE TABLE IF NOT EXISTS documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            app_id TEXT NOT NULL DEFAULT '',
            doc_type TEXT NOT NULL,
            file_path TEXT NOT NULL,
            profile_version INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            UNIQUE(user_id, file_path)
        );
        CREATE INDEX IF NOT EXISTS idx_documents_user ON documents(user_id);

        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            event_key TEXT NOT NULL,
            toggle_name TEXT NOT NULL DEFAULT '',
            recipient_email TEXT NOT NULL DEFAULT '',
            subject TEXT NOT NULL DEFAULT '',
            sent_at TEXT NOT NULL,
            UNIQUE(user_id, event_key)
        );
        CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id);

        CREATE TABLE IF NOT EXISTS gmail_proposals (
            id TEXT NOT NULL,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            message_id TEXT NOT NULL DEFAULT '',
            company TEXT NOT NULL,
            role TEXT NOT NULL,
            signal TEXT NOT NULL DEFAULT '',
            stage TEXT NOT NULL DEFAULT '',
            current_status TEXT NOT NULL DEFAULT '',
            proposed_status TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            payload_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (user_id, id)
        );
        CREATE INDEX IF NOT EXISTS idx_gmail_proposals_user ON gmail_proposals(user_id);

        CREATE TABLE IF NOT EXISTS extension_tokens (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            label TEXT NOT NULL,
            prefix TEXT NOT NULL,
            salt TEXT NOT NULL,
            hash TEXT NOT NULL,
            created_at TEXT NOT NULL,
            last_used_at TEXT,
            revoked_at TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_extension_tokens_user ON extension_tokens(user_id);

        CREATE TABLE IF NOT EXISTS user_settings (
            user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            llm_base_url TEXT NOT NULL DEFAULT '',
            llm_model TEXT NOT NULL DEFAULT '',
            search_provider TEXT NOT NULL DEFAULT '',
            scrape_interval_hours INTEGER NOT NULL DEFAULT 3,
            gmail_sync_enabled INTEGER NOT NULL DEFAULT 0,
            gmail_sync_interval_hours INTEGER NOT NULL DEFAULT 6,
            notify_recipient_email TEXT NOT NULL DEFAULT '',
            notify_new_jobs INTEGER NOT NULL DEFAULT 0,
            notify_draft_ready INTEGER NOT NULL DEFAULT 0,
            notify_scrape_error INTEGER NOT NULL DEFAULT 0,
            notify_gmail_proposals INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS jobs_log (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            status TEXT NOT NULL,
            job_key TEXT NOT NULL DEFAULT '',
            job_url TEXT NOT NULL DEFAULT '',
            started_at TEXT,
            finished_at TEXT,
            duration_ms INTEGER,
            last_message TEXT NOT NULL DEFAULT '',
            log_json TEXT NOT NULL DEFAULT '[]',
            result_json TEXT,
            created_at TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_jobs_log_user ON jobs_log(user_id);

        CREATE TABLE IF NOT EXISTS subscriptions (
            user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            plan_id TEXT NOT NULL DEFAULT 'pro',
            status TEXT NOT NULL DEFAULT 'trialing',
            trial_started_at TEXT,
            trial_ends_at TEXT,
            current_period_start TEXT NOT NULL,
            current_period_end TEXT NOT NULL,
            pending_plan_id TEXT,
            cancel_at_period_end INTEGER NOT NULL DEFAULT 0,
            gateway_provider TEXT NOT NULL DEFAULT 'dummy',
            external_subscription_id TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS usage_monthly (
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            period_month TEXT NOT NULL,
            applications_sent INTEGER NOT NULL DEFAULT 0,
            llm_tokens INTEGER NOT NULL DEFAULT 0,
            serp_queries INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (user_id, period_month)
        );
        CREATE INDEX IF NOT EXISTS idx_usage_monthly_user ON usage_monthly(user_id);

        CREATE TABLE IF NOT EXISTS invoices (
            id TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            plan_id TEXT NOT NULL,
            plan_name TEXT NOT NULL,
            amount_idr INTEGER NOT NULL DEFAULT 0,
            currency TEXT NOT NULL DEFAULT 'IDR',
            status TEXT NOT NULL DEFAULT 'paid',
            action TEXT NOT NULL DEFAULT 'upgrade',
            gateway_provider TEXT NOT NULL DEFAULT 'dummy',
            gateway_reference TEXT NOT NULL DEFAULT '',
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_invoices_user ON invoices(user_id);

        CREATE TABLE IF NOT EXISTS interview_preps (
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            prep_key TEXT NOT NULL,
            app_id TEXT NOT NULL DEFAULT '',
            company TEXT NOT NULL,
            role TEXT NOT NULL,
            url TEXT NOT NULL DEFAULT '',
            stage TEXT NOT NULL DEFAULT 'general',
            interview_date TEXT NOT NULL DEFAULT '',
            interview_format TEXT NOT NULL DEFAULT '',
            interviewers TEXT NOT NULL DEFAULT '',
            posting_hash TEXT NOT NULL DEFAULT '',
            prep_file TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            payload_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (user_id, prep_key)
        );
        CREATE INDEX IF NOT EXISTS idx_interview_preps_user ON interview_preps(user_id);

        CREATE TABLE IF NOT EXISTS interview_practice_attempts (
            id TEXT NOT NULL,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            prep_key TEXT NOT NULL,
            question_id TEXT NOT NULL,
            question_category TEXT NOT NULL DEFAULT '',
            question_text TEXT NOT NULL,
            mock_session_id TEXT NOT NULL DEFAULT '',
            answer_text TEXT NOT NULL,
            overall_score INTEGER NOT NULL DEFAULT 0,
            weakest_aspect TEXT NOT NULL DEFAULT '',
            feedback_json TEXT NOT NULL DEFAULT '{}',
            feedback_source TEXT NOT NULL DEFAULT 'llm',
            is_best INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            PRIMARY KEY (user_id, id)
        );
        CREATE INDEX IF NOT EXISTS idx_practice_attempts_user_prep
            ON interview_practice_attempts(user_id, prep_key, question_id);

        CREATE TABLE IF NOT EXISTS interview_mock_sessions (
            id TEXT NOT NULL,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            prep_key TEXT NOT NULL,
            order_mode TEXT NOT NULL DEFAULT 'sequential',
            question_order_json TEXT NOT NULL DEFAULT '[]',
            current_index INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'in_progress',
            summary_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            completed_at TEXT,
            PRIMARY KEY (user_id, id)
        );
        CREATE INDEX IF NOT EXISTS idx_mock_sessions_user
            ON interview_mock_sessions(user_id, prep_key);

        CREATE TABLE IF NOT EXISTS skill_gap_analyses (
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            gap_key TEXT NOT NULL,
            app_id TEXT NOT NULL DEFAULT '',
            company TEXT NOT NULL,
            role TEXT NOT NULL,
            url TEXT NOT NULL DEFAULT '',
            posting_hash TEXT NOT NULL DEFAULT '',
            profile_version INTEGER NOT NULL DEFAULT 1,
            analysis_source TEXT NOT NULL DEFAULT 'llm',
            summary_json TEXT NOT NULL DEFAULT '{}',
            gaps_json TEXT NOT NULL DEFAULT '[]',
            matched_skills_json TEXT NOT NULL DEFAULT '[]',
            payload_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (user_id, gap_key)
        );
        CREATE INDEX IF NOT EXISTS idx_skill_gaps_user
            ON skill_gap_analyses(user_id);

        CREATE TABLE IF NOT EXISTS skill_gap_learning_plans (
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            gap_key TEXT NOT NULL,
            plan_source TEXT NOT NULL DEFAULT 'llm',
            items_json TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (user_id, gap_key)
        );
        CREATE INDEX IF NOT EXISTS idx_learning_plans_user
            ON skill_gap_learning_plans(user_id);

        CREATE TABLE IF NOT EXISTS skill_gap_progress (
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            gap_key TEXT NOT NULL,
            skill_key TEXT NOT NULL,
            skill_name TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'belum_mulai',
            updated_at TEXT NOT NULL,
            PRIMARY KEY (user_id, gap_key, skill_key)
        );
        CREATE INDEX IF NOT EXISTS idx_gap_progress_user
            ON skill_gap_progress(user_id, gap_key);

        CREATE TABLE IF NOT EXISTS profile_expansions (
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            id TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending_review',
            sources_json TEXT NOT NULL DEFAULT '[]',
            skipped_sources_json TEXT NOT NULL DEFAULT '[]',
            competency_map_json TEXT NOT NULL DEFAULT '[]',
            summary_report_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (user_id, id)
        );
        CREATE INDEX IF NOT EXISTS idx_profile_expansions_user
            ON profile_expansions(user_id, updated_at DESC);

        CREATE TABLE IF NOT EXISTS notion_connections (
            user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            provider_mode TEXT NOT NULL DEFAULT 'dummy',
            status TEXT NOT NULL DEFAULT 'disconnected',
            is_dummy INTEGER NOT NULL DEFAULT 1,
            token_placeholder TEXT NOT NULL DEFAULT 'DUMMY',
            database_id TEXT NOT NULL DEFAULT 'DUMMY',
            workspace_name TEXT NOT NULL DEFAULT '',
            databases_json TEXT NOT NULL DEFAULT '[]',
            last_sync_at TEXT,
            last_sync_count INTEGER NOT NULL DEFAULT 0,
            last_sync_status TEXT NOT NULL DEFAULT 'never',
            last_sync_error TEXT NOT NULL DEFAULT '',
            synced_rows_json TEXT NOT NULL DEFAULT '[]',
            connected_at TEXT,
            disconnected_at TEXT,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS oauth_accounts (
            provider TEXT NOT NULL,
            provider_user_id TEXT NOT NULL,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            email TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (provider, provider_user_id)
        );
        CREATE INDEX IF NOT EXISTS idx_oauth_accounts_user
            ON oauth_accounts(user_id);

        CREATE TABLE IF NOT EXISTS password_reset_tokens (
            token_hash TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            expires_at TEXT NOT NULL,
            used_at TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_password_reset_user
            ON password_reset_tokens(user_id);
        """
    )
    user_cols = {
        str(row["name"])
        for row in conn.execute("PRAGMA table_info(users)").fetchall()
    }
    if "email_verified" not in user_cols:
        conn.execute(
            "ALTER TABLE users ADD COLUMN email_verified INTEGER NOT NULL DEFAULT 0"
        )
        conn.execute("UPDATE users SET email_verified = 1 WHERE is_owner = 1")
    app_cols = {
        str(row["name"])
        for row in conn.execute("PRAGMA table_info(applications)").fetchall()
    }
    if "queued_for_quota" not in app_cols:
        conn.execute(
            "ALTER TABLE applications ADD COLUMN queued_for_quota INTEGER NOT NULL DEFAULT 0"
        )
    if "quota_reason" not in app_cols:
        conn.execute(
            "ALTER TABLE applications ADD COLUMN quota_reason TEXT NOT NULL DEFAULT ''"
        )
    profile_cols = {
        str(row["name"])
        for row in conn.execute("PRAGMA table_info(profiles)").fetchall()
    }
    if "github_url" not in profile_cols:
        conn.execute(
            "ALTER TABLE profiles ADD COLUMN github_url TEXT NOT NULL DEFAULT ''"
        )
    if "extra_urls_json" not in profile_cols:
        conn.execute(
            "ALTER TABLE profiles ADD COLUMN extra_urls_json TEXT NOT NULL DEFAULT '[]'"
        )
    if "expanded_sections_json" not in profile_cols:
        conn.execute(
            "ALTER TABLE profiles ADD COLUMN expanded_sections_json TEXT NOT NULL DEFAULT '{}'"
        )
    notion_cols = {
        str(row["name"])
        for row in conn.execute("PRAGMA table_info(notion_connections)").fetchall()
    }
    if "last_sync_at" not in notion_cols:
        conn.execute("ALTER TABLE notion_connections ADD COLUMN last_sync_at TEXT")
    if "last_sync_count" not in notion_cols:
        conn.execute(
            "ALTER TABLE notion_connections ADD COLUMN last_sync_count INTEGER NOT NULL DEFAULT 0"
        )
    if "last_sync_status" not in notion_cols:
        conn.execute(
            "ALTER TABLE notion_connections ADD COLUMN last_sync_status TEXT NOT NULL DEFAULT 'never'"
        )
    if "last_sync_error" not in notion_cols:
        conn.execute(
            "ALTER TABLE notion_connections ADD COLUMN last_sync_error TEXT NOT NULL DEFAULT ''"
        )
    if "synced_rows_json" not in notion_cols:
        conn.execute(
            "ALTER TABLE notion_connections ADD COLUMN synced_rows_json TEXT NOT NULL DEFAULT '[]'"
        )
    interview_cols = {
        str(row["name"])
        for row in conn.execute("PRAGMA table_info(interview_preps)").fetchall()
    }
    if "notes" not in interview_cols:
        conn.execute(
            "ALTER TABLE interview_preps ADD COLUMN notes TEXT NOT NULL DEFAULT ''"
        )
    jobs_cols = {
        str(row["name"])
        for row in conn.execute("PRAGMA table_info(jobs_log)").fetchall()
    }
    if "job_key" not in jobs_cols:
        conn.execute("ALTER TABLE jobs_log ADD COLUMN job_key TEXT NOT NULL DEFAULT ''")
    if "job_url" not in jobs_cols:
        conn.execute("ALTER TABLE jobs_log ADD COLUMN job_url TEXT NOT NULL DEFAULT ''")
    if "duration_ms" not in jobs_cols:
        conn.execute("ALTER TABLE jobs_log ADD COLUMN duration_ms INTEGER")
    if "last_message" not in jobs_cols:
        conn.execute("ALTER TABLE jobs_log ADD COLUMN last_message TEXT NOT NULL DEFAULT ''")
    if "created_at" not in jobs_cols:
        conn.execute("ALTER TABLE jobs_log ADD COLUMN created_at TEXT NOT NULL DEFAULT ''")
    if "updated_at" not in jobs_cols:
        conn.execute("ALTER TABLE jobs_log ADD COLUMN updated_at TEXT NOT NULL DEFAULT ''")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_jobs_log_user_created ON jobs_log(user_id, created_at DESC)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_jobs_log_user_key ON jobs_log(user_id, job_key)"
    )


def _json_loads(raw: Any, default: Any) -> Any:
    if not isinstance(raw, str) or not raw:
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return default


def _row_to_user(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "id": str(row["id"]),
        "email": str(row["email"]),
        "name": str(row["name"]),
        "is_owner": bool(row["is_owner"]),
        "email_verified": bool(row["email_verified"]),
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
    }


def _extract_email_from_markdown(root: Path) -> str:
    for rel in (profile_parser.PRIMARY_PROFILE_REL, profile_parser.FALLBACK_PROFILE_REL):
        path = root / rel
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        match = re.search(r"\*\*Email:\*\*\s*(\S+)", text)
        if match:
            candidate = match.group(1).strip()
            if "[" not in candidate and _EMAIL_RE.fullmatch(candidate):
                return candidate
    return ""


def _extract_summary_from_markdown(root: Path) -> str:
    claude = root / "CLAUDE.md"
    if claude.is_file():
        try:
            text = claude.read_text(encoding="utf-8")
        except OSError:
            text = ""
        match = re.search(r"\*\*LinkedIn headline:\*\*\s*\"?([^\n\"]+)\"?", text)
        if match:
            val = match.group(1).strip()
            if "[" not in val:
                return val
    return ""


def _profile_seed_from_repo(root: Path) -> dict[str, Any]:
    parsed = profile_parser.parse_candidate_profile(root)
    identity = parsed.get("identity") if isinstance(parsed.get("identity"), dict) else {}
    email = str(identity.get("email") or "").strip() or _extract_email_from_markdown(root)
    skills_obj = parsed.get("skills") if isinstance(parsed.get("skills"), dict) else {}
    skills_list = [str(item) for item in (skills_obj.get("all") or []) if str(item).strip()]
    return {
        "name": str(identity.get("name") or ""),
        "email": email,
        "phone": str(identity.get("phone") or ""),
        "location": str(identity.get("location") or ""),
        "summary": _extract_summary_from_markdown(root),
        "experience": list(parsed.get("experience") or []),
        "education": list(parsed.get("education") or []),
        "skills": skills_list,
        "languages": list(parsed.get("languages") or []),
        "salary_expectation": str(identity.get("salary_expectation") or ""),
        "status": str(identity.get("status") or ""),
        "constraints": str(identity.get("constraints") or ""),
    }


def _insert_empty_criteria(conn: sqlite3.Connection, user_id: str, now: str) -> None:
    empty = EMPTY_CRITERIA
    conn.execute(
        """
        INSERT OR IGNORE INTO search_criteria (
            user_id, preset_name, roles_json, skills_json, locations_json,
            remote_only, min_salary, experience_level, employment_type,
            fresh_days, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            empty["preset_name"],
            json.dumps(empty["roles"], ensure_ascii=False),
            json.dumps(empty["skills"], ensure_ascii=False),
            json.dumps(empty["locations"], ensure_ascii=False),
            1 if empty["remote_only"] else 0,
            empty["min_salary"],
            empty["experience_level"],
            empty["employment_type"],
            int(empty["fresh_days"]),
            now,
        ),
    )


def _insert_default_criteria(conn: sqlite3.Connection, user_id: str, now: str) -> None:
    preset = DEFAULT_CRITERIA_PRESET
    conn.execute(
        """
        INSERT OR IGNORE INTO search_criteria (
            user_id, preset_name, roles_json, skills_json, locations_json,
            remote_only, min_salary, experience_level, employment_type,
            fresh_days, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            preset["preset_name"],
            json.dumps(preset["roles"], ensure_ascii=False),
            json.dumps(preset["skills"], ensure_ascii=False),
            json.dumps(preset["locations"], ensure_ascii=False),
            1 if preset["remote_only"] else 0,
            preset["min_salary"],
            preset["experience_level"],
            preset["employment_type"],
            int(preset["fresh_days"]),
            now,
        ),
    )


def _insert_default_settings(conn: sqlite3.Connection, user_id: str, now: str) -> None:
    conn.execute(
        """
        INSERT OR IGNORE INTO user_settings (user_id, updated_at)
        VALUES (?, ?)
        """,
        (user_id, now),
    )


def _insert_default_trial_subscription(
    conn: sqlite3.Connection,
    user_id: str,
    now: str,
    *,
    trial_days: int = 7,
) -> None:
    existing = conn.execute(
        "SELECT user_id FROM subscriptions WHERE user_id = ?", (user_id,)
    ).fetchone()
    if existing is not None:
        return
    start_dt = datetime.fromisoformat(now.replace("Z", "+00:00"))
    end_dt = start_dt + timedelta(days=max(1, int(trial_days)))
    end_iso = end_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    conn.execute(
        """
        INSERT INTO subscriptions (
            user_id, plan_id, status, trial_started_at, trial_ends_at,
            current_period_start, current_period_end, pending_plan_id,
            cancel_at_period_end, gateway_provider, external_subscription_id, updated_at
        ) VALUES (?, 'pro', 'trialing', ?, ?, ?, ?, NULL, 0, 'dummy', '', ?)
        """,
        (user_id, now, end_iso, now, end_iso, now),
    )
    inv_id = f"inv-trial-{secrets.token_hex(5)}"
    conn.execute(
        """
        INSERT INTO invoices (
            id, user_id, plan_id, plan_name, amount_idr, currency,
            status, action, gateway_provider, gateway_reference,
            period_start, period_end, created_at
        ) VALUES (?, ?, 'pro', 'Pro (Trial 7 hari)', 0, 'IDR', 'paid', 'trial_start', 'dummy', 'trial_no_card', ?, ?, ?)
        """,
        (inv_id, user_id, now, end_iso, now),
    )


def ensure_owner(
    root: Path,
    *,
    password: str,
    email: str | None = None,
    name: str | None = None,
) -> dict[str, Any]:
    """Ensure User #1 (the existing single-user owner) exists and owns legacy data."""
    owner_email = (
        normalize_email(email or os.environ.get("JOBSEARCH_PORTAL_OWNER_EMAIL") or DEFAULT_OWNER_EMAIL)
        or DEFAULT_OWNER_EMAIL
    )
    owner_name = (name or "").strip()
    now = _utc_now()
    pwd_hash = hash_password_scrypt(password)
    seed = _profile_seed_from_repo(root)
    if not owner_name:
        owner_name = seed["name"] or DEFAULT_OWNER_NAME

    with _connect(root) as conn:
        existing = conn.execute(
            "SELECT * FROM users WHERE id = ?", (OWNER_USER_ID,)
        ).fetchone()
        if existing is None:
            conn.execute(
                """
                INSERT INTO users (id, email, name, password_hash, is_owner, email_verified, created_at, updated_at)
                VALUES (?, ?, ?, ?, 1, 1, ?, ?)
                """,
                (OWNER_USER_ID, owner_email, owner_name, pwd_hash, now, now),
            )
        else:
            conn.execute(
                """
                UPDATE users
                SET password_hash = ?, email_verified = 1, updated_at = ?
                WHERE id = ?
                """,
                (pwd_hash, now, OWNER_USER_ID),
            )

        prof = conn.execute(
            "SELECT user_id FROM profiles WHERE user_id = ?", (OWNER_USER_ID,)
        ).fetchone()
        if prof is None:
            conn.execute(
                """
                INSERT INTO profiles (
                    user_id, version, name, email, phone, location, summary,
                    experience_json, education_json, skills_json, languages_json,
                    salary_expectation, status, constraints, updated_at
                ) VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    OWNER_USER_ID,
                    seed["name"],
                    seed["email"],
                    seed["phone"],
                    seed["location"],
                    seed["summary"],
                    json.dumps(seed["experience"], ensure_ascii=False),
                    json.dumps(seed["education"], ensure_ascii=False),
                    json.dumps(seed["skills"], ensure_ascii=False),
                    json.dumps(seed["languages"], ensure_ascii=False),
                    seed["salary_expectation"],
                    seed["status"],
                    seed["constraints"],
                    now,
                ),
            )
        _insert_default_criteria(conn, OWNER_USER_ID, now)
        _insert_default_settings(conn, OWNER_USER_ID, now)
        _insert_default_trial_subscription(conn, OWNER_USER_ID, now)
        user_row = conn.execute(
            "SELECT * FROM users WHERE id = ?", (OWNER_USER_ID,)
        ).fetchone()

    sync_owner_files_to_db(root)
    result = _row_to_user(user_row)
    assert result is not None
    return result


def sync_owner_files_to_db(root: Path) -> None:
    """Index existing single-user runtime files at *root* under User #1."""
    now = _utc_now()
    with _connect(root) as conn:
        owner_exists = conn.execute(
            "SELECT id FROM users WHERE id = ?", (OWNER_USER_ID,)
        ).fetchone()
        if owner_exists is None:
            return

        # 1. seen_jobs.json -> scraped_jobs
        seen_path = root / "job_scraper" / "seen_jobs.json"
        if seen_path.is_file():
            raw = _json_loads(seen_path.read_text(encoding="utf-8", errors="replace"), {})
            seen = raw.get("seen") if isinstance(raw, dict) and isinstance(raw.get("seen"), dict) else raw
            if isinstance(seen, dict):
                for key, entry in seen.items():
                    if not isinstance(key, str) or not isinstance(entry, dict):
                        continue
                    conn.execute(
                        """
                        INSERT INTO scraped_jobs (
                            user_id, job_key, url, title, company, location, posted_date,
                            status, rank_score, rank_verdict, score_shortlisted,
                            score_weights_json, score_reasons_json, guard, payload_json,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(user_id, job_key) DO UPDATE SET
                            url=excluded.url,
                            title=excluded.title,
                            company=excluded.company,
                            location=excluded.location,
                            posted_date=excluded.posted_date,
                            status=excluded.status,
                            rank_score=excluded.rank_score,
                            rank_verdict=excluded.rank_verdict,
                            score_shortlisted=excluded.score_shortlisted,
                            score_weights_json=excluded.score_weights_json,
                            score_reasons_json=excluded.score_reasons_json,
                            guard=excluded.guard,
                            payload_json=excluded.payload_json,
                            updated_at=excluded.updated_at
                        """,
                        (
                            OWNER_USER_ID,
                            key,
                            str(entry.get("url") or ""),
                            str(entry.get("title") or ""),
                            str(entry.get("company") or ""),
                            str(entry.get("location") or ""),
                            str(entry.get("posted_date") or ""),
                            str(entry.get("status") or "new"),
                            entry.get("rank_score") if isinstance(entry.get("rank_score"), (int, float)) else None,
                            str(entry.get("rank_verdict") or ""),
                            1 if entry.get("score_shortlisted") else 0,
                            json.dumps(entry.get("score_weights") or {}, ensure_ascii=False),
                            json.dumps(entry.get("score_reasons") or {}, ensure_ascii=False),
                            str(entry.get("guard") or ""),
                            json.dumps(entry, ensure_ascii=False),
                            str(entry.get("first_seen") or now),
                            now,
                        ),
                    )

        # 2. apply_approvals.json -> applications + documents
        approvals_path = root / "job_scraper" / "apply_approvals.json"
        if approvals_path.is_file():
            raw = _json_loads(approvals_path.read_text(encoding="utf-8", errors="replace"), {})
            apps = raw.get("applications") if isinstance(raw, dict) else None
            if isinstance(apps, dict):
                for app_id, entry in apps.items():
                    if not isinstance(app_id, str) or not isinstance(entry, dict):
                        continue
                    conn.execute(
                        """
                        INSERT INTO applications (
                            id, user_id, company, role, url, status, cv_file,
                            cover_letter_file, fit_rating, tailoring_decisions_json,
                            revision_note, created_at, updated_at, approved_at,
                            applied_at, skipped_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(user_id, id) DO UPDATE SET
                            company=excluded.company,
                            role=excluded.role,
                            url=excluded.url,
                            status=excluded.status,
                            cv_file=excluded.cv_file,
                            cover_letter_file=excluded.cover_letter_file,
                            fit_rating=excluded.fit_rating,
                            tailoring_decisions_json=excluded.tailoring_decisions_json,
                            revision_note=excluded.revision_note,
                            updated_at=excluded.updated_at,
                            approved_at=excluded.approved_at,
                            applied_at=excluded.applied_at,
                            skipped_at=excluded.skipped_at
                        """,
                        (
                            app_id,
                            OWNER_USER_ID,
                            str(entry.get("company") or ""),
                            str(entry.get("role") or ""),
                            str(entry.get("url") or ""),
                            str(entry.get("status") or "drafted"),
                            str(entry.get("cv_file") or ""),
                            str(entry.get("cover_letter_file") or ""),
                            None if entry.get("fit_rating") is None else str(entry.get("fit_rating")),
                            json.dumps(entry.get("tailoring_decisions") or [], ensure_ascii=False),
                            str(entry.get("revision_note") or ""),
                            str(entry.get("created_at") or now),
                            str(entry.get("updated_at") or now),
                            entry.get("approved_at"),
                            entry.get("applied_at"),
                            entry.get("skipped_at"),
                        ),
                    )
                    for doc_type, rel_file in (
                        ("cv", str(entry.get("cv_file") or "").strip()),
                        ("cover_letter", str(entry.get("cover_letter_file") or "").strip()),
                    ):
                        if rel_file:
                            conn.execute(
                                """
                                INSERT OR IGNORE INTO documents (
                                    user_id, app_id, doc_type, file_path, profile_version, created_at
                                ) VALUES (?, ?, ?, ?, 1, ?)
                                """,
                                (OWNER_USER_ID, app_id, doc_type, rel_file, now),
                            )

        # 3. gmail_sync/proposals.json -> gmail_proposals
        proposals_path = root / "gmail_sync" / "proposals.json"
        if proposals_path.is_file():
            raw = _json_loads(proposals_path.read_text(encoding="utf-8", errors="replace"), {})
            items = raw.get("proposals") if isinstance(raw, dict) else None
            if isinstance(items, list):
                for idx, item in enumerate(items):
                    if not isinstance(item, dict):
                        continue
                    pid = str(item.get("id") or f"prop-{idx}")
                    conn.execute(
                        """
                        INSERT INTO gmail_proposals (
                            id, user_id, message_id, company, role, signal, stage,
                            current_status, proposed_status, status, payload_json,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(user_id, id) DO UPDATE SET
                            status=excluded.status,
                            payload_json=excluded.payload_json,
                            updated_at=excluded.updated_at
                        """,
                        (
                            pid,
                            OWNER_USER_ID,
                            str(item.get("message_id") or ""),
                            str(item.get("company") or ""),
                            str(item.get("role") or ""),
                            str(item.get("signal") or ""),
                            str(item.get("stage") or ""),
                            str(item.get("current_status") or ""),
                            str(item.get("proposed_status") or ""),
                            str(item.get("status") or "pending"),
                            json.dumps(item, ensure_ascii=False),
                            str(item.get("created_at") or now),
                            now,
                        ),
                    )

        # 4. notifications_sent.json -> notifications
        notif_path = root / "job_scraper" / "notifications_sent.json"
        if notif_path.is_file():
            raw = _json_loads(notif_path.read_text(encoding="utf-8", errors="replace"), {})
            sent = raw.get("sent") if isinstance(raw, dict) else None
            if isinstance(sent, dict):
                for event_key, sent_at in sent.items():
                    if isinstance(event_key, str) and event_key:
                        conn.execute(
                            """
                            INSERT OR IGNORE INTO notifications (
                                user_id, event_key, sent_at
                            ) VALUES (?, ?, ?)
                            """,
                            (OWNER_USER_ID, event_key, str(sent_at or now)),
                        )

        # 5. extension_tokens.json -> extension_tokens
        tok_path = root / "job_scraper" / "extension_tokens.json"
        if tok_path.is_file():
            raw = _json_loads(tok_path.read_text(encoding="utf-8", errors="replace"), {})
            items = raw.get("tokens") if isinstance(raw, dict) else None
            if isinstance(items, list):
                for item in items:
                    if not isinstance(item, dict) or not item.get("id"):
                        continue
                    conn.execute(
                        """
                        INSERT INTO extension_tokens (
                            id, user_id, label, prefix, salt, hash, created_at,
                            last_used_at, revoked_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(id) DO UPDATE SET
                            last_used_at=COALESCE(excluded.last_used_at, extension_tokens.last_used_at),
                            revoked_at=COALESCE(excluded.revoked_at, extension_tokens.revoked_at)
                        """,
                        (
                            str(item["id"]),
                            OWNER_USER_ID,
                            str(item.get("label") or "Browser Extension"),
                            str(item.get("prefix") or "js_ext_"),
                            str(item.get("salt") or ""),
                            str(item.get("hash") or ""),
                            str(item.get("created_at") or now),
                            item.get("last_used_at"),
                            item.get("revoked_at"),
                        ),
                    )


def _insert_new_user_records(
    conn: sqlite3.Connection,
    *,
    user_id: str,
    email: str,
    name: str,
    password_hash: str,
    now: str,
    email_verified: bool = False,
) -> None:
    conn.execute(
        """
        INSERT INTO users (id, email, name, password_hash, is_owner, email_verified, created_at, updated_at)
        VALUES (?, ?, ?, ?, 0, ?, ?, ?)
        """,
        (user_id, email, name, password_hash, 1 if email_verified else 0, now, now),
    )
    # New registered/OAuth users always start with an EMPTY profile and EMPTY criteria.
    conn.execute(
        """
        INSERT INTO profiles (
            user_id, version, name, email, phone, location, summary,
            experience_json, education_json, skills_json, languages_json,
            salary_expectation, status, constraints, updated_at
        ) VALUES (?, 1, '', '', '', '', '', '[]', '[]', '[]', '[]', '', '', '', ?)
        """,
        (user_id, now),
    )
    _insert_empty_criteria(conn, user_id, now)
    _insert_default_settings(conn, user_id, now)
    _insert_default_trial_subscription(conn, user_id, now)


def register_user(
    root: Path,
    *,
    email: str,
    password: str,
    name: str = "",
) -> dict[str, Any]:
    """Register a new user with an empty profile and empty search criteria."""
    cleaned_email = validate_email(email)
    if not isinstance(password, str) or len(password.strip()) < 8:
        raise ValueError("Kata sandi minimal 8 karakter.")
    cleaned_name = " ".join(str(name or "").split())[:120]
    if not cleaned_name:
        cleaned_name = cleaned_email.split("@", 1)[0]
    pwd_hash = hash_password_scrypt(password)
    user_id = f"user-{secrets.token_hex(8)}"
    now = _utc_now()

    with _connect(root) as conn:
        dup = conn.execute(
            "SELECT id FROM users WHERE email = ? COLLATE NOCASE", (cleaned_email,)
        ).fetchone()
        if dup is not None:
            raise ValueError("Email sudah terdaftar.")
        _insert_new_user_records(
            conn,
            user_id=user_id,
            email=cleaned_email,
            name=cleaned_name,
            password_hash=pwd_hash,
            now=now,
        )
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()

    result = _row_to_user(row)
    assert result is not None
    return result


def find_or_create_oauth_user(
    root: Path,
    *,
    provider: str,
    provider_user_id: str,
    email: str,
    name: str = "",
) -> tuple[dict[str, Any], bool]:
    """Find by OAuth (provider, id), link by email if found, or create a new user."""
    cleaned_provider = str(provider or "").strip().lower()
    cleaned_pid = str(provider_user_id or "").strip()
    if cleaned_provider not in {"google", "github"} or not cleaned_pid:
        raise ValueError("Identitas OAuth tidak valid.")
    cleaned_email = validate_email(email)
    cleaned_name = " ".join(str(name or "").split())[:120]
    if not cleaned_name:
        cleaned_name = cleaned_email.split("@", 1)[0]
    now = _utc_now()

    with _connect(root) as conn:
        linked = conn.execute(
            """
            SELECT u.* FROM oauth_accounts o
            JOIN users u ON u.id = o.user_id
            WHERE o.provider = ? AND o.provider_user_id = ?
            """,
            (cleaned_provider, cleaned_pid),
        ).fetchone()
        if linked is not None:
            conn.execute(
                """
                UPDATE oauth_accounts
                SET email = ?, updated_at = ?
                WHERE provider = ? AND provider_user_id = ?
                """,
                (cleaned_email, now, cleaned_provider, cleaned_pid),
            )
            user = _row_to_user(linked)
            assert user is not None
            return user, False

        existing = conn.execute(
            "SELECT * FROM users WHERE email = ? COLLATE NOCASE", (cleaned_email,)
        ).fetchone()
        if existing is not None:
            if not bool(existing["email_verified"]):
                raise ValueError(
                    "Email sudah terdaftar pada akun lokal yang belum terverifikasi. "
                    "Verifikasi akun lokal terlebih dahulu atau gunakan metode login lain."
                )
            uid = str(existing["id"])
            conn.execute(
                """
                INSERT INTO oauth_accounts (provider, provider_user_id, user_id, email, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (cleaned_provider, cleaned_pid, uid, cleaned_email, now, now),
            )
            user = _row_to_user(existing)
            assert user is not None
            return user, False

        user_id = f"user-{secrets.token_hex(8)}"
        pwd_hash = hash_password_scrypt(secrets.token_urlsafe(32))
        _insert_new_user_records(
            conn,
            user_id=user_id,
            email=cleaned_email,
            name=cleaned_name,
            password_hash=pwd_hash,
            now=now,
            email_verified=True,
        )
        conn.execute(
            """
            INSERT INTO oauth_accounts (provider, provider_user_id, user_id, email, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (cleaned_provider, cleaned_pid, user_id, cleaned_email, now, now),
        )
        created_row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()

    created_user = _row_to_user(created_row)
    assert created_user is not None
    return created_user, True


RESET_TOKEN_TTL_SECONDS = 3600


def _hash_reset_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _iso_from_dt(dt: datetime | None) -> str:
    current = dt.astimezone(timezone.utc) if dt is not None else datetime.now(timezone.utc)
    return current.strftime("%Y-%m-%dT%H:%M:%SZ")


def _dt_from_iso(value: str) -> datetime:
    return datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def create_password_reset_token(
    root: Path,
    *,
    email: str,
    ttl_seconds: int = RESET_TOKEN_TTL_SECONDS,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Create a 1-hour single-use reset token for a registered non-owner account.

    Owner password is controlled by JOBSEARCH_PORTAL_PASSWORD and overwritten on
    every server startup (ensure_owner), so email reset applies only to regular
    registered user accounts. Returns None for unknown or owner emails so
    callers never leak account existence.
    """
    try:
        cleaned_email = validate_email(email)
    except ValueError:
        return None

    current_dt = now.astimezone(timezone.utc) if now is not None else datetime.now(timezone.utc)
    now_iso = _iso_from_dt(current_dt)
    expires_iso = _iso_from_dt(current_dt + timedelta(seconds=max(1, int(ttl_seconds))))
    raw_token = secrets.token_urlsafe(32)
    token_hash = _hash_reset_token(raw_token)

    with _connect(root) as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE email = ? COLLATE NOCASE", (cleaned_email,)
        ).fetchone()
        if row is None:
            return None
        uid = str(row["id"])
        # Owner password is controlled by JOBSEARCH_PORTAL_PASSWORD on startup.
        if bool(row["is_owner"]) or uid == OWNER_USER_ID:
            return None
        conn.execute(
            "DELETE FROM password_reset_tokens WHERE user_id = ? AND used_at IS NULL",
            (uid,),
        )
        conn.execute(
            """
            INSERT INTO password_reset_tokens (token_hash, user_id, expires_at, used_at, created_at)
            VALUES (?, ?, ?, NULL, ?)
            """,
            (token_hash, uid, expires_iso, now_iso),
        )
        user = _row_to_user(row)

    assert user is not None
    return {"token": raw_token, "user": user, "expires_at": expires_iso}


def verify_password_reset_token(
    root: Path,
    raw_token: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Validate an unused, unexpired password reset token without consuming it."""
    cleaned = str(raw_token or "").strip()
    if not cleaned:
        return None
    current_dt = now.astimezone(timezone.utc) if now is not None else datetime.now(timezone.utc)
    token_hash = _hash_reset_token(cleaned)

    with _connect(root) as conn:
        row = conn.execute(
            """
            SELECT t.expires_at, t.used_at, u.*
            FROM password_reset_tokens t
            JOIN users u ON u.id = t.user_id
            WHERE t.token_hash = ?
            """,
            (token_hash,),
        ).fetchone()
    if row is None:
        return None
    if row["used_at"] is not None:
        return None
    if bool(row["is_owner"]) or str(row["id"]) == OWNER_USER_ID:
        return None
    if _dt_from_iso(str(row["expires_at"])) <= current_dt:
        return None
    return _row_to_user(row)


def consume_password_reset_token(
    root: Path,
    raw_token: str,
    *,
    new_password: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Verify token, update user password with scrypt, and mark token single-use spent."""
    cleaned = str(raw_token or "").strip()
    if not cleaned:
        raise ValueError("This reset link is invalid.")
    if not isinstance(new_password, str) or len(new_password.strip()) < 8:
        raise ValueError("Password must be at least 8 characters.")

    current_dt = now.astimezone(timezone.utc) if now is not None else datetime.now(timezone.utc)
    now_iso = _iso_from_dt(current_dt)
    token_hash = _hash_reset_token(cleaned)
    pwd_hash = hash_password_scrypt(new_password)

    with _connect(root) as conn:
        row = conn.execute(
            """
            SELECT t.expires_at, t.used_at, u.*
            FROM password_reset_tokens t
            JOIN users u ON u.id = t.user_id
            WHERE t.token_hash = ?
            """,
            (token_hash,),
        ).fetchone()
        if row is None:
            raise ValueError("This reset link is invalid.")
        if row["used_at"] is not None:
            raise ValueError("This reset link has already been used.")
        if _dt_from_iso(str(row["expires_at"])) <= current_dt:
            raise ValueError("This reset link has expired.")
        uid = str(row["id"])
        if bool(row["is_owner"]) or uid == OWNER_USER_ID:
            raise ValueError("Password reset is unavailable for this account.")
        conn.execute(
            "UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?",
            (pwd_hash, now_iso, uid),
        )
        conn.execute(
            "UPDATE password_reset_tokens SET used_at = ? WHERE user_id = ? AND used_at IS NULL",
            (now_iso, uid),
        )
        updated_row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()

    user = _row_to_user(updated_row)
    assert user is not None
    return user


def authenticate_user(
    root: Path,
    *,
    password: str,
    email: str = "",
) -> dict[str, Any] | None:
    """Authenticate by email+password, or owner password when email is omitted."""
    cleaned_email = normalize_email(email)
    with _connect(root) as conn:
        if cleaned_email:
            row = conn.execute(
                "SELECT * FROM users WHERE email = ? COLLATE NOCASE", (cleaned_email,)
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM users WHERE id = ?", (OWNER_USER_ID,)
            ).fetchone()
    if row is None:
        return None
    if not verify_password_scrypt(password, str(row["password_hash"])):
        return None
    return _row_to_user(row)


def get_user(root: Path, user_id: str) -> dict[str, Any] | None:
    try:
        uid = validate_user_id(user_id)
    except ValueError:
        return None
    with _connect(root) as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    return _row_to_user(row)


def is_admin_user(root: Path, user_id: str) -> bool:
    """Return True for the owner or a verified email in JOBSEARCH_PORTAL_ADMIN_EMAILS."""
    user = get_user(root, user_id)
    if not user:
        return False
    if user.get("is_owner") or str(user.get("id")) == OWNER_USER_ID:
        return True
    if not bool(user.get("email_verified")):
        return False
    allowed = {
        value.strip().lower()
        for value in os.environ.get("JOBSEARCH_PORTAL_ADMIN_EMAILS", "").split(",")
        if value.strip()
    }
    return bool(allowed and str(user.get("email", "")).lower() in allowed)


def list_users(root: Path) -> list[dict[str, Any]]:
    with _connect(root) as conn:
        rows = conn.execute("SELECT * FROM users ORDER BY created_at ASC").fetchall()
    return [item for row in rows if (item := _row_to_user(row)) is not None]


def get_profile(root: Path, user_id: str) -> dict[str, Any]:
    uid = validate_user_id(user_id)
    with _connect(root) as conn:
        row = conn.execute(
            "SELECT * FROM profiles WHERE user_id = ?", (uid,)
        ).fetchone()
    if row is None:
        return {
            "user_id": uid,
            "version": 1,
            "name": "",
            "email": "",
            "phone": "",
            "location": "",
            "summary": "",
            "experience": [],
            "education": [],
            "skills": [],
            "languages": [],
            "salary_expectation": "",
            "status": "",
            "constraints": "",
            "github_url": "",
            "extra_urls": [],
            "expanded_sections": {},
            "updated_at": None,
        }
    return {
        "user_id": str(row["user_id"]),
        "version": int(row["version"]),
        "name": str(row["name"]),
        "email": str(row["email"]),
        "phone": str(row["phone"]),
        "location": str(row["location"]),
        "summary": str(row["summary"]),
        "experience": _json_loads(row["experience_json"], []),
        "education": _json_loads(row["education_json"], []),
        "skills": _json_loads(row["skills_json"], []),
        "languages": _json_loads(row["languages_json"], []),
        "salary_expectation": str(row["salary_expectation"]),
        "status": str(row["status"]),
        "constraints": str(row["constraints"]),
        "github_url": str(row["github_url"] or ""),
        "extra_urls": _json_loads(row["extra_urls_json"], []),
        "expanded_sections": _json_loads(row["expanded_sections_json"], {}),
        "updated_at": str(row["updated_at"]),
    }


def _clean_text_list(raw: Any, *, max_items: int = 40, max_len: int = 120) -> list[str]:
    if isinstance(raw, str):
        items = [part.strip() for part in re.split(r"[\n,;]+", raw) if part.strip()]
    elif isinstance(raw, list):
        items = [str(part).strip() for part in raw if str(part).strip()]
    else:
        items = []
    seen: set[str] = set()
    cleaned: list[str] = []
    for item in items:
        norm = " ".join(item.split())[:max_len]
        if norm and norm.casefold() not in seen:
            seen.add(norm.casefold())
            cleaned.append(norm)
        if len(cleaned) >= max_items:
            break
    return cleaned


def _normalize_languages(raw: Any) -> list[dict[str, str]]:
    if isinstance(raw, str):
        result: list[dict[str, str]] = []
        for line in raw.splitlines():
            cleaned = line.strip()
            if not cleaned:
                continue
            if ":" in cleaned:
                lang, level = cleaned.split(":", 1)
            elif "-" in cleaned:
                lang, level = cleaned.split("-", 1)
            else:
                lang, level = cleaned, "Conversational"
            if lang.strip():
                result.append(
                    {"language": lang.strip()[:80], "level": level.strip()[:80] or "Fluent"}
                )
        return result[:20]
    if isinstance(raw, list):
        result = []
        for item in raw:
            if isinstance(item, dict):
                lang = str(item.get("language") or "").strip()[:80]
                level = str(item.get("level") or "").strip()[:80] or "Fluent"
                if lang:
                    entry = {"language": lang, "level": level}
                    notes = str(item.get("notes") or "").strip()[:120]
                    if notes:
                        entry["notes"] = notes
                    result.append(entry)
        return result[:20]
    return []


def _normalize_entries(raw: Any, *, fields: tuple[str, ...]) -> list[Any]:
    if isinstance(raw, str):
        return [
            {"title": line.strip()[:160]}
            for line in raw.splitlines()
            if line.strip()
        ][:20]
    if isinstance(raw, list):
        items = []
        for item in raw[:20]:
            if isinstance(item, dict):
                cleaned: dict[str, Any] = {}
                for field_name in fields:
                    val = item.get(field_name)
                    if field_name == "bullets" and isinstance(val, list):
                        cleaned["bullets"] = [
                            str(b).strip()[:300] for b in val if str(b).strip()
                        ][:10]
                    elif val is not None and str(val).strip():
                        cleaned[field_name] = str(val).strip()[:240]
                if cleaned:
                    items.append(cleaned)
        return items
    return []


def update_profile(root: Path, user_id: str, data: dict[str, Any]) -> dict[str, Any]:
    """Update a user's structured profile and increment its version."""
    uid = validate_user_id(user_id)
    now = _utc_now()
    current = get_profile(root, uid)

    name = str(data.get("name", current["name"]) or "").strip()[:160]
    email = str(data.get("email", current["email"]) or "").strip()[:254]
    phone = str(data.get("phone", current["phone"]) or "").strip()[:60]
    location = str(data.get("location", current["location"]) or "").strip()[:160]
    summary = str(data.get("summary", current["summary"]) or "").strip()[:1500]
    salary_expectation = str(
        data.get("salary_expectation", current["salary_expectation"]) or ""
    ).strip()[:120]
    status = str(data.get("status", current["status"]) or "").strip()[:160]
    constraints = str(data.get("constraints", current["constraints"]) or "").strip()[:240]

    experience = (
        _normalize_entries(
            data["experience"],
            fields=("title", "company", "period", "location", "bullets"),
        )
        if "experience" in data
        else current["experience"]
    )
    education = (
        _normalize_entries(
            data["education"],
            fields=("degree", "period", "institution", "topics"),
        )
        if "education" in data
        else current["education"]
    )
    skills = (
        _clean_text_list(data["skills"], max_items=60, max_len=100)
        if "skills" in data
        else current["skills"]
    )
    languages = (
        _normalize_languages(data["languages"])
        if "languages" in data
        else current["languages"]
    )
    github_url = str(
        data.get("github_url", current.get("github_url", "")) or ""
    ).strip()[:240]
    extra_urls = (
        _clean_text_list(data["extra_urls"], max_items=20, max_len=300)
        if "extra_urls" in data
        else list(current.get("extra_urls") or [])
    )
    expanded_sections = (
        dict(data["expanded_sections"])
        if isinstance(data.get("expanded_sections"), dict)
        else dict(current.get("expanded_sections") or {})
    )

    new_version = int(current["version"]) + 1
    with _connect(root) as conn:
        conn.execute(
            """
            INSERT INTO profiles (
                user_id, version, name, email, phone, location, summary,
                experience_json, education_json, skills_json, languages_json,
                salary_expectation, status, constraints,
                github_url, extra_urls_json, expanded_sections_json, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                version=excluded.version,
                name=excluded.name,
                email=excluded.email,
                phone=excluded.phone,
                location=excluded.location,
                summary=excluded.summary,
                experience_json=excluded.experience_json,
                education_json=excluded.education_json,
                skills_json=excluded.skills_json,
                languages_json=excluded.languages_json,
                salary_expectation=excluded.salary_expectation,
                status=excluded.status,
                constraints=excluded.constraints,
                github_url=excluded.github_url,
                extra_urls_json=excluded.extra_urls_json,
                expanded_sections_json=excluded.expanded_sections_json,
                updated_at=excluded.updated_at
            """,
            (
                uid,
                new_version,
                name,
                email,
                phone,
                location,
                summary,
                json.dumps(experience, ensure_ascii=False),
                json.dumps(education, ensure_ascii=False),
                json.dumps(skills, ensure_ascii=False),
                json.dumps(languages, ensure_ascii=False),
                salary_expectation,
                status,
                constraints,
                github_url,
                json.dumps(extra_urls, ensure_ascii=False),
                json.dumps(expanded_sections, ensure_ascii=False),
                now,
            ),
        )
        if name:
            conn.execute(
                "UPDATE users SET name = ?, updated_at = ? WHERE id = ?",
                (name, now, uid),
            )
    return get_profile(root, uid)


def bump_profile_version(root: Path, user_id: str, *, seed_from_repo: Path | None = None) -> dict[str, Any]:
    """Increment profile version (e.g. after raw markdown edit) and refresh parsed fields."""
    uid = validate_user_id(user_id)
    now = _utc_now()
    current = get_profile(root, uid)
    new_version = int(current["version"]) + 1
    seed = _profile_seed_from_repo(seed_from_repo) if seed_from_repo is not None else None
    with _connect(root) as conn:
        if seed is not None:
            conn.execute(
                """
                UPDATE profiles
                SET version = ?,
                    name = COALESCE(NULLIF(?, ''), name),
                    email = COALESCE(NULLIF(?, ''), email),
                    phone = COALESCE(NULLIF(?, ''), phone),
                    location = COALESCE(NULLIF(?, ''), location),
                    summary = COALESCE(NULLIF(?, ''), summary),
                    experience_json = ?,
                    education_json = ?,
                    skills_json = ?,
                    languages_json = ?,
                    salary_expectation = COALESCE(NULLIF(?, ''), salary_expectation),
                    status = COALESCE(NULLIF(?, ''), status),
                    constraints = COALESCE(NULLIF(?, ''), constraints),
                    updated_at = ?
                WHERE user_id = ?
                """,
                (
                    new_version,
                    seed["name"],
                    seed["email"],
                    seed["phone"],
                    seed["location"],
                    seed["summary"],
                    json.dumps(seed["experience"] or current["experience"], ensure_ascii=False),
                    json.dumps(seed["education"] or current["education"], ensure_ascii=False),
                    json.dumps(seed["skills"] or current["skills"], ensure_ascii=False),
                    json.dumps(seed["languages"] or current["languages"], ensure_ascii=False),
                    seed["salary_expectation"],
                    seed["status"],
                    seed["constraints"],
                    now,
                    uid,
                ),
            )
        else:
            conn.execute(
                "UPDATE profiles SET version = ?, updated_at = ? WHERE user_id = ?",
                (new_version, now, uid),
            )
    return get_profile(root, uid)


def render_profile_markdown(profile_data: dict[str, Any]) -> tuple[str, str]:
    """Render structured profile into ``01-candidate-profile.md`` and ``CLAUDE.md``."""
    version = int(profile_data.get("version") or 1)
    name = str(profile_data.get("name") or "").strip()
    email = str(profile_data.get("email") or "").strip()
    phone = str(profile_data.get("phone") or "").strip()
    location = str(profile_data.get("location") or "").strip()
    summary = str(profile_data.get("summary") or "").strip()
    salary = str(profile_data.get("salary_expectation") or "").strip()
    status = str(profile_data.get("status") or "").strip()
    constraints = str(profile_data.get("constraints") or "").strip()
    languages = list(profile_data.get("languages") or [])
    education = list(profile_data.get("education") or [])
    experience = list(profile_data.get("experience") or [])
    skills = list(profile_data.get("skills") or [])

    lang_rows = "\n".join(
        f"| {item.get('language', '')} | {item.get('level', '')} | {item.get('notes', '')} |"
        for item in languages
        if item.get("language")
    )
    edu_rows = "\n".join(
        f"| {item.get('degree', '')} | {item.get('period', '')} | {item.get('institution', '')} | {item.get('topics', '')} |"
        for item in education
        if item.get("degree") or item.get("institution")
    )

    exp_blocks: list[str] = []
    for item in experience:
        title = str(item.get("title") or "").strip()
        company = str(item.get("company") or "").strip()
        period = str(item.get("period") or "").strip()
        loc = str(item.get("location") or "").strip()
        heading = title
        if company:
            heading = f"{title} - {company}" if title else company
        if period:
            heading = f"{heading} ({period})"
        bullets = "\n".join(f"- {b}" for b in (item.get("bullets") or []))
        block = f"### {heading}\n"
        if loc:
            block += f"{loc}\n"
        if bullets:
            block += bullets + "\n"
        exp_blocks.append(block.strip())

    skills_lines = "\n".join(f"- {s}" for s in skills)
    exp_text = "\n\n".join(exp_blocks) if exp_blocks else ""
    expanded = dict(profile_data.get("expanded_sections") or {})

    def _fmt_expanded(cat: str) -> str:
        items = expanded.get(cat) or []
        lines: list[str] = []
        for entry in items:
            if not isinstance(entry, dict):
                continue
            item_name = str(entry.get("name") or "").strip()
            if not item_name:
                continue
            detail = str(entry.get("detail") or "").strip()
            src = str(entry.get("source_item") or entry.get("source") or "").strip()
            url = str(entry.get("url") or "").strip()
            parts = [item_name]
            if detail:
                parts.append(detail)
            if url:
                parts.append(f"({url})")
            line = f"- **{' — '.join(parts[:2])}**" if detail else f"- {item_name}"
            if url and not detail:
                line += f" — {url}"
            elif url:
                line += f" ({url})"
            if src:
                line += f" *(Source — {src})*"
            lines.append(line)
        return "\n".join(lines)

    projects_md = _fmt_expanded("independent_projects")
    domain_md = _fmt_expanded("domain_knowledge")
    tools_items = [
        _fmt_expanded("technical_secondary"),
        _fmt_expanded("methods_practices"),
    ]
    tools_md = "\n".join(part for part in tools_items if part)

    profile_md = f"""---
framework_version: 1.1.1
profile_version: {version}
---

# Candidate Profile

## Identity
- **Name:** {name}
- **Location:** {location}
- **Phone:** {phone}
- **Email:** {email}
- **Status:** {status}
- **Constraints:** {constraints}
- **Salary Expectation:** {salary}

### Languages

| Language | Level | Notes |
|----------|-------|-------|
{lang_rows}

## Education

| Degree | Period | Institution | Key Topics |
|--------|--------|-------------|------------|
{edu_rows}

## Professional Experience

{exp_text}

## Independent Projects
{projects_md}

## Technical Skills

### Programming & ML
{skills_lines}

### Domain Expertise
{domain_md}

### Software & Tools
{tools_md}

## Publications

## Awards

## References
"""

    claude_lang_rows = "\n".join(
        f"  | {item.get('language', '')} | {item.get('level', '')} |"
        for item in languages
        if item.get("language")
    )
    claude_exp_blocks: list[str] = []
    for item in experience:
        title = str(item.get("title") or "").strip()
        company = str(item.get("company") or "").strip()
        period = str(item.get("period") or "").strip()
        loc = str(item.get("location") or "").strip()
        line = f"- **{title}**"
        if period:
            line += f" ({period})"
        if company:
            line += f" - **{company}**"
        if loc:
            line += f" ({loc})"
        bullets = "\n".join(f"  - {b}" for b in (item.get("bullets") or []))
        claude_exp_blocks.append(f"{line}\n{bullets}" if bullets else line)

    claude_md = f"""# Job Application Assistant for {name or 'Candidate'}

<!-- profile_version: {version} -->

## Candidate Profile

### Identity
- **Name:** {name}
- **Email:** {email}
- **Phone:** {phone}
- **Location:** {location}
- **Salary Expectation:** {salary}
- **Status:** {status}
- **Constraints:** {constraints}
- **CV language:** English
- **LinkedIn headline:** "{summary}"
- **Languages:**
  | Language | Level |
  |----------|-------|
{claude_lang_rows}

### Education
{chr(10).join(f"- **{item.get('degree', '')}** ({item.get('period', '')}) - {item.get('institution', '')}" for item in education if item.get('degree') or item.get('institution'))}

### Professional Experience
{chr(10).join(claude_exp_blocks)}

### Technical Skills
- **Primary:** {', '.join(skills)}
"""
    return profile_md, claude_md


def get_criteria(root: Path, user_id: str) -> dict[str, Any]:
    uid = validate_user_id(user_id)
    with _connect(root) as conn:
        row = conn.execute(
            "SELECT * FROM search_criteria WHERE user_id = ?", (uid,)
        ).fetchone()
    if row is None:
        return dict(EMPTY_CRITERIA, user_id=uid, updated_at=None)
    return {
        "user_id": str(row["user_id"]),
        "preset_name": str(row["preset_name"]),
        "roles": _json_loads(row["roles_json"], []),
        "skills": _json_loads(row["skills_json"], []),
        "locations": _json_loads(row["locations_json"], []),
        "remote_only": bool(row["remote_only"]),
        "min_salary": str(row["min_salary"]),
        "experience_level": str(row["experience_level"]),
        "employment_type": str(row["employment_type"]),
        "fresh_days": int(row["fresh_days"]),
        "updated_at": str(row["updated_at"]),
    }


def apply_criteria_preset(
    root: Path, user_id: str, preset_key: str
) -> dict[str, Any]:
    """Explicitly apply an optional named criteria preset for *user_id*."""
    key = str(preset_key or "").strip()
    preset = CRITERIA_PRESETS.get(key)
    if preset is None:
        raise ValueError("Preset kriteria tidak ditemukan.")
    return update_criteria(root, user_id, dict(preset))


def update_criteria(root: Path, user_id: str, data: dict[str, Any]) -> dict[str, Any]:
    """Update a user's search criteria (applies to future scrapes only)."""
    uid = validate_user_id(user_id)
    current = get_criteria(root, uid)

    roles = (
        _clean_text_list(data["roles"], max_items=25, max_len=100)
        if "roles" in data
        else current["roles"]
    )
    skills = (
        _clean_text_list(data["skills"], max_items=40, max_len=80)
        if "skills" in data
        else current["skills"]
    )
    locations = (
        _clean_text_list(data["locations"], max_items=30, max_len=80)
        if "locations" in data
        else current["locations"]
    )

    raw_remote = data.get("remote_only", current["remote_only"])
    if isinstance(raw_remote, str):
        remote_only = raw_remote.strip().lower() in {"1", "true", "yes", "on"}
    else:
        remote_only = bool(raw_remote)

    min_salary = str(data.get("min_salary", current["min_salary"]) or "").strip()[:80]
    exp_level = str(
        data.get("experience_level", current["experience_level"]) or ""
    ).strip().lower()
    if exp_level and exp_level not in VALID_EXPERIENCE_LEVELS:
        raise ValueError(
            "Level pengalaman harus salah satu dari: junior, mid, junior/mid, senior."
        )
    emp_type = str(
        data.get("employment_type", current["employment_type"]) or ""
    ).strip().lower()
    if emp_type and emp_type not in VALID_EMPLOYMENT_TYPES:
        raise ValueError(
            "Tipe pekerjaan harus salah satu dari: full-time, contract, both."
        )
    raw_fresh = data.get("fresh_days", current["fresh_days"])
    try:
        fresh_days = int(raw_fresh)
    except (TypeError, ValueError) as exc:
        raise ValueError("Batas fresh (hari) harus berupa angka bulat 1–90.") from exc
    if not 1 <= fresh_days <= 90:
        raise ValueError("Batas fresh (hari) harus antara 1 dan 90.")

    preset_name = str(
        data.get("preset_name", current["preset_name"]) or "Custom"
    ).strip()[:120]
    now = _utc_now()
    with _connect(root) as conn:
        conn.execute(
            """
            INSERT INTO search_criteria (
                user_id, preset_name, roles_json, skills_json, locations_json,
                remote_only, min_salary, experience_level, employment_type,
                fresh_days, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                preset_name=excluded.preset_name,
                roles_json=excluded.roles_json,
                skills_json=excluded.skills_json,
                locations_json=excluded.locations_json,
                remote_only=excluded.remote_only,
                min_salary=excluded.min_salary,
                experience_level=excluded.experience_level,
                employment_type=excluded.employment_type,
                fresh_days=excluded.fresh_days,
                updated_at=excluded.updated_at
            """,
            (
                uid,
                preset_name,
                json.dumps(roles, ensure_ascii=False),
                json.dumps(skills, ensure_ascii=False),
                json.dumps(locations, ensure_ascii=False),
                1 if remote_only else 0,
                min_salary,
                exp_level,
                emp_type,
                fresh_days,
                now,
            ),
        )
    return get_criteria(root, uid)


def upsert_scraped_job(root: Path, user_id: str, job_key: str, entry: dict[str, Any]) -> None:
    uid = validate_user_id(user_id)
    now = _utc_now()
    with _connect(root) as conn:
        conn.execute(
            """
            INSERT INTO scraped_jobs (
                user_id, job_key, url, title, company, location, posted_date,
                status, rank_score, rank_verdict, score_shortlisted,
                score_weights_json, score_reasons_json, guard, payload_json,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, job_key) DO UPDATE SET
                url=excluded.url,
                title=excluded.title,
                company=excluded.company,
                location=excluded.location,
                posted_date=excluded.posted_date,
                status=excluded.status,
                rank_score=excluded.rank_score,
                rank_verdict=excluded.rank_verdict,
                score_shortlisted=excluded.score_shortlisted,
                score_weights_json=excluded.score_weights_json,
                score_reasons_json=excluded.score_reasons_json,
                guard=excluded.guard,
                payload_json=excluded.payload_json,
                updated_at=excluded.updated_at
            """,
            (
                uid,
                str(job_key),
                str(entry.get("url") or ""),
                str(entry.get("title") or ""),
                str(entry.get("company") or ""),
                str(entry.get("location") or ""),
                str(entry.get("posted_date") or ""),
                str(entry.get("status") or "new"),
                entry.get("rank_score")
                if isinstance(entry.get("rank_score"), (int, float))
                else None,
                str(entry.get("rank_verdict") or ""),
                1 if entry.get("score_shortlisted") else 0,
                json.dumps(entry.get("score_weights") or {}, ensure_ascii=False),
                json.dumps(entry.get("score_reasons") or {}, ensure_ascii=False),
                str(entry.get("guard") or ""),
                json.dumps(entry, ensure_ascii=False),
                str(entry.get("first_seen") or now),
                now,
            ),
        )


def list_scraped_jobs(root: Path, user_id: str) -> list[dict[str, Any]]:
    uid = validate_user_id(user_id)
    with _connect(root) as conn:
        rows = conn.execute(
            "SELECT * FROM scraped_jobs WHERE user_id = ? ORDER BY id DESC", (uid,)
        ).fetchall()
    return [
        {
            "job_key": str(row["job_key"]),
            "user_id": str(row["user_id"]),
            "url": str(row["url"]),
            "title": str(row["title"]),
            "company": str(row["company"]),
            "location": str(row["location"]),
            "posted_date": str(row["posted_date"]),
            "status": str(row["status"]),
            "rank_score": row["rank_score"],
            "rank_verdict": str(row["rank_verdict"]),
            "score_shortlisted": bool(row["score_shortlisted"]),
            "score_weights": _json_loads(row["score_weights_json"], {}),
            "score_reasons": _json_loads(row["score_reasons_json"], {}),
            "guard": str(row["guard"]),
            "payload": _json_loads(row["payload_json"], {}),
        }
        for row in rows
    ]


def get_scraped_job(root: Path, user_id: str, job_key: str) -> dict[str, Any] | None:
    uid = validate_user_id(user_id)
    with _connect(root) as conn:
        row = conn.execute(
            "SELECT * FROM scraped_jobs WHERE user_id = ? AND job_key = ?",
            (uid, str(job_key)),
        ).fetchone()
    if row is None:
        return None
    return {
        "job_key": str(row["job_key"]),
        "user_id": str(row["user_id"]),
        "url": str(row["url"]),
        "title": str(row["title"]),
        "company": str(row["company"]),
        "location": str(row["location"]),
        "posted_date": str(row["posted_date"]),
        "status": str(row["status"]),
        "rank_score": row["rank_score"],
        "rank_verdict": str(row["rank_verdict"]),
        "score_shortlisted": bool(row["score_shortlisted"]),
        "score_weights": _json_loads(row["score_weights_json"], {}),
        "score_reasons": _json_loads(row["score_reasons_json"], {}),
        "guard": str(row["guard"]),
        "payload": _json_loads(row["payload_json"], {}),
    }


def delete_scraped_job(root: Path, user_id: str, job_key: str) -> bool:
    uid = validate_user_id(user_id)
    with _connect(root) as conn:
        cur = conn.execute(
            "DELETE FROM scraped_jobs WHERE user_id = ? AND job_key = ?",
            (uid, str(job_key)),
        )
        return int(cur.rowcount or 0) > 0


def clear_scraped_jobs(root: Path, user_id: str) -> int:
    uid = validate_user_id(user_id)
    with _connect(root) as conn:
        cur = conn.execute("DELETE FROM scraped_jobs WHERE user_id = ?", (uid,))
        return int(cur.rowcount or 0)


def record_document(
    root: Path,
    user_id: str,
    *,
    doc_type: str,
    file_path: str,
    app_id: str = "",
    profile_version: int | None = None,
) -> None:
    uid = validate_user_id(user_id)
    if not file_path:
        return
    if profile_version is None:
        profile_version = get_profile(root, uid)["version"]
    now = _utc_now()
    with _connect(root) as conn:
        conn.execute(
            """
            INSERT INTO documents (
                user_id, app_id, doc_type, file_path, profile_version, created_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, file_path) DO UPDATE SET
                app_id=excluded.app_id,
                doc_type=excluded.doc_type,
                profile_version=excluded.profile_version
            """,
            (uid, app_id, doc_type, file_path, int(profile_version), now),
        )


def list_documents(root: Path, user_id: str) -> list[dict[str, Any]]:
    uid = validate_user_id(user_id)
    with _connect(root) as conn:
        rows = conn.execute(
            "SELECT * FROM documents WHERE user_id = ? ORDER BY id DESC", (uid,)
        ).fetchall()
    return [
        {
            "id": int(row["id"]),
            "user_id": str(row["user_id"]),
            "app_id": str(row["app_id"]),
            "doc_type": str(row["doc_type"]),
            "file_path": str(row["file_path"]),
            "profile_version": int(row["profile_version"]),
            "created_at": str(row["created_at"]),
        }
        for row in rows
    ]


def record_notification(
    root: Path,
    user_id: str,
    *,
    event_key: str,
    toggle_name: str = "",
    recipient_email: str = "",
    subject: str = "",
) -> None:
    uid = validate_user_id(user_id)
    now = _utc_now()
    with _connect(root) as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO notifications (
                user_id, event_key, toggle_name, recipient_email, subject, sent_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (uid, event_key, toggle_name, recipient_email, subject, now),
        )


def list_notifications(root: Path, user_id: str) -> list[dict[str, Any]]:
    uid = validate_user_id(user_id)
    with _connect(root) as conn:
        rows = conn.execute(
            "SELECT * FROM notifications WHERE user_id = ? ORDER BY id DESC", (uid,)
        ).fetchall()
    return [
        {
            "id": int(row["id"]),
            "user_id": str(row["user_id"]),
            "event_key": str(row["event_key"]),
            "toggle_name": str(row["toggle_name"]),
            "recipient_email": str(row["recipient_email"]),
            "subject": str(row["subject"]),
            "sent_at": str(row["sent_at"]),
        }
        for row in rows
    ]


ACTIVITY_RETENTION_LIMIT = 500
ACTIVITY_STATUSES = ("queued", "running", "succeeded", "failed")


def normalize_activity_status(raw: Any) -> str:
    val = str(raw or "").strip().lower()
    if val in ("done", "succeeded", "ok", "success"):
        return "succeeded"
    if val in ("error", "failed", "fail"):
        return "failed"
    if val == "running":
        return "running"
    return "queued"


def runner_status_from_activity(raw: Any) -> str:
    norm = normalize_activity_status(raw)
    if norm == "succeeded":
        return "done"
    if norm == "failed":
        return "error"
    return norm


def _compute_duration_ms(started_at: str | None, finished_at: str | None) -> int | None:
    if not started_at or not finished_at:
        return None
    try:
        start_dt = datetime.fromisoformat(str(started_at))
        end_dt = datetime.fromisoformat(str(finished_at))
        if start_dt.tzinfo is None:
            start_dt = start_dt.replace(tzinfo=timezone.utc)
        if end_dt.tzinfo is None:
            end_dt = end_dt.replace(tzinfo=timezone.utc)
        return max(0, int((end_dt - start_dt).total_seconds() * 1000))
    except ValueError:
        return None


def format_duration_display(duration_ms: int | None) -> str:
    if duration_ms is None:
        return "-"
    ms = max(0, int(duration_ms))
    if ms < 1000:
        return "<1 dtk"
    secs = ms // 1000
    if secs < 60:
        return f"{secs} dtk"
    mins, rem = divmod(secs, 60)
    if mins < 60:
        return f"{mins} mnt {rem} dtk" if rem else f"{mins} mnt"
    hours, rem_mins = divmod(mins, 60)
    return f"{hours} jam {rem_mins} mnt" if rem_mins else f"{hours} jam"


def _row_to_activity(row: sqlite3.Row) -> dict[str, Any]:
    log_lines = _json_loads(row["log_json"], [])
    if not isinstance(log_lines, list):
        log_lines = []
    result = _json_loads(row["result_json"], None) if row["result_json"] is not None else None
    keys = set(row.keys())
    started_at = row["started_at"]
    finished_at = row["finished_at"]
    raw_duration = row["duration_ms"] if "duration_ms" in keys else None
    if raw_duration is None:
        raw_duration = _compute_duration_ms(started_at, finished_at)
    last_message = str(row["last_message"] or "") if "last_message" in keys else ""
    if not last_message and log_lines:
        last_message = str(log_lines[-1])
    created_at = str(row["created_at"] or "") if "created_at" in keys else ""
    if not created_at:
        created_at = str(started_at or finished_at or "")
    status = normalize_activity_status(row["status"])
    return {
        "id": str(row["id"]),
        "user_id": str(row["user_id"]),
        "name": str(row["name"]),
        "status": status,
        "runner_status": runner_status_from_activity(status),
        "job_key": str(row["job_key"] or "") if "job_key" in keys else "",
        "job_url": str(row["job_url"] or "") if "job_url" in keys else "",
        "started_at": started_at,
        "finished_at": finished_at,
        "duration_ms": raw_duration,
        "duration_display": format_duration_display(raw_duration),
        "last_message": last_message,
        "log": [str(item) for item in log_lines],
        "result": result,
        "created_at": created_at,
        "updated_at": str(row["updated_at"] or created_at) if "updated_at" in keys else created_at,
    }


def _prune_activity_retention(
    conn: sqlite3.Connection,
    user_id: str,
    *,
    limit: int = ACTIVITY_RETENTION_LIMIT,
) -> None:
    keep = max(1, int(limit))
    conn.execute(
        """
        DELETE FROM jobs_log
        WHERE user_id = ?
          AND id NOT IN (
              SELECT id FROM jobs_log
              WHERE user_id = ?
              ORDER BY COALESCE(NULLIF(created_at, ''), started_at, updated_at, '') DESC, rowid DESC
              LIMIT ?
          )
        """,
        (user_id, user_id, keep),
    )


def _activity_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def record_activity(
    root: Path,
    user_id: str,
    record: dict[str, Any],
    *,
    retention_limit: int = ACTIVITY_RETENTION_LIMIT,
) -> dict[str, Any]:
    uid = validate_user_id(user_id)
    now_iso = _activity_now()
    log_lines = [str(item) for item in (record.get("log") or [])]
    status = normalize_activity_status(record.get("status"))
    started_at = record.get("started_at")
    finished_at = record.get("finished_at")
    duration_ms = record.get("duration_ms")
    if duration_ms is None:
        duration_ms = _compute_duration_ms(started_at, finished_at)
    result = record.get("result")
    last_message = str(record.get("last_message") or "").strip()
    if not last_message and isinstance(result, dict):
        last_message = str(
            result.get("error") or result.get("message") or result.get("summary") or ""
        ).strip()
    if not last_message and log_lines:
        last_message = str(log_lines[-1]).strip()
    last_message = last_message[:500]
    created_at = str(record.get("created_at") or started_at or now_iso)
    job_key = str(record.get("job_key") or "").strip()[:200]
    job_url = str(record.get("job_url") or "").strip()[:500]

    with _connect(root) as conn:
        existing_created = conn.execute(
            "SELECT created_at, job_key, job_url FROM jobs_log WHERE id = ?",
            (str(record["id"]),),
        ).fetchone()
        if existing_created is not None:
            if existing_created["created_at"]:
                created_at = str(existing_created["created_at"])
            if not job_key and existing_created["job_key"]:
                job_key = str(existing_created["job_key"])
            if not job_url and existing_created["job_url"]:
                job_url = str(existing_created["job_url"])
        conn.execute(
            """
            INSERT INTO jobs_log (
                id, user_id, name, status, job_key, job_url,
                started_at, finished_at, duration_ms, last_message,
                log_json, result_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                status=excluded.status,
                job_key=CASE WHEN excluded.job_key != '' THEN excluded.job_key ELSE jobs_log.job_key END,
                job_url=CASE WHEN excluded.job_url != '' THEN excluded.job_url ELSE jobs_log.job_url END,
                started_at=COALESCE(excluded.started_at, jobs_log.started_at),
                finished_at=COALESCE(excluded.finished_at, jobs_log.finished_at),
                duration_ms=COALESCE(excluded.duration_ms, jobs_log.duration_ms),
                last_message=CASE WHEN excluded.last_message != '' THEN excluded.last_message ELSE jobs_log.last_message END,
                log_json=excluded.log_json,
                result_json=COALESCE(excluded.result_json, jobs_log.result_json),
                updated_at=excluded.updated_at
            """,
            (
                str(record["id"]),
                uid,
                str(record.get("name") or ""),
                status,
                job_key,
                job_url,
                started_at,
                finished_at,
                int(duration_ms) if duration_ms is not None else None,
                last_message,
                json.dumps(log_lines, ensure_ascii=False),
                json.dumps(result, ensure_ascii=False) if result is not None else None,
                created_at,
                now_iso,
            ),
        )
        _prune_activity_retention(conn, uid, limit=retention_limit)
        row = conn.execute(
            "SELECT * FROM jobs_log WHERE id = ? AND user_id = ?",
            (str(record["id"]), uid),
        ).fetchone()
    assert row is not None
    return _row_to_activity(row)


def record_job_log(
    root: Path,
    user_id: str,
    record: dict[str, Any],
) -> None:
    record_activity(root, user_id, record)


def record_instant_activity(
    root: Path,
    user_id: str,
    *,
    name: str,
    status: str,
    job_key: str = "",
    job_url: str = "",
    log_lines: list[str] | None = None,
    result: Any = None,
    duration_ms: int | None = 0,
    last_message: str = "",
    retention_limit: int = ACTIVITY_RETENTION_LIMIT,
) -> dict[str, Any]:
    now_iso = _activity_now()
    return record_activity(
        root,
        user_id,
        {
            "id": secrets.token_hex(16),
            "name": name,
            "status": normalize_activity_status(status),
            "job_key": job_key,
            "job_url": job_url,
            "started_at": now_iso,
            "finished_at": now_iso,
            "duration_ms": duration_ms,
            "last_message": last_message,
            "log": list(log_lines or []),
            "result": result,
            "created_at": now_iso,
        },
        retention_limit=retention_limit,
    )


def mark_interrupted_activities(
    root: Path,
    *,
    now: datetime | None = None,
) -> int:
    current_dt = now.astimezone(timezone.utc) if now is not None else datetime.now(timezone.utc)
    now_iso = _iso_from_dt(current_dt)
    interrupted_msg = "Terputus: server dimatikan atau dimulai ulang sebelum proses selesai."
    with _connect(root) as conn:
        rows = conn.execute(
            "SELECT * FROM jobs_log WHERE status IN ('queued', 'running')"
        ).fetchall()
        if not rows:
            return 0
        for row in rows:
            logs = _json_loads(row["log_json"], [])
            if not isinstance(logs, list):
                logs = []
            logs.append(f"TERPUTUS: {interrupted_msg}")
            result = _json_loads(row["result_json"], {}) if row["result_json"] else {}
            if not isinstance(result, dict):
                result = {"previous_result": result}
            result.update({"error": interrupted_msg, "interrupted": True})
            duration_ms = _compute_duration_ms(row["started_at"], now_iso)
            conn.execute(
                """
                UPDATE jobs_log
                SET status = 'failed',
                    finished_at = ?,
                    duration_ms = COALESCE(duration_ms, ?),
                    last_message = ?,
                    log_json = ?,
                    result_json = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    now_iso,
                    duration_ms,
                    interrupted_msg,
                    json.dumps(logs, ensure_ascii=False),
                    json.dumps(result, ensure_ascii=False),
                    now_iso,
                    str(row["id"]),
                ),
            )
    return len(rows)


def get_activity(root: Path, user_id: str, activity_id: str) -> dict[str, Any] | None:
    uid = validate_user_id(user_id)
    with _connect(root) as conn:
        row = conn.execute(
            "SELECT * FROM jobs_log WHERE id = ? AND user_id = ?",
            (str(activity_id or "").strip(), uid),
        ).fetchone()
    return _row_to_activity(row) if row is not None else None


def latest_activity(
    root: Path,
    user_id: str,
    *,
    name: str | None = None,
) -> dict[str, Any] | None:
    uid = validate_user_id(user_id)
    with _connect(root) as conn:
        if name:
            row = conn.execute(
                """
                SELECT * FROM jobs_log
                WHERE user_id = ? AND name = ?
                ORDER BY COALESCE(NULLIF(created_at, ''), started_at, updated_at, '') DESC, rowid DESC
                LIMIT 1
                """,
                (uid, str(name)),
            ).fetchone()
        else:
            row = conn.execute(
                """
                SELECT * FROM jobs_log
                WHERE user_id = ?
                ORDER BY COALESCE(NULLIF(created_at, ''), started_at, updated_at, '') DESC, rowid DESC
                LIMIT 1
                """,
                (uid,),
            ).fetchone()
    return _row_to_activity(row) if row is not None else None


def list_activities(
    root: Path,
    user_id: str,
    *,
    kind: str | None = None,
    status: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[dict[str, Any]]:
    uid = validate_user_id(user_id)
    clauses = ["user_id = ?"]
    params: list[Any] = [uid]
    if kind and str(kind).strip():
        clauses.append("name = ?")
        params.append(str(kind).strip())
    if status and str(status).strip():
        norm_status = str(status).strip().lower()
        if norm_status in ACTIVITY_STATUSES:
            clauses.append("status = ?")
            params.append(norm_status)
    where_sql = " AND ".join(clauses)
    lim = max(1, min(ACTIVITY_RETENTION_LIMIT, int(limit)))
    off = max(0, int(offset))
    with _connect(root) as conn:
        rows = conn.execute(
            f"""
            SELECT * FROM jobs_log
            WHERE {where_sql}
            ORDER BY COALESCE(NULLIF(created_at, ''), started_at, updated_at, '') DESC, rowid DESC
            LIMIT ? OFFSET ?
            """,
            (*params, lim, off),
        ).fetchall()
    return [_row_to_activity(r) for r in rows]


def list_activity_kinds(root: Path, user_id: str) -> list[str]:
    uid = validate_user_id(user_id)
    with _connect(root) as conn:
        rows = conn.execute(
            "SELECT DISTINCT name FROM jobs_log WHERE user_id = ? AND name != '' ORDER BY name",
            (uid,),
        ).fetchall()
    return [str(r["name"]) for r in rows]


def latest_activities_by_job_key(
    root: Path,
    user_id: str,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Return latest activity indexed by ``job_key`` and normalized ``job_url``."""
    uid = validate_user_id(user_id)
    by_key: dict[str, dict[str, Any]] = {}
    by_url: dict[str, dict[str, Any]] = {}
    with _connect(root) as conn:
        rows = conn.execute(
            """
            SELECT * FROM jobs_log
            WHERE user_id = ? AND (job_key != '' OR job_url != '')
            ORDER BY COALESCE(NULLIF(created_at, ''), started_at, updated_at, '') DESC, rowid DESC
            """,
            (uid,),
        ).fetchall()
    for row in rows:
        item = _row_to_activity(row)
        k = item.get("job_key") or ""
        u = (item.get("job_url") or "").strip().rstrip("/")
        if k and k not in by_key:
            by_key[k] = item
        if u and u not in by_url:
            by_url[u] = item
    return by_key, by_url


def get_user_data_summary(root: Path, user_id: str) -> dict[str, Any]:
    uid = validate_user_id(user_id)
    with _connect(root) as conn:
        def _count(table: str, extra_where: str = "") -> int:
            query = f"SELECT COUNT(*) FROM {table} WHERE user_id = ? {extra_where}"
            return int(conn.execute(query, (uid,)).fetchone()[0])

        return {
            "scraped_jobs": _count("scraped_jobs"),
            "applications": _count("applications"),
            "documents": _count("documents"),
            "notifications": _count("notifications"),
            "gmail_proposals": _count("gmail_proposals"),
            "active_tokens": _count("extension_tokens", "AND revoked_at IS NULL"),
            "jobs_log": _count("jobs_log"),
            "interview_preps": _count("interview_preps"),
            "interview_practice_attempts": _count("interview_practice_attempts"),
            "interview_mock_sessions": _count("interview_mock_sessions"),
            "skill_gap_analyses": _count("skill_gap_analyses"),
            "skill_gap_learning_plans": _count("skill_gap_learning_plans"),
            "skill_gap_progress": _count("skill_gap_progress"),
            "profile_expansions": _count("profile_expansions"),
            "notion_connections": _count("notion_connections"),
        }


def get_user_settings(root: Path, user_id: str) -> dict[str, Any]:
    uid = validate_user_id(user_id)
    with _connect(root) as conn:
        row = conn.execute(
            "SELECT * FROM user_settings WHERE user_id = ?", (uid,)
        ).fetchone()
    if row is None:
        return {
            "user_id": uid,
            "llm_base_url": "",
            "llm_model": "",
            "search_provider": "",
            "scrape_interval_hours": 3,
            "gmail_sync_enabled": False,
            "gmail_sync_interval_hours": 6,
            "notify_recipient_email": "",
            "notify_new_jobs": False,
            "notify_draft_ready": False,
            "notify_scrape_error": False,
            "notify_gmail_proposals": False,
        }
    return {
        "user_id": str(row["user_id"]),
        "llm_base_url": str(row["llm_base_url"]),
        "llm_model": str(row["llm_model"]),
        "search_provider": str(row["search_provider"]),
        "scrape_interval_hours": int(row["scrape_interval_hours"]),
        "gmail_sync_enabled": bool(row["gmail_sync_enabled"]),
        "gmail_sync_interval_hours": int(row["gmail_sync_interval_hours"]),
        "notify_recipient_email": str(row["notify_recipient_email"]),
        "notify_new_jobs": bool(row["notify_new_jobs"]),
        "notify_draft_ready": bool(row["notify_draft_ready"]),
        "notify_scrape_error": bool(row["notify_scrape_error"]),
        "notify_gmail_proposals": bool(row["notify_gmail_proposals"]),
    }


def update_user_settings(root: Path, user_id: str, data: dict[str, Any]) -> dict[str, Any]:
    uid = validate_user_id(user_id)
    current = get_user_settings(root, uid)
    now = _utc_now()
    with _connect(root) as conn:
        conn.execute(
            """
            INSERT INTO user_settings (
                user_id, llm_base_url, llm_model, search_provider,
                scrape_interval_hours, gmail_sync_enabled, gmail_sync_interval_hours,
                notify_recipient_email, notify_new_jobs, notify_draft_ready,
                notify_scrape_error, notify_gmail_proposals, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                llm_base_url=excluded.llm_base_url,
                llm_model=excluded.llm_model,
                search_provider=excluded.search_provider,
                scrape_interval_hours=excluded.scrape_interval_hours,
                gmail_sync_enabled=excluded.gmail_sync_enabled,
                gmail_sync_interval_hours=excluded.gmail_sync_interval_hours,
                notify_recipient_email=excluded.notify_recipient_email,
                notify_new_jobs=excluded.notify_new_jobs,
                notify_draft_ready=excluded.notify_draft_ready,
                notify_scrape_error=excluded.notify_scrape_error,
                notify_gmail_proposals=excluded.notify_gmail_proposals,
                updated_at=excluded.updated_at
            """,
            (
                uid,
                str(data.get("llm_base_url", current["llm_base_url"]) or ""),
                str(data.get("llm_model", current["llm_model"]) or ""),
                str(data.get("search_provider", current["search_provider"]) or ""),
                int(data.get("scrape_interval_hours", current["scrape_interval_hours"])),
                1 if data.get("gmail_sync_enabled", current["gmail_sync_enabled"]) else 0,
                int(
                    data.get(
                        "gmail_sync_interval_hours", current["gmail_sync_interval_hours"]
                    )
                ),
                str(
                    data.get(
                        "notify_recipient_email", current["notify_recipient_email"]
                    )
                    or ""
                ),
                1 if data.get("notify_new_jobs", current["notify_new_jobs"]) else 0,
                1 if data.get("notify_draft_ready", current["notify_draft_ready"]) else 0,
                1 if data.get("notify_scrape_error", current["notify_scrape_error"]) else 0,
                1
                if data.get(
                    "notify_gmail_proposals", current["notify_gmail_proposals"]
                )
                else 0,
                now,
            ),
        )
    return get_user_settings(root, uid)


def delete_user_account(owner_root: Path, user_id: str) -> bool:
    """Permanently delete a user account and every tenant-scoped record and file."""
    uid = validate_user_id(user_id)
    with _connect(owner_root) as conn:
        existing = conn.execute(
            "SELECT id, is_owner FROM users WHERE id = ?", (uid,)
        ).fetchone()
        if existing is None:
            return False
        for table in (
            "invoices",
            "usage_monthly",
            "subscriptions",
            "documents",
            "notifications",
            "gmail_proposals",
            "extension_tokens",
            "applications",
            "scraped_jobs",
            "search_criteria",
            "profiles",
            "user_settings",
            "jobs_log",
            "interview_practice_attempts",
            "interview_mock_sessions",
            "interview_preps",
            "skill_gap_progress",
            "skill_gap_learning_plans",
            "skill_gap_analyses",
            "profile_expansions",
            "notion_connections",
        ):
            conn.execute(f"DELETE FROM {table} WHERE user_id = ?", (uid,))
        conn.execute("DELETE FROM users WHERE id = ?", (uid,))

    if uid != OWNER_USER_ID:
        tenant_dir = Path(owner_root) / "job_scraper" / "tenants" / uid
        shutil.rmtree(tenant_dir, ignore_errors=True)
    return True


def _row_to_interview_prep(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    payload = _json_loads(row["payload_json"], {})
    if not isinstance(payload, dict):
        payload = {}
    return {
        **payload,
        "user_id": str(row["user_id"]),
        "prep_key": str(row["prep_key"]),
        "app_id": str(row["app_id"]),
        "company": str(row["company"]),
        "role": str(row["role"]),
        "url": str(row["url"]),
        "stage": str(row["stage"]),
        "interview_date": str(row["interview_date"]),
        "interview_format": str(row["interview_format"]),
        "interviewers": str(row["interviewers"]),
        "posting_hash": str(row["posting_hash"]),
        "prep_file": str(row["prep_file"]),
        "notes": str(row["notes"] or ""),
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
    }

def update_interview_prep_notes(
    root: Path, user_id: str, prep_key: str, notes: str
) -> dict[str, Any] | None:
    uid = validate_user_id(user_id)
    key = str(prep_key or "").strip()
    if not key:
        return None
    cleaned = str(notes or "").strip()[:4000]
    with _connect(root) as conn:
        cursor = conn.execute(
            "UPDATE interview_preps SET notes = ? WHERE user_id = ? AND prep_key = ?",
            (cleaned, uid, key),
        )
        if cursor.rowcount == 0:
            return None
        row = conn.execute(
            "SELECT * FROM interview_preps WHERE user_id = ? AND prep_key = ?",
            (uid, key),
        ).fetchone()
    return _row_to_interview_prep(row)

def upsert_interview_prep(
    root: Path, user_id: str, prep: dict[str, Any]
) -> dict[str, Any]:
    """Persist or update interview prep material scoped strictly to *user_id* and *prep_key*."""
    uid = validate_user_id(user_id)
    prep_key = str(prep.get("prep_key") or "").strip()
    if not prep_key:
        raise ValueError("prep_key wajib diisi.")
    now = _utc_now()
    payload = dict(prep)
    with _connect(root) as conn:
        existing = conn.execute(
            "SELECT created_at FROM interview_preps WHERE user_id = ? AND prep_key = ?",
            (uid, prep_key),
        ).fetchone()
        created_at = str(existing["created_at"]) if existing else now
        conn.execute(
            """
            INSERT INTO interview_preps (
                user_id, prep_key, app_id, company, role, url, stage,
                interview_date, interview_format, interviewers,
                posting_hash, prep_file, payload_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, prep_key) DO UPDATE SET
                app_id=excluded.app_id,
                company=excluded.company,
                role=excluded.role,
                url=excluded.url,
                stage=excluded.stage,
                interview_date=excluded.interview_date,
                interview_format=excluded.interview_format,
                interviewers=excluded.interviewers,
                posting_hash=excluded.posting_hash,
                prep_file=excluded.prep_file,
                payload_json=excluded.payload_json,
                updated_at=excluded.updated_at
            """,
            (
                uid,
                prep_key,
                str(prep.get("app_id") or ""),
                str(prep.get("company") or ""),
                str(prep.get("role") or ""),
                str(prep.get("url") or ""),
                str(prep.get("stage") or "general"),
                str(prep.get("interview_date") or ""),
                str(prep.get("interview_format") or ""),
                str(prep.get("interviewers") or ""),
                str(prep.get("posting_hash") or ""),
                str(prep.get("prep_file") or ""),
                json.dumps(payload, ensure_ascii=False),
                created_at,
                now,
            ),
        )
        row = conn.execute(
            "SELECT * FROM interview_preps WHERE user_id = ? AND prep_key = ?",
            (uid, prep_key),
        ).fetchone()
    result = _row_to_interview_prep(row)
    assert result is not None
    return result


def get_interview_prep(
    root: Path, user_id: str, prep_key: str
) -> dict[str, Any] | None:
    uid = validate_user_id(user_id)
    key = str(prep_key or "").strip()
    if not key:
        return None
    with _connect(root) as conn:
        row = conn.execute(
            "SELECT * FROM interview_preps WHERE user_id = ? AND prep_key = ?",
            (uid, key),
        ).fetchone()
    return _row_to_interview_prep(row)


def list_interview_preps(root: Path, user_id: str) -> list[dict[str, Any]]:
    uid = validate_user_id(user_id)
    with _connect(root) as conn:
        rows = conn.execute(
            "SELECT * FROM interview_preps WHERE user_id = ? ORDER BY updated_at DESC",
            (uid,),
        ).fetchall()
    return [item for row in rows if (item := _row_to_interview_prep(row)) is not None]


def _row_to_practice_attempt(
    row: sqlite3.Row | None, *, attempt_number: int | None = None
) -> dict[str, Any] | None:
    if row is None:
        return None
    feedback = _json_loads(row["feedback_json"], {})
    if not isinstance(feedback, dict):
        feedback = {}
    out = {
        "id": str(row["id"]),
        "user_id": str(row["user_id"]),
        "prep_key": str(row["prep_key"]),
        "question_id": str(row["question_id"]),
        "question_category": str(row["question_category"]),
        "question_text": str(row["question_text"]),
        "mock_session_id": str(row["mock_session_id"]),
        "answer_text": str(row["answer_text"]),
        "overall_score": int(row["overall_score"]),
        "weakest_aspect": str(row["weakest_aspect"]),
        "feedback": feedback,
        "feedback_source": str(row["feedback_source"]),
        "is_best": bool(row["is_best"]),
        "created_at": str(row["created_at"]),
    }
    if attempt_number is not None:
        out["attempt_number"] = attempt_number
    return out


def create_practice_attempt(
    root: Path, user_id: str, data: dict[str, Any]
) -> dict[str, Any]:
    uid = validate_user_id(user_id)
    attempt_id = str(data.get("id") or f"prac-{secrets.token_hex(6)}")
    now = _utc_now()
    with _connect(root) as conn:
        conn.execute(
            """
            INSERT INTO interview_practice_attempts (
                id, user_id, prep_key, question_id, question_category, question_text,
                mock_session_id, answer_text, overall_score, weakest_aspect,
                feedback_json, feedback_source, is_best, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (
                attempt_id,
                uid,
                str(data.get("prep_key") or ""),
                str(data.get("question_id") or ""),
                str(data.get("question_category") or ""),
                str(data.get("question_text") or ""),
                str(data.get("mock_session_id") or ""),
                str(data.get("answer_text") or ""),
                int(data.get("overall_score") or 0),
                str(data.get("weakest_aspect") or ""),
                json.dumps(data.get("feedback") or {}, ensure_ascii=False),
                str(data.get("feedback_source") or "llm"),
                now,
            ),
        )
        count_row = conn.execute(
            """
            SELECT COUNT(*) FROM interview_practice_attempts
            WHERE user_id = ? AND prep_key = ? AND question_id = ?
            """,
            (uid, str(data.get("prep_key") or ""), str(data.get("question_id") or "")),
        ).fetchone()
        row = conn.execute(
            "SELECT * FROM interview_practice_attempts WHERE user_id = ? AND id = ?",
            (uid, attempt_id),
        ).fetchone()
    item = _row_to_practice_attempt(row, attempt_number=int(count_row[0]) if count_row else 1)
    assert item is not None
    return item


def get_practice_attempt(
    root: Path, user_id: str, attempt_id: str
) -> dict[str, Any] | None:
    uid = validate_user_id(user_id)
    with _connect(root) as conn:
        row = conn.execute(
            "SELECT * FROM interview_practice_attempts WHERE user_id = ? AND id = ?",
            (uid, str(attempt_id or "")),
        ).fetchone()
    return _row_to_practice_attempt(row)


def list_practice_attempts(
    root: Path,
    user_id: str,
    prep_key: str,
    *,
    question_id: str | None = None,
    mock_session_id: str | None = None,
) -> list[dict[str, Any]]:
    uid = validate_user_id(user_id)
    clauses = ["user_id = ?", "prep_key = ?"]
    params: list[Any] = [uid, str(prep_key or "")]
    if question_id is not None and question_id.strip():
        clauses.append("question_id = ?")
        params.append(question_id.strip())
    if mock_session_id is not None and mock_session_id.strip():
        clauses.append("mock_session_id = ?")
        params.append(mock_session_id.strip())
    sql = (
        "SELECT * FROM interview_practice_attempts "
        f"WHERE {' AND '.join(clauses)} "
        "ORDER BY created_at ASC, rowid ASC"
    )
    with _connect(root) as conn:
        rows = conn.execute(sql, tuple(params)).fetchall()
    per_q_counter: dict[str, int] = {}
    items: list[dict[str, Any]] = []
    for row in rows:
        qid = str(row["question_id"])
        per_q_counter[qid] = per_q_counter.get(qid, 0) + 1
        item = _row_to_practice_attempt(row, attempt_number=per_q_counter[qid])
        if item is not None:
            items.append(item)
    return items


def mark_best_practice_attempt(
    root: Path, user_id: str, attempt_id: str
) -> dict[str, Any] | None:
    uid = validate_user_id(user_id)
    with _connect(root) as conn:
        row = conn.execute(
            "SELECT * FROM interview_practice_attempts WHERE user_id = ? AND id = ?",
            (uid, str(attempt_id or "")),
        ).fetchone()
        if row is None:
            return None
        prep_key = str(row["prep_key"])
        question_id = str(row["question_id"])
        conn.execute(
            """
            UPDATE interview_practice_attempts
            SET is_best = 0
            WHERE user_id = ? AND prep_key = ? AND question_id = ?
            """,
            (uid, prep_key, question_id),
        )
        conn.execute(
            """
            UPDATE interview_practice_attempts
            SET is_best = 1
            WHERE user_id = ? AND id = ?
            """,
            (uid, str(attempt_id)),
        )
        updated = conn.execute(
            "SELECT * FROM interview_practice_attempts WHERE user_id = ? AND id = ?",
            (uid, str(attempt_id)),
        ).fetchone()
    return _row_to_practice_attempt(updated)


def _row_to_mock_session(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    q_order = _json_loads(row["question_order_json"], [])
    if not isinstance(q_order, list):
        q_order = []
    summary = _json_loads(row["summary_json"], {})
    if not isinstance(summary, dict):
        summary = {}
    return {
        "id": str(row["id"]),
        "user_id": str(row["user_id"]),
        "prep_key": str(row["prep_key"]),
        "order_mode": str(row["order_mode"]),
        "question_order": q_order,
        "current_index": int(row["current_index"]),
        "status": str(row["status"]),
        "summary": summary,
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
        "completed_at": row["completed_at"],
    }


def create_interview_mock_session(
    root: Path,
    user_id: str,
    *,
    prep_key: str,
    order_mode: str,
    question_order: list[dict[str, Any]],
) -> dict[str, Any]:
    uid = validate_user_id(user_id)
    session_id = f"mock-{secrets.token_hex(6)}"
    now = _utc_now()
    with _connect(root) as conn:
        conn.execute(
            """
            INSERT INTO interview_mock_sessions (
                id, user_id, prep_key, order_mode, question_order_json,
                current_index, status, summary_json, created_at, updated_at, completed_at
            ) VALUES (?, ?, ?, ?, ?, 0, 'in_progress', '{}', ?, ?, NULL)
            """,
            (
                session_id,
                uid,
                str(prep_key),
                str(order_mode or "sequential"),
                json.dumps(question_order, ensure_ascii=False),
                now,
                now,
            ),
        )
        row = conn.execute(
            "SELECT * FROM interview_mock_sessions WHERE user_id = ? AND id = ?",
            (uid, session_id),
        ).fetchone()
    item = _row_to_mock_session(row)
    assert item is not None
    return item


def get_interview_mock_session(
    root: Path, user_id: str, session_id: str
) -> dict[str, Any] | None:
    uid = validate_user_id(user_id)
    with _connect(root) as conn:
        row = conn.execute(
            "SELECT * FROM interview_mock_sessions WHERE user_id = ? AND id = ?",
            (uid, str(session_id or "")),
        ).fetchone()
    return _row_to_mock_session(row)


def _row_to_skill_gap(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    payload = _json_loads(row["payload_json"], {})
    if not isinstance(payload, dict):
        payload = {}
    summary = _json_loads(row["summary_json"], {})
    gaps = _json_loads(row["gaps_json"], [])
    matched = _json_loads(row["matched_skills_json"], [])
    return {
        **payload,
        "user_id": str(row["user_id"]),
        "gap_key": str(row["gap_key"]),
        "app_id": str(row["app_id"]),
        "company": str(row["company"]),
        "role": str(row["role"]),
        "url": str(row["url"]),
        "posting_hash": str(row["posting_hash"]),
        "profile_version": int(row["profile_version"]),
        "analysis_source": str(row["analysis_source"]),
        "summary": summary if isinstance(summary, dict) else {},
        "gaps": gaps if isinstance(gaps, list) else [],
        "matched_skills": matched if isinstance(matched, list) else [],
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
    }


def upsert_skill_gap_analysis(
    root: Path, user_id: str, data: dict[str, Any]
) -> dict[str, Any]:
    uid = validate_user_id(user_id)
    gap_key = str(data.get("gap_key") or "").strip()
    if not gap_key:
        raise ValueError("gap_key wajib diisi.")
    now = _utc_now()
    payload = dict(data)
    with _connect(root) as conn:
        existing = conn.execute(
            "SELECT created_at FROM skill_gap_analyses WHERE user_id = ? AND gap_key = ?",
            (uid, gap_key),
        ).fetchone()
        created_at = str(existing["created_at"]) if existing else now
        conn.execute(
            """
            INSERT INTO skill_gap_analyses (
                user_id, gap_key, app_id, company, role, url, posting_hash,
                profile_version, analysis_source, summary_json, gaps_json,
                matched_skills_json, payload_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, gap_key) DO UPDATE SET
                app_id=excluded.app_id,
                company=excluded.company,
                role=excluded.role,
                url=excluded.url,
                posting_hash=excluded.posting_hash,
                profile_version=excluded.profile_version,
                analysis_source=excluded.analysis_source,
                summary_json=excluded.summary_json,
                gaps_json=excluded.gaps_json,
                matched_skills_json=excluded.matched_skills_json,
                payload_json=excluded.payload_json,
                updated_at=excluded.updated_at
            """,
            (
                uid,
                gap_key,
                str(data.get("app_id") or ""),
                str(data.get("company") or ""),
                str(data.get("role") or ""),
                str(data.get("url") or ""),
                str(data.get("posting_hash") or ""),
                int(data.get("profile_version") or 1),
                str(data.get("analysis_source") or "llm"),
                json.dumps(data.get("summary") or {}, ensure_ascii=False),
                json.dumps(data.get("gaps") or [], ensure_ascii=False),
                json.dumps(data.get("matched_skills") or [], ensure_ascii=False),
                json.dumps(payload, ensure_ascii=False),
                created_at,
                now,
            ),
        )
        row = conn.execute(
            "SELECT * FROM skill_gap_analyses WHERE user_id = ? AND gap_key = ?",
            (uid, gap_key),
        ).fetchone()
    item = _row_to_skill_gap(row)
    assert item is not None
    return item


def get_skill_gap_analysis(
    root: Path, user_id: str, gap_key: str
) -> dict[str, Any] | None:
    uid = validate_user_id(user_id)
    key = str(gap_key or "").strip()
    if not key:
        return None
    with _connect(root) as conn:
        row = conn.execute(
            "SELECT * FROM skill_gap_analyses WHERE user_id = ? AND gap_key = ?",
            (uid, key),
        ).fetchone()
    return _row_to_skill_gap(row)


def list_skill_gap_analyses(root: Path, user_id: str) -> list[dict[str, Any]]:
    uid = validate_user_id(user_id)
    with _connect(root) as conn:
        rows = conn.execute(
            "SELECT * FROM skill_gap_analyses WHERE user_id = ? ORDER BY updated_at DESC",
            (uid,),
        ).fetchall()
    return [item for row in rows if (item := _row_to_skill_gap(row)) is not None]


LEARNING_PROGRESS_STATUSES = ("belum_mulai", "sedang_dipelajari", "selesai")


def _row_to_learning_plan(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    items = _json_loads(row["items_json"], [])
    return {
        "user_id": str(row["user_id"]),
        "gap_key": str(row["gap_key"]),
        "plan_source": str(row["plan_source"]),
        "items": items if isinstance(items, list) else [],
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
    }


def upsert_learning_plan(
    root: Path,
    user_id: str,
    *,
    gap_key: str,
    plan_source: str,
    items: list[dict[str, Any]],
) -> dict[str, Any]:
    uid = validate_user_id(user_id)
    key = str(gap_key or "").strip()
    if not key:
        raise ValueError("gap_key wajib diisi.")
    now = _utc_now()
    with _connect(root) as conn:
        existing = conn.execute(
            "SELECT created_at FROM skill_gap_learning_plans WHERE user_id = ? AND gap_key = ?",
            (uid, key),
        ).fetchone()
        created_at = str(existing["created_at"]) if existing else now
        conn.execute(
            """
            INSERT INTO skill_gap_learning_plans (
                user_id, gap_key, plan_source, items_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, gap_key) DO UPDATE SET
                plan_source=excluded.plan_source,
                items_json=excluded.items_json,
                updated_at=excluded.updated_at
            """,
            (
                uid,
                key,
                str(plan_source or "llm"),
                json.dumps(items, ensure_ascii=False),
                created_at,
                now,
            ),
        )
        row = conn.execute(
            "SELECT * FROM skill_gap_learning_plans WHERE user_id = ? AND gap_key = ?",
            (uid, key),
        ).fetchone()
    plan = _row_to_learning_plan(row)
    assert plan is not None
    return plan


def get_learning_plan(
    root: Path, user_id: str, gap_key: str
) -> dict[str, Any] | None:
    uid = validate_user_id(user_id)
    key = str(gap_key or "").strip()
    if not key:
        return None
    with _connect(root) as conn:
        row = conn.execute(
            "SELECT * FROM skill_gap_learning_plans WHERE user_id = ? AND gap_key = ?",
            (uid, key),
        ).fetchone()
    return _row_to_learning_plan(row)


def set_skill_gap_progress(
    root: Path,
    user_id: str,
    *,
    gap_key: str,
    skill_key: str,
    skill_name: str,
    status: str,
) -> dict[str, Any]:
    uid = validate_user_id(user_id)
    gkey = str(gap_key or "").strip()
    skey = str(skill_key or "").strip()
    norm_status = str(status or "").strip().lower()
    if norm_status not in LEARNING_PROGRESS_STATUSES:
        raise ValueError(
            "Status belajar tidak valid (pilih: belum_mulai, sedang_dipelajari, selesai)."
        )
    if not gkey or not skey:
        raise ValueError("gap_key dan skill_key wajib diisi.")
    now = _utc_now()
    with _connect(root) as conn:
        conn.execute(
            """
            INSERT INTO skill_gap_progress (
                user_id, gap_key, skill_key, skill_name, status, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, gap_key, skill_key) DO UPDATE SET
                skill_name=excluded.skill_name,
                status=excluded.status,
                updated_at=excluded.updated_at
            """,
            (uid, gkey, skey, str(skill_name or skey), norm_status, now),
        )
        row = conn.execute(
            """
            SELECT * FROM skill_gap_progress
            WHERE user_id = ? AND gap_key = ? AND skill_key = ?
            """,
            (uid, gkey, skey),
        ).fetchone()
    return {
        "user_id": str(row["user_id"]),
        "gap_key": str(row["gap_key"]),
        "skill_key": str(row["skill_key"]),
        "skill_name": str(row["skill_name"]),
        "status": str(row["status"]),
        "updated_at": str(row["updated_at"]),
    }


def list_skill_gap_progress(
    root: Path, user_id: str, gap_key: str
) -> dict[str, dict[str, Any]]:
    uid = validate_user_id(user_id)
    gkey = str(gap_key or "").strip()
    if not gkey:
        return {}
    with _connect(root) as conn:
        rows = conn.execute(
            "SELECT * FROM skill_gap_progress WHERE user_id = ? AND gap_key = ?",
            (uid, gkey),
        ).fetchall()
    return {
        str(row["skill_key"]): {
            "skill_key": str(row["skill_key"]),
            "skill_name": str(row["skill_name"]),
            "status": str(row["status"]),
            "updated_at": str(row["updated_at"]),
        }
        for row in rows
    }


def list_interview_mock_sessions(
    root: Path, user_id: str, prep_key: str | None = None
) -> list[dict[str, Any]]:
    uid = validate_user_id(user_id)
    with _connect(root) as conn:
        if prep_key:
            rows = conn.execute(
                """
                SELECT * FROM interview_mock_sessions
                WHERE user_id = ? AND prep_key = ?
                ORDER BY created_at DESC, rowid DESC
                """,
                (uid, prep_key),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM interview_mock_sessions WHERE user_id = ? ORDER BY created_at DESC, rowid DESC",
                (uid,),
            ).fetchall()
    return [item for row in rows if (item := _row_to_mock_session(row)) is not None]


def update_interview_mock_session(
    root: Path,
    user_id: str,
    session_id: str,
    *,
    current_index: int,
    status: str,
    summary: dict[str, Any] | None = None,
    completed_at: str | None = None,
) -> dict[str, Any] | None:
    uid = validate_user_id(user_id)
    now = _utc_now()
    with _connect(root) as conn:
        conn.execute(
            """
            UPDATE interview_mock_sessions
            SET current_index = ?,
                status = ?,
                summary_json = ?,
                updated_at = ?,
                completed_at = ?
            WHERE user_id = ? AND id = ?
            """,
            (
                int(current_index),
                str(status),
                json.dumps(summary or {}, ensure_ascii=False),
                now,
                completed_at,
                uid,
                str(session_id),
            ),
        )
        row = conn.execute(
            "SELECT * FROM interview_mock_sessions WHERE user_id = ? AND id = ?",
            (uid, str(session_id)),
        ).fetchone()
    return _row_to_mock_session(row)


def _row_to_skill_gap(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    payload = _json_loads(row["payload_json"], {})
    if not isinstance(payload, dict):
        payload = {}
    summary = _json_loads(row["summary_json"], {})
    gaps = _json_loads(row["gaps_json"], [])
    matched = _json_loads(row["matched_skills_json"], [])
    return {
        **payload,
        "user_id": str(row["user_id"]),
        "gap_key": str(row["gap_key"]),
        "app_id": str(row["app_id"]),
        "company": str(row["company"]),
        "role": str(row["role"]),
        "url": str(row["url"]),
        "posting_hash": str(row["posting_hash"]),
        "profile_version": int(row["profile_version"]),
        "analysis_source": str(row["analysis_source"]),
        "summary": summary if isinstance(summary, dict) else {},
        "gaps": gaps if isinstance(gaps, list) else [],
        "matched_skills": matched if isinstance(matched, list) else [],
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
    }


def upsert_skill_gap_analysis(
    root: Path, user_id: str, data: dict[str, Any]
) -> dict[str, Any]:
    uid = validate_user_id(user_id)
    gap_key = str(data.get("gap_key") or "").strip()
    if not gap_key:
        raise ValueError("gap_key wajib diisi.")
    now = _utc_now()
    payload = dict(data)
    with _connect(root) as conn:
        existing = conn.execute(
            "SELECT created_at FROM skill_gap_analyses WHERE user_id = ? AND gap_key = ?",
            (uid, gap_key),
        ).fetchone()
        created_at = str(existing["created_at"]) if existing else now
        conn.execute(
            """
            INSERT INTO skill_gap_analyses (
                user_id, gap_key, app_id, company, role, url, posting_hash,
                profile_version, analysis_source, summary_json, gaps_json,
                matched_skills_json, payload_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, gap_key) DO UPDATE SET
                app_id=excluded.app_id,
                company=excluded.company,
                role=excluded.role,
                url=excluded.url,
                posting_hash=excluded.posting_hash,
                profile_version=excluded.profile_version,
                analysis_source=excluded.analysis_source,
                summary_json=excluded.summary_json,
                gaps_json=excluded.gaps_json,
                matched_skills_json=excluded.matched_skills_json,
                payload_json=excluded.payload_json,
                updated_at=excluded.updated_at
            """,
            (
                uid,
                gap_key,
                str(data.get("app_id") or ""),
                str(data.get("company") or ""),
                str(data.get("role") or ""),
                str(data.get("url") or ""),
                str(data.get("posting_hash") or ""),
                int(data.get("profile_version") or 1),
                str(data.get("analysis_source") or "llm"),
                json.dumps(data.get("summary") or {}, ensure_ascii=False),
                json.dumps(data.get("gaps") or [], ensure_ascii=False),
                json.dumps(data.get("matched_skills") or [], ensure_ascii=False),
                json.dumps(payload, ensure_ascii=False),
                created_at,
                now,
            ),
        )
        row = conn.execute(
            "SELECT * FROM skill_gap_analyses WHERE user_id = ? AND gap_key = ?",
            (uid, gap_key),
        ).fetchone()
    item = _row_to_skill_gap(row)
    assert item is not None
    return item


def get_skill_gap_analysis(
    root: Path, user_id: str, gap_key: str
) -> dict[str, Any] | None:
    uid = validate_user_id(user_id)
    key = str(gap_key or "").strip()
    if not key:
        return None
    with _connect(root) as conn:
        row = conn.execute(
            "SELECT * FROM skill_gap_analyses WHERE user_id = ? AND gap_key = ?",
            (uid, key),
        ).fetchone()
    return _row_to_skill_gap(row)


def list_skill_gap_analyses(root: Path, user_id: str) -> list[dict[str, Any]]:
    uid = validate_user_id(user_id)
    with _connect(root) as conn:
        rows = conn.execute(
            "SELECT * FROM skill_gap_analyses WHERE user_id = ? ORDER BY updated_at DESC",
            (uid,),
        ).fetchall()
    return [item for row in rows if (item := _row_to_skill_gap(row)) is not None]


LEARNING_PROGRESS_STATUSES = ("belum_mulai", "sedang_dipelajari", "selesai")


def _row_to_learning_plan(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    items = _json_loads(row["items_json"], [])
    return {
        "user_id": str(row["user_id"]),
        "gap_key": str(row["gap_key"]),
        "plan_source": str(row["plan_source"]),
        "items": items if isinstance(items, list) else [],
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
    }


def upsert_learning_plan(
    root: Path,
    user_id: str,
    *,
    gap_key: str,
    plan_source: str,
    items: list[dict[str, Any]],
) -> dict[str, Any]:
    uid = validate_user_id(user_id)
    key = str(gap_key or "").strip()
    if not key:
        raise ValueError("gap_key wajib diisi.")
    now = _utc_now()
    with _connect(root) as conn:
        existing = conn.execute(
            "SELECT created_at FROM skill_gap_learning_plans WHERE user_id = ? AND gap_key = ?",
            (uid, key),
        ).fetchone()
        created_at = str(existing["created_at"]) if existing else now
        conn.execute(
            """
            INSERT INTO skill_gap_learning_plans (
                user_id, gap_key, plan_source, items_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, gap_key) DO UPDATE SET
                plan_source=excluded.plan_source,
                items_json=excluded.items_json,
                updated_at=excluded.updated_at
            """,
            (
                uid,
                key,
                str(plan_source or "llm"),
                json.dumps(items, ensure_ascii=False),
                created_at,
                now,
            ),
        )
        row = conn.execute(
            "SELECT * FROM skill_gap_learning_plans WHERE user_id = ? AND gap_key = ?",
            (uid, key),
        ).fetchone()
    plan = _row_to_learning_plan(row)
    assert plan is not None
    return plan


def get_learning_plan(
    root: Path, user_id: str, gap_key: str
) -> dict[str, Any] | None:
    uid = validate_user_id(user_id)
    key = str(gap_key or "").strip()
    if not key:
        return None
    with _connect(root) as conn:
        row = conn.execute(
            "SELECT * FROM skill_gap_learning_plans WHERE user_id = ? AND gap_key = ?",
            (uid, key),
        ).fetchone()
    return _row_to_learning_plan(row)


def set_skill_gap_progress(
    root: Path,
    user_id: str,
    *,
    gap_key: str,
    skill_key: str,
    skill_name: str,
    status: str,
) -> dict[str, Any]:
    uid = validate_user_id(user_id)
    gkey = str(gap_key or "").strip()
    skey = str(skill_key or "").strip()
    norm_status = str(status or "").strip().lower()
    if norm_status not in LEARNING_PROGRESS_STATUSES:
        raise ValueError(
            "Status belajar tidak valid (pilih: belum_mulai, sedang_dipelajari, selesai)."
        )
    if not gkey or not skey:
        raise ValueError("gap_key dan skill_key wajib diisi.")
    now = _utc_now()
    with _connect(root) as conn:
        conn.execute(
            """
            INSERT INTO skill_gap_progress (
                user_id, gap_key, skill_key, skill_name, status, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, gap_key, skill_key) DO UPDATE SET
                skill_name=excluded.skill_name,
                status=excluded.status,
                updated_at=excluded.updated_at
            """,
            (uid, gkey, skey, str(skill_name or skey), norm_status, now),
        )
        row = conn.execute(
            """
            SELECT * FROM skill_gap_progress
            WHERE user_id = ? AND gap_key = ? AND skill_key = ?
            """,
            (uid, gkey, skey),
        ).fetchone()
    return {
        "user_id": str(row["user_id"]),
        "gap_key": str(row["gap_key"]),
        "skill_key": str(row["skill_key"]),
        "skill_name": str(row["skill_name"]),
        "status": str(row["status"]),
        "updated_at": str(row["updated_at"]),
    }


def list_skill_gap_progress(
    root: Path, user_id: str, gap_key: str
) -> dict[str, dict[str, Any]]:
    uid = validate_user_id(user_id)
    gkey = str(gap_key or "").strip()
    if not gkey:
        return {}
    with _connect(root) as conn:
        rows = conn.execute(
            "SELECT * FROM skill_gap_progress WHERE user_id = ? AND gap_key = ?",
            (uid, gkey),
        ).fetchall()
    return {
        str(row["skill_key"]): {
            "skill_key": str(row["skill_key"]),
            "skill_name": str(row["skill_name"]),
            "status": str(row["status"]),
            "updated_at": str(row["updated_at"]),
        }
        for row in rows
    }


EXPANSION_STATUSES = ("pending_review", "applied", "skipped")


def _row_to_expansion(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "user_id": str(row["user_id"]),
        "id": str(row["id"]),
        "status": str(row["status"]),
        "sources": _json_loads(row["sources_json"], []),
        "skipped_sources": _json_loads(row["skipped_sources_json"], []),
        "competency_map": _json_loads(row["competency_map_json"], []),
        "summary_report": _json_loads(row["summary_report_json"], {}),
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
    }


def create_profile_expansion(
    root: Path,
    user_id: str,
    *,
    run_id: str | None = None,
    sources: list[dict[str, Any]],
    skipped_sources: list[dict[str, Any]],
    competency_map: list[dict[str, Any]],
    status: str = "pending_review",
    summary_report: dict[str, Any] | None = None,
) -> dict[str, Any]:
    uid = validate_user_id(user_id)
    if status not in EXPANSION_STATUSES:
        raise ValueError("Status expansion tidak valid.")
    eid = str(run_id or f"exp-{secrets.token_hex(6)}").strip()[:80]
    now = _utc_now()
    with _connect(root) as conn:
        conn.execute(
            """
            INSERT INTO profile_expansions (
                user_id, id, status, sources_json, skipped_sources_json,
                competency_map_json, summary_report_json, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, id) DO UPDATE SET
                status=excluded.status,
                sources_json=excluded.sources_json,
                skipped_sources_json=excluded.skipped_sources_json,
                competency_map_json=excluded.competency_map_json,
                summary_report_json=excluded.summary_report_json,
                updated_at=excluded.updated_at
            """,
            (
                uid,
                eid,
                status,
                json.dumps(list(sources or []), ensure_ascii=False),
                json.dumps(list(skipped_sources or []), ensure_ascii=False),
                json.dumps(list(competency_map or []), ensure_ascii=False),
                json.dumps(dict(summary_report or {}), ensure_ascii=False),
                now,
                now,
            ),
        )
        row = conn.execute(
            "SELECT * FROM profile_expansions WHERE user_id = ? AND id = ?",
            (uid, eid),
        ).fetchone()
    result = _row_to_expansion(row)
    assert result is not None
    return result


def get_profile_expansion(
    root: Path, user_id: str, run_id: str
) -> dict[str, Any] | None:
    uid = validate_user_id(user_id)
    eid = str(run_id or "").strip()
    if not eid:
        return None
    with _connect(root) as conn:
        row = conn.execute(
            "SELECT * FROM profile_expansions WHERE user_id = ? AND id = ?",
            (uid, eid),
        ).fetchone()
    return _row_to_expansion(row)


def get_latest_profile_expansion(
    root: Path, user_id: str
) -> dict[str, Any] | None:
    uid = validate_user_id(user_id)
    with _connect(root) as conn:
        row = conn.execute(
            """
            SELECT * FROM profile_expansions
            WHERE user_id = ?
            ORDER BY updated_at DESC, rowid DESC
            LIMIT 1
            """,
            (uid,),
        ).fetchone()
    return _row_to_expansion(row)


def list_profile_expansions(root: Path, user_id: str) -> list[dict[str, Any]]:
    uid = validate_user_id(user_id)
    with _connect(root) as conn:
        rows = conn.execute(
            """
            SELECT * FROM profile_expansions
            WHERE user_id = ?
            ORDER BY updated_at DESC, rowid DESC
            """,
            (uid,),
        ).fetchall()
    return [r for r in (_row_to_expansion(row) for row in rows) if r is not None]


def update_profile_expansion(
    root: Path,
    user_id: str,
    run_id: str,
    *,
    status: str,
    competency_map: list[dict[str, Any]] | None = None,
    summary_report: dict[str, Any] | None = None,
) -> dict[str, Any]:
    uid = validate_user_id(user_id)
    eid = str(run_id or "").strip()
    if status not in EXPANSION_STATUSES:
        raise ValueError("Status expansion tidak valid.")
    existing = get_profile_expansion(root, uid, eid)
    if existing is None:
        raise KeyError("Sesi expand profil tidak ditemukan.")
    now = _utc_now()
    new_map = (
        list(competency_map)
        if competency_map is not None
        else list(existing["competency_map"])
    )
    new_report = (
        dict(summary_report)
        if summary_report is not None
        else dict(existing["summary_report"])
    )
    with _connect(root) as conn:
        conn.execute(
            """
            UPDATE profile_expansions
            SET status = ?, competency_map_json = ?, summary_report_json = ?, updated_at = ?
            WHERE user_id = ? AND id = ?
            """,
            (
                status,
                json.dumps(new_map, ensure_ascii=False),
                json.dumps(new_report, ensure_ascii=False),
                now,
                uid,
                eid,
            ),
        )
        row = conn.execute(
            "SELECT * FROM profile_expansions WHERE user_id = ? AND id = ?",
            (uid, eid),
        ).fetchone()
    result = _row_to_expansion(row)
    assert result is not None
    return result


NOTION_CONNECTION_STATUSES = ("disconnected", "connected")


def _row_to_notion_connection(
    row: sqlite3.Row | None, *, user_id: str
) -> dict[str, Any]:
    if row is None:
        return {
            "user_id": user_id,
            "provider_mode": "dummy",
            "status": "disconnected",
            "connected": False,
            "is_dummy": True,
            "token_placeholder": "DUMMY",
            "database_id": "DUMMY",
            "workspace_name": "",
            "databases": [],
            "last_sync_at": None,
            "last_sync_count": 0,
            "last_sync_status": "never",
            "last_sync_error": "",
            "synced_rows": [],
            "connected_at": None,
            "disconnected_at": None,
            "updated_at": None,
        }
    status = str(row["status"] or "disconnected")
    return {
        "user_id": str(row["user_id"]),
        "provider_mode": str(row["provider_mode"] or "dummy"),
        "status": status,
        "connected": status == "connected",
        "is_dummy": bool(row["is_dummy"]),
        "token_placeholder": str(row["token_placeholder"] or "DUMMY"),
        "database_id": str(row["database_id"] or "DUMMY"),
        "workspace_name": str(row["workspace_name"] or ""),
        "databases": _json_loads(row["databases_json"], []),
        "last_sync_at": row["last_sync_at"],
        "last_sync_count": int(row["last_sync_count"] or 0),
        "last_sync_status": str(row["last_sync_status"] or "never"),
        "last_sync_error": str(row["last_sync_error"] or ""),
        "synced_rows": _json_loads(row["synced_rows_json"], []),
        "connected_at": row["connected_at"],
        "disconnected_at": row["disconnected_at"],
        "updated_at": str(row["updated_at"]),
    }


def get_notion_connection(root: Path, user_id: str) -> dict[str, Any]:
    uid = validate_user_id(user_id)
    with _connect(root) as conn:
        row = conn.execute(
            "SELECT * FROM notion_connections WHERE user_id = ?", (uid,)
        ).fetchone()
    return _row_to_notion_connection(row, user_id=uid)


def upsert_notion_connection(
    root: Path,
    user_id: str,
    *,
    status: str,
    provider_mode: str = "dummy",
    is_dummy: bool = True,
    token_placeholder: str = "DUMMY",
    database_id: str = "DUMMY",
    workspace_name: str = "",
    databases: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    uid = validate_user_id(user_id)
    norm_status = str(status or "").strip().lower()
    if norm_status not in NOTION_CONNECTION_STATUSES:
        raise ValueError("Status koneksi Notion tidak valid.")
    now = _utc_now()
    existing = get_notion_connection(root, uid)
    connected_at = now if norm_status == "connected" else existing.get("connected_at")
    disconnected_at = (
        now if norm_status == "disconnected" else existing.get("disconnected_at")
    )
    safe_token = "DUMMY" if is_dummy else (str(token_placeholder or "DUMMY").strip()[:64] or "DUMMY")
    safe_db_id = str(database_id or "DUMMY").strip()[:120] or "DUMMY"
    with _connect(root) as conn:
        conn.execute(
            """
            INSERT INTO notion_connections (
                user_id, provider_mode, status, is_dummy,
                token_placeholder, database_id, workspace_name,
                databases_json, connected_at, disconnected_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                provider_mode=excluded.provider_mode,
                status=excluded.status,
                is_dummy=excluded.is_dummy,
                token_placeholder=excluded.token_placeholder,
                database_id=excluded.database_id,
                workspace_name=excluded.workspace_name,
                databases_json=excluded.databases_json,
                connected_at=excluded.connected_at,
                disconnected_at=excluded.disconnected_at,
                updated_at=excluded.updated_at
            """,
            (
                uid,
                str(provider_mode or "dummy").strip()[:40] or "dummy",
                norm_status,
                1 if is_dummy else 0,
                safe_token,
                safe_db_id,
                str(workspace_name or "").strip()[:160],
                json.dumps(list(databases or []), ensure_ascii=False),
                connected_at,
                disconnected_at,
                now,
            ),
        )
        row = conn.execute(
            "SELECT * FROM notion_connections WHERE user_id = ?", (uid,)
        ).fetchone()
    return _row_to_notion_connection(row, user_id=uid)


def record_notion_sync_result(
    root: Path,
    user_id: str,
    *,
    sync_status: str,
    synced_count: int = 0,
    sync_error: str = "",
    synced_rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Persist per-user manual Notion sync status (timestamp, item count, error, dummy rows)."""
    uid = validate_user_id(user_id)
    norm_status = str(sync_status or "").strip().lower()
    if norm_status not in {"ok", "error"}:
        raise ValueError("Status sinkronisasi Notion tidak valid (gunakan ok atau error).")
    now = _utc_now()
    existing = get_notion_connection(root, uid)
    rows_to_store = (
        list(synced_rows)
        if synced_rows is not None
        else list(existing.get("synced_rows") or [])
    )
    with _connect(root) as conn:
        conn.execute(
            """
            INSERT INTO notion_connections (
                user_id, provider_mode, status, is_dummy,
                token_placeholder, database_id, workspace_name,
                databases_json, last_sync_at, last_sync_count,
                last_sync_status, last_sync_error, synced_rows_json,
                connected_at, disconnected_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                last_sync_at=excluded.last_sync_at,
                last_sync_count=excluded.last_sync_count,
                last_sync_status=excluded.last_sync_status,
                last_sync_error=excluded.last_sync_error,
                synced_rows_json=excluded.synced_rows_json,
                updated_at=excluded.updated_at
            """,
            (
                uid,
                existing["provider_mode"],
                existing["status"],
                1 if existing["is_dummy"] else 0,
                existing["token_placeholder"],
                existing["database_id"],
                existing["workspace_name"],
                json.dumps(existing["databases"], ensure_ascii=False),
                now,
                max(0, int(synced_count)),
                norm_status,
                str(sync_error or "").strip()[:500],
                json.dumps(rows_to_store, ensure_ascii=False),
                existing.get("connected_at"),
                existing.get("disconnected_at"),
                now,
            ),
        )
        row = conn.execute(
            "SELECT * FROM notion_connections WHERE user_id = ?", (uid,)
        ).fetchone()
    return _row_to_notion_connection(row, user_id=uid)


def set_dummy_notion_rows(
    root: Path,
    user_id: str,
    rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Replace dummy Notion-side rows for *user_id* without touching portal applications."""
    uid = validate_user_id(user_id)
    now = _utc_now()
    existing = get_notion_connection(root, uid)
    with _connect(root) as conn:
        conn.execute(
            """
            INSERT INTO notion_connections (
                user_id, provider_mode, status, is_dummy,
                token_placeholder, database_id, workspace_name,
                databases_json, last_sync_at, last_sync_count,
                last_sync_status, last_sync_error, synced_rows_json,
                connected_at, disconnected_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                synced_rows_json=excluded.synced_rows_json,
                updated_at=excluded.updated_at
            """,
            (
                uid,
                existing["provider_mode"],
                existing["status"],
                1 if existing["is_dummy"] else 0,
                existing["token_placeholder"],
                existing["database_id"],
                existing["workspace_name"],
                json.dumps(existing["databases"], ensure_ascii=False),
                existing.get("last_sync_at"),
                int(existing.get("last_sync_count") or 0),
                existing.get("last_sync_status") or "never",
                existing.get("last_sync_error") or "",
                json.dumps(list(rows or []), ensure_ascii=False),
                existing.get("connected_at"),
                existing.get("disconnected_at"),
                now,
            ),
        )
        row = conn.execute(
            "SELECT * FROM notion_connections WHERE user_id = ?", (uid,)
        ).fetchone()
    return _row_to_notion_connection(row, user_id=uid)
