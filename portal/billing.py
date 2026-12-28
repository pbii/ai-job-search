"""SaaS plans, monthly usage metering, quota enforcement, and subscription billing.

Aturan perubahan paket:
- **Upgrade (Gratis -> Pro):** berlaku langsung seketika; kuota lamaran dan batas
  refresh scrape langsung naik sesuai paket Pro, dan lamaran yang sempat antre
  karena kuota langsung dibuka kembali untuk diproses user.
- **Downgrade (Pro -> Gratis) & Cancel:** berlaku pada akhir periode berjalan
  (``current_period_end``); akses Pro tetap aktif hingga periode selesai, lalu
  otomatis turun ke paket Gratis.
- **Trial:** user baru mendapat trial paket Pro 7 hari tanpa kartu kredit;
  setelah ``trial_ends_at`` terlewati tanpa upgrade berbayar, otomatis turun
  ke paket Gratis.
"""

from __future__ import annotations

import copy
import json
import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import payment_gateway, saas_db
from .errors import UsageLimitError

PLANS_FILE = Path(__file__).resolve().parent / "plans.json"

UPGRADE_POLICY = (
    "Upgrades apply immediately: application quota and scrape refresh limits "
    "switch to Pro right away."
)
DOWNGRADE_POLICY = (
    "Downgrades and cancellations take effect at the end of the current period: "
    "Pro access stays active until then, then reverts to Free."
)

_FALLBACK_PLANS: dict[str, dict[str, Any]] = {
    "free": {
        "id": "free",
        "name": "Free",
        "monthly_price_idr": 0,
        "monthly_applications_limit": 5,
        "monthly_scrapes_limit": 20,
        "monthly_llm_tokens_limit": 50000,
        "portal_sources_limit": 1,
        "scrape_interval_hours": 8,
        "trial_days": 0,
        "description": "5 applications/month, 1 job source, scrape every 8h.",
    },
    "pro": {
        "id": "pro",
        "name": "Pro",
        # TODO(pricing): Tetapkan monthly_price_idr paket Pro di portal/plans.json
        # setelah hitungan HPP LLM + SERP per lamaran final (rencana §3.11/§5).
        "monthly_price_idr": None,
        "monthly_applications_limit": 50,
        "monthly_scrapes_limit": 300,
        "monthly_llm_tokens_limit": 500000,
        "portal_sources_limit": None,
        "scrape_interval_hours": 2,
        "trial_days": 7,
        "description": "50 applications/month, all job sources, scrape every 2h.",
    },
}


def format_plan_price(plan: dict[str, Any]) -> dict[str, Any]:
    """Format a plan's IDR price from data; returns 'Coming soon' when unset."""
    # TODO(pricing): Begitu monthly_price_idr diisi di portal/plans.json,
    # tampilan harga di /pricing, /, dan /billing otomatis berubah tanpa ubah kode.
    raw = plan.get("monthly_price_idr")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return {
            "amount_idr": None,
            "is_free": False,
            "is_tbd": True,
            "display": "Coming soon",
            "short_display": "Coming soon",
            "note": "Final pricing pending LLM and SERP cost modeling.",
        }
    amount = max(0, int(raw))
    if amount == 0:
        return {
            "amount_idr": 0,
            "is_free": True,
            "is_tbd": False,
            "display": "Rp 0 / month",
            "short_display": "Free",
            "note": "Free forever, no credit card required.",
        }
    formatted = f"{amount:,}".replace(",", ".")
    return {
        "amount_idr": amount,
        "is_free": False,
        "is_tbd": False,
        "display": f"Rp {formatted} / month",
        "short_display": f"Rp {formatted}",
        "note": "Billed monthly.",
    }


def format_portal_sources_label(limit: Any) -> str:
    """Describe portal source count dynamically from plan data."""
    if limit is None:
        return "All job sources"
    count = max(1, int(limit))
    if count == 1:
        return "1 job source"
    return f"{count} job sources"


def build_pricing_context(plans_path: str | Path | None = None) -> dict[str, Any]:
    """Build template-ready pricing and comparison data directly from plans.json."""
    plans = load_plans(plans_path)
    free_plan = plans["free"]
    pro_plan = plans["pro"]
    free_price = format_plan_price(free_plan)
    pro_price = format_plan_price(pro_plan)
    free_sources = format_portal_sources_label(free_plan.get("portal_sources_limit"))
    pro_sources = format_portal_sources_label(pro_plan.get("portal_sources_limit"))
    trial_days = int(pro_plan.get("trial_days") or 0)
    return {
        "plans": plans,
        "free": {
            **free_plan,
            "price": free_price,
            "sources_label": free_sources,
        },
        "pro": {
            **pro_plan,
            "price": pro_price,
            "sources_label": pro_sources,
            "trial_days": trial_days,
        },
        "comparison_rows": [
            {
                "label": "Monthly price",
                "free": free_price["display"],
                "pro": pro_price["display"],
            },
            {
                "label": "Monthly applications",
                "free": f"{int(free_plan.get('monthly_applications_limit') or 0)} / month",
                "pro": f"{int(pro_plan.get('monthly_applications_limit') or 0)} / month",
            },
            {
                "label": "Job sources",
                "free": free_sources,
                "pro": pro_sources,
            },
            {
                "label": "Auto-scrape interval",
                "free": f"Every {int(free_plan.get('scrape_interval_hours') or 8)}h",
                "pro": f"Every {int(pro_plan.get('scrape_interval_hours') or 2)}h",
            },
            {
                "label": "Trial (no card)",
                "free": "Free forever",
                "pro": (
                    f"{trial_days}-day free trial"
                    if trial_days > 0
                    else "-"
                ),
            },
            {
                "label": "Submission mode",
                "free": "Approve-first",
                "pro": "Approve-first",
            },
        ],
    }


def _now_dt(now: datetime | None = None) -> datetime:
    current = now if now is not None else datetime.now(timezone.utc)
    if current.tzinfo is None:
        return current.replace(tzinfo=timezone.utc)
    return current.astimezone(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        parsed = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def current_period_month(now: datetime | None = None) -> str:
    return _now_dt(now).strftime("%Y-%m")


def load_plans(plans_path: str | Path | None = None) -> dict[str, dict[str, Any]]:
    """Load plan definitions from ``portal/plans.json`` (or ``JOBSEARCH_PLANS_FILE``)."""
    raw_path = plans_path or os.environ.get("JOBSEARCH_PLANS_FILE") or PLANS_FILE
    path = Path(raw_path)
    if path.is_file():
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            raw_plans = payload.get("plans") if isinstance(payload, dict) else None
            if isinstance(raw_plans, dict) and raw_plans:
                loaded: dict[str, dict[str, Any]] = {}
                for pid, item in raw_plans.items():
                    if isinstance(pid, str) and isinstance(item, dict):
                        entry = dict(item)
                        entry.setdefault("id", pid)
                        loaded[pid] = entry
                for pid, defaults in _FALLBACK_PLANS.items():
                    if pid in loaded:
                        merged = dict(defaults)
                        merged.update(loaded[pid])
                        merged.setdefault("id", pid)
                        loaded[pid] = merged
                if "free" in loaded and "pro" in loaded:
                    return loaded
        except (OSError, json.JSONDecodeError):
            pass
    return copy.deepcopy(_FALLBACK_PLANS)


def get_plan(plan_id: str, plans_path: str | Path | None = None) -> dict[str, Any]:
    plans = load_plans(plans_path)
    return dict(plans.get(plan_id) or plans["free"])


def _record_invoice(
    conn,
    *,
    user_id: str,
    plan: dict[str, Any],
    amount_idr: int,
    status: str,
    action: str,
    gateway_provider: str,
    gateway_reference: str,
    period_start: str,
    period_end: str,
    now_iso: str,
) -> dict[str, Any]:
    inv_id = f"inv-{secrets.token_hex(6)}"
    plan_id = str(plan.get("id") or "free")
    plan_name = str(plan.get("name") or plan_id)
    conn.execute(
        """
        INSERT INTO invoices (
            id, user_id, plan_id, plan_name, amount_idr, currency,
            status, action, gateway_provider, gateway_reference,
            period_start, period_end, created_at
        ) VALUES (?, ?, ?, ?, ?, 'IDR', ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            inv_id,
            user_id,
            plan_id,
            plan_name,
            max(0, int(amount_idr)),
            status,
            action,
            gateway_provider,
            gateway_reference,
            period_start,
            period_end,
            now_iso,
        ),
    )
    return {
        "id": inv_id,
        "user_id": user_id,
        "plan_id": plan_id,
        "plan_name": plan_name,
        "amount_idr": max(0, int(amount_idr)),
        "currency": "IDR",
        "status": status,
        "action": action,
        "gateway_provider": gateway_provider,
        "gateway_reference": gateway_reference,
        "period_start": period_start,
        "period_end": period_end,
        "created_at": now_iso,
    }


def _row_to_subscription(row) -> dict[str, Any]:
    return {
        "user_id": str(row["user_id"]),
        "plan_id": str(row["plan_id"]),
        "status": str(row["status"]),
        "trial_started_at": row["trial_started_at"],
        "trial_ends_at": row["trial_ends_at"],
        "current_period_start": str(row["current_period_start"]),
        "current_period_end": str(row["current_period_end"]),
        "pending_plan_id": row["pending_plan_id"],
        "cancel_at_period_end": bool(row["cancel_at_period_end"]),
        "gateway_provider": str(row["gateway_provider"] or "dummy"),
        "external_subscription_id": str(row["external_subscription_id"] or ""),
        "updated_at": str(row["updated_at"]),
    }


def _enforce_user_scrape_floor(conn, user_id: str, min_hours: int, now_iso: str) -> None:
    row = conn.execute(
        "SELECT scrape_interval_hours FROM user_settings WHERE user_id = ?",
        (user_id,),
    ).fetchone()
    if row is None:
        conn.execute(
            """
            INSERT INTO user_settings (user_id, scrape_interval_hours, updated_at)
            VALUES (?, ?, ?)
            """,
            (user_id, int(min_hours), now_iso),
        )
        return
    current_hours = int(row["scrape_interval_hours"] or min_hours)
    if current_hours < min_hours:
        conn.execute(
            "UPDATE user_settings SET scrape_interval_hours = ?, updated_at = ? WHERE user_id = ?",
            (int(min_hours), now_iso, user_id),
        )


def resolve_subscription(
    root: Path,
    user_id: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Return effective subscription for *user_id*, applying trial/period-end transitions."""
    uid = saas_db.validate_user_id(user_id)
    current_dt = _now_dt(now)
    now_iso = _iso(current_dt)
    plans = load_plans()

    with saas_db._connect(root) as conn:
        row = conn.execute(
            "SELECT * FROM subscriptions WHERE user_id = ?", (uid,)
        ).fetchone()
        if row is None:
            pro_plan = plans["pro"]
            trial_days = max(1, int(pro_plan.get("trial_days") or 7))
            end_iso = _iso(current_dt + timedelta(days=trial_days))
            conn.execute(
                """
                INSERT INTO subscriptions (
                    user_id, plan_id, status, trial_started_at, trial_ends_at,
                    current_period_start, current_period_end, pending_plan_id,
                    cancel_at_period_end, gateway_provider, external_subscription_id, updated_at
                ) VALUES (?, 'pro', 'trialing', ?, ?, ?, ?, NULL, 0, 'dummy', '', ?)
                """,
                (uid, now_iso, end_iso, now_iso, end_iso, now_iso),
            )
            row = conn.execute(
                "SELECT * FROM subscriptions WHERE user_id = ?", (uid,)
            ).fetchone()

        sub = _row_to_subscription(row)

        # 1. Auto-downgrade expired trial -> Gratis (free)
        if sub["status"] == "trialing":
            trial_end = _parse_iso(sub.get("trial_ends_at"))
            if trial_end is not None and current_dt >= trial_end:
                free_plan = plans["free"]
                next_end = _iso(current_dt + timedelta(days=30))
                conn.execute(
                    """
                    UPDATE subscriptions
                    SET plan_id = 'free',
                        status = 'active',
                        pending_plan_id = NULL,
                        cancel_at_period_end = 0,
                        current_period_start = ?,
                        current_period_end = ?,
                        updated_at = ?
                    WHERE user_id = ?
                    """,
                    (now_iso, next_end, now_iso, uid),
                )
                _enforce_user_scrape_floor(
                    conn, uid, int(free_plan["scrape_interval_hours"]), now_iso
                )
                _record_invoice(
                    conn,
                    user_id=uid,
                    plan=free_plan,
                    amount_idr=0,
                    status="paid",
                    action="trial_expired",
                    gateway_provider=sub["gateway_provider"],
                    gateway_reference="trial_expired_auto_free",
                    period_start=now_iso,
                    period_end=next_end,
                    now_iso=now_iso,
                )
                row = conn.execute(
                    "SELECT * FROM subscriptions WHERE user_id = ?", (uid,)
                ).fetchone()
                sub = _row_to_subscription(row)

        # 2. Apply scheduled end-of-period downgrade/cancellation
        pending_plan_id = sub.get("pending_plan_id")
        if pending_plan_id:
            period_end = _parse_iso(sub.get("current_period_end"))
            if period_end is not None and current_dt >= period_end:
                target_plan = plans.get(str(pending_plan_id), plans["free"])
                next_end = _iso(current_dt + timedelta(days=30))
                conn.execute(
                    """
                    UPDATE subscriptions
                    SET plan_id = ?,
                        status = 'active',
                        pending_plan_id = NULL,
                        cancel_at_period_end = 0,
                        current_period_start = ?,
                        current_period_end = ?,
                        updated_at = ?
                    WHERE user_id = ?
                    """,
                    (target_plan["id"], now_iso, next_end, now_iso, uid),
                )
                _enforce_user_scrape_floor(
                    conn, uid, int(target_plan["scrape_interval_hours"]), now_iso
                )
                _record_invoice(
                    conn,
                    user_id=uid,
                    plan=target_plan,
                    amount_idr=int(target_plan.get("monthly_price_idr") or 0),
                    status="paid",
                    action="downgrade_applied",
                    gateway_provider=sub["gateway_provider"],
                    gateway_reference="period_end_transition",
                    period_start=now_iso,
                    period_end=next_end,
                    now_iso=now_iso,
                )
                row = conn.execute(
                    "SELECT * FROM subscriptions WHERE user_id = ?", (uid,)
                ).fetchone()
                sub = _row_to_subscription(row)

        # 3. Auto-downgrade expired active/past_due Pro period without renewal
        if (
            sub["plan_id"] != "free"
            and sub["status"] in {"active", "past_due"}
            and not sub.get("pending_plan_id")
        ):
            period_end = _parse_iso(sub.get("current_period_end"))
            if period_end is not None and current_dt >= period_end:
                free_plan = plans["free"]
                next_end = _iso(current_dt + timedelta(days=30))
                conn.execute(
                    """
                    UPDATE subscriptions
                    SET plan_id = 'free',
                        status = 'active',
                        pending_plan_id = NULL,
                        cancel_at_period_end = 0,
                        current_period_start = ?,
                        current_period_end = ?,
                        updated_at = ?
                    WHERE user_id = ?
                    """,
                    (now_iso, next_end, now_iso, uid),
                )
                _enforce_user_scrape_floor(
                    conn, uid, int(free_plan["scrape_interval_hours"]), now_iso
                )
                _record_invoice(
                    conn,
                    user_id=uid,
                    plan=free_plan,
                    amount_idr=0,
                    status="paid",
                    action="period_expired",
                    gateway_provider=sub["gateway_provider"],
                    gateway_reference="period_expired_auto_free",
                    period_start=now_iso,
                    period_end=next_end,
                    now_iso=now_iso,
                )
                row = conn.execute(
                    "SELECT * FROM subscriptions WHERE user_id = ?", (uid,)
                ).fetchone()
                sub = _row_to_subscription(row)

    return sub


def get_usage(
    root: Path,
    user_id: str,
    *,
    period_month: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    uid = saas_db.validate_user_id(user_id)
    month = period_month or current_period_month(now)
    with saas_db._connect(root) as conn:
        row = conn.execute(
            "SELECT * FROM usage_monthly WHERE user_id = ? AND period_month = ?",
            (uid, month),
        ).fetchone()
    if row is None:
        return {
            "user_id": uid,
            "period_month": month,
            "applications_sent": 0,
            "llm_tokens": 0,
            "serp_queries": 0,
            "updated_at": None,
        }
    return {
        "user_id": str(row["user_id"]),
        "period_month": str(row["period_month"]),
        "applications_sent": int(row["applications_sent"]),
        "llm_tokens": int(row["llm_tokens"]),
        "serp_queries": int(row["serp_queries"]),
        "updated_at": str(row["updated_at"]),
    }


def record_usage(
    root: Path,
    user_id: str,
    *,
    applications_sent: int = 0,
    llm_tokens: int = 0,
    serp_queries: int = 0,
    period_month: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Increment monthly usage counters for *user_id* (auto-separated per YYYY-MM)."""
    uid = saas_db.validate_user_id(user_id)
    current_dt = _now_dt(now)
    month = period_month or current_period_month(current_dt)
    now_iso = _iso(current_dt)
    with saas_db._connect(root) as conn:
        conn.execute(
            """
            INSERT INTO usage_monthly (
                user_id, period_month, applications_sent, llm_tokens, serp_queries, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, period_month) DO UPDATE SET
                applications_sent = usage_monthly.applications_sent + excluded.applications_sent,
                llm_tokens = usage_monthly.llm_tokens + excluded.llm_tokens,
                serp_queries = usage_monthly.serp_queries + excluded.serp_queries,
                updated_at = excluded.updated_at
            """,
            (
                uid,
                month,
                max(0, int(applications_sent)),
                max(0, int(llm_tokens)),
                max(0, int(serp_queries)),
                now_iso,
            ),
        )
    return get_usage(root, uid, period_month=month, now=current_dt)


def reset_monthly_usage(
    root: Path,
    user_id: str,
    *,
    period_month: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    uid = saas_db.validate_user_id(user_id)
    current_dt = _now_dt(now)
    month = period_month or current_period_month(current_dt)
    now_iso = _iso(current_dt)
    with saas_db._connect(root) as conn:
        conn.execute(
            """
            INSERT INTO usage_monthly (
                user_id, period_month, applications_sent, llm_tokens, serp_queries, updated_at
            ) VALUES (?, ?, 0, 0, 0, ?)
            ON CONFLICT(user_id, period_month) DO UPDATE SET
                applications_sent = 0,
                llm_tokens = 0,
                serp_queries = 0,
                updated_at = excluded.updated_at
            """,
            (uid, month, now_iso),
        )
    return get_usage(root, uid, period_month=month, now=current_dt)


def list_invoices(root: Path, user_id: str) -> list[dict[str, Any]]:
    uid = saas_db.validate_user_id(user_id)
    with saas_db._connect(root) as conn:
        rows = conn.execute(
            "SELECT * FROM invoices WHERE user_id = ? ORDER BY created_at DESC, rowid DESC",
            (uid,),
        ).fetchall()
    return [
        {
            "id": str(row["id"]),
            "user_id": str(row["user_id"]),
            "plan_id": str(row["plan_id"]),
            "plan_name": str(row["plan_name"]),
            "amount_idr": int(row["amount_idr"]),
            "currency": str(row["currency"]),
            "status": str(row["status"]),
            "action": str(row["action"]),
            "gateway_provider": str(row["gateway_provider"]),
            "gateway_reference": str(row["gateway_reference"]),
            "period_start": str(row["period_start"]),
            "period_end": str(row["period_end"]),
            "created_at": str(row["created_at"]),
        }
        for row in rows
    ]


def queued_applications_count(root: Path, user_id: str) -> int:
    uid = saas_db.validate_user_id(user_id)
    with saas_db._connect(root) as conn:
        row = conn.execute(
            "SELECT COUNT(*) FROM applications WHERE user_id = ? AND queued_for_quota = 1",
            (uid,),
        ).fetchone()
    return int(row[0]) if row is not None else 0


def queue_application_for_quota(
    root: Path,
    user_id: str,
    app_id: str,
    *,
    reason: str | None = None,
    now: datetime | None = None,
) -> str:
    """Flag an application as queued due to exhausted monthly quota (never sent)."""
    uid = saas_db.validate_user_id(user_id)
    summary = get_billing_summary(root, uid, now=now)
    limit = summary["quota"]["applications_limit"]
    used = summary["quota"]["applications_used"]
    msg = reason or (
        f"Monthly application quota reached ({used}/{limit}). "
        "Queued until you upgrade to Pro or next month's reset."
    )
    with saas_db._connect(root) as conn:
        conn.execute(
            """
            UPDATE applications
            SET queued_for_quota = 1, quota_reason = ?
            WHERE user_id = ? AND id = ?
            """,
            (msg, uid, app_id),
        )
    return msg


def release_queued_applications(root: Path, user_id: str) -> int:
    uid = saas_db.validate_user_id(user_id)
    with saas_db._connect(root) as conn:
        cur = conn.execute(
            """
            UPDATE applications
            SET queued_for_quota = 0, quota_reason = ''
            WHERE user_id = ? AND queued_for_quota = 1
            """,
            (uid,),
        )
        return int(cur.rowcount or 0)


def get_billing_summary(
    root: Path,
    user_id: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    uid = saas_db.validate_user_id(user_id)
    current_dt = _now_dt(now)
    sub = resolve_subscription(root, uid, now=current_dt)
    plans = load_plans()
    plan = dict(plans.get(sub["plan_id"]) or plans["free"])
    usage = get_usage(root, uid, now=current_dt)
    is_admin = saas_db.is_admin_user(root, uid)

    limit = int(plan.get("monthly_applications_limit") or 0)
    used = int(usage["applications_sent"])
    remaining = None if is_admin else max(0, limit - used)
    exhausted = False if is_admin else used >= limit
    queued_count = queued_applications_count(root, uid)

    trial_days_left = 0
    if sub["status"] == "trialing":
        trial_end = _parse_iso(sub.get("trial_ends_at"))
        if trial_end is not None and trial_end > current_dt:
            delta = trial_end - current_dt
            trial_days_left = max(1, (delta.days + (1 if delta.seconds > 0 else 0)))

    gateway = payment_gateway.resolve_gateway(sub.get("gateway_provider"))
    invoices = list_invoices(root, uid)
    display_label = (
        f"Applications: {used} used this month (unlimited)"
        if is_admin
        else f"Applications: {used}/{limit} used this month"
    )
    quota_banner = None
    if exhausted:
        quota_banner = (
            f"{plan['name']} monthly quota reached ({used}/{limit}). "
            "New applications wait for a Pro upgrade or next month's reset."
        )

    return {
        "is_admin": is_admin,
        "subscription": {
            **sub,
            "trial_days_left": trial_days_left,
        },
        "plan": plan,
        "plans": plans,
        "price_info": {pid: format_plan_price(p) for pid, p in plans.items()},
        "usage": usage,
        "quota": {
            "unlimited": is_admin,
            "applications_limit": None if is_admin else limit,
            "applications_used": used,
            "applications_remaining": remaining,
            "quota_exhausted": exhausted,
            "portal_sources_limit": plan.get("portal_sources_limit"),
            "scrape_interval_hours": (
                None if is_admin else int(plan.get("scrape_interval_hours") or 8)
            ),
            "queued_count": queued_count,
            "display_label": display_label,
            "quota_banner": quota_banner,
        },
        "gateway": {
            "provider": gateway.provider_name,
            "is_dummy": gateway.is_dummy,
            "mode_notice": gateway.mode_notice,
        },
        "policies": {
            "upgrade": UPGRADE_POLICY,
            "downgrade": DOWNGRADE_POLICY,
        },
        "invoices": invoices,
    }


def can_send_application(
    root: Path,
    user_id: str,
    *,
    now: datetime | None = None,
) -> tuple[bool, dict[str, Any]]:
    summary = get_billing_summary(root, user_id, now=now)
    return not summary["quota"]["quota_exhausted"], summary


def effective_scrape_interval(
    root: Path,
    user_id: str,
    requested_hours: int,
    *,
    now: datetime | None = None,
) -> int:
    summary = get_billing_summary(root, user_id, now=now)
    if summary["quota"].get("unlimited"):
        return int(requested_hours)
    floor_hours = int(summary["quota"]["scrape_interval_hours"])
    return max(int(requested_hours), floor_hours)


def validate_scrape_interval_for_plan(
    root: Path,
    user_id: str,
    requested_hours: int,
    *,
    now: datetime | None = None,
) -> int:
    summary = get_billing_summary(root, user_id, now=now)
    if summary["quota"].get("unlimited"):
        return int(requested_hours)
    plan = summary["plan"]
    floor_hours = int(plan.get("scrape_interval_hours") or 8)
    if int(requested_hours) < floor_hours:
        raise ValueError(
            f"The {plan['name']} plan requires a minimum scrape interval of {floor_hours} hours."
        )
    return int(requested_hours)


def check_portal_limit(
    root: Path,
    user_id: str,
    current_count: int,
    *,
    now: datetime | None = None,
) -> tuple[bool, str | None]:
    summary = get_billing_summary(root, user_id, now=now)
    if summary["quota"].get("unlimited"):
        return True, None
    plan = summary["plan"]
    limit = plan.get("portal_sources_limit")
    if limit is None:
        return True, None
    if int(current_count) >= int(limit):
        return (
            False,
            f"The {plan['name']} plan allows up to {int(limit)} job sources. "
            "Upgrade to Pro to unlock all sources.",
        )
    return True, None


def check_scrape_quota(
    root: Path,
    user_id: str,
    *,
    now: datetime | None = None,
) -> tuple[bool, str | None]:
    """Verify whether *user_id*'s plan allows another manual/scrape operation."""
    if saas_db.get_user(root, user_id) is None:
        return True, None
    summary = get_billing_summary(root, user_id, now=now)
    if summary["quota"].get("unlimited"):
        return True, None
    plan = summary["plan"]
    limit = plan.get("monthly_scrapes_limit")
    if limit is None:
        limit = _FALLBACK_PLANS["free"]["monthly_scrapes_limit"]
    used = int(summary["usage"].get("serp_queries") or 0)
    if used >= int(limit):
        return (
            False,
            f"{plan['name']} monthly scrape quota reached ({used}/{int(limit)}). "
            "Upgrade to Pro for higher limits.",
        )
    return True, None


def check_llm_quota(
    root: Path,
    user_id: str,
    *,
    now: datetime | None = None,
) -> tuple[bool, str | None]:
    """Verify whether *user_id*'s plan allows another LLM call."""
    if saas_db.get_user(root, user_id) is None:
        return True, None
    summary = get_billing_summary(root, user_id, now=now)
    if summary["quota"].get("unlimited"):
        return True, None
    plan = summary["plan"]
    limit = plan.get("monthly_llm_tokens_limit")
    if limit is None:
        limit = _FALLBACK_PLANS["free"]["monthly_llm_tokens_limit"]
    used = int(summary["usage"].get("llm_tokens") or 0)
    if used >= int(limit):
        return (
            False,
            f"{plan['name']} monthly LLM token quota reached ({used}/{int(limit)}). "
            "Upgrade to Pro for higher limits.",
        )
    return True, None


def enforce_scrape_quota(root: Path, user_id: str, *, now: datetime | None = None) -> None:
    allowed, message = check_scrape_quota(root, user_id, now=now)
    if not allowed:
        raise UsageLimitError(message or "Monthly scrape quota reached.", status_code=402)


def enforce_llm_quota(root: Path, user_id: str, *, now: datetime | None = None) -> None:
    allowed, message = check_llm_quota(root, user_id, now=now)
    if not allowed:
        raise UsageLimitError(message or "Monthly LLM token quota reached.", status_code=402)


def resume_subscription(
    root: Path,
    user_id: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Cancel a scheduled downgrade/cancellation and keep the current Pro period."""
    uid = saas_db.validate_user_id(user_id)
    current_dt = _now_dt(now)
    now_iso = _iso(current_dt)
    sub = resolve_subscription(root, uid, now=current_dt)

    if sub["plan_id"] != "pro":
        raise ValueError("Only an active Pro subscription can be resumed.")
    if not sub.get("pending_plan_id") and not sub.get("cancel_at_period_end"):
        raise ValueError("Your Pro subscription is already active with no pending downgrade.")

    with saas_db._connect(root) as conn:
        conn.execute(
            """
            UPDATE subscriptions
            SET status = 'active',
                pending_plan_id = NULL,
                cancel_at_period_end = 0,
                updated_at = ?
            WHERE user_id = ?
            """,
            (now_iso, uid),
        )
    summary = get_billing_summary(root, uid, now=current_dt)
    summary["message"] = (
        f"Scheduled downgrade canceled. Your Pro plan stays active until {sub['current_period_end'][:10]}."
    )
    return summary


def upgrade_to_pro(
    root: Path,
    user_id: str,
    *,
    gateway_provider: str = "dummy",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Upgrade Gratis/Trial -> Pro after gateway checkout succeeds."""
    uid = saas_db.validate_user_id(user_id)
    current_dt = _now_dt(now)
    now_iso = _iso(current_dt)
    end_iso = _iso(current_dt + timedelta(days=30))
    sub = resolve_subscription(root, uid, now=current_dt)

    if sub["plan_id"] == "pro" and sub["status"] == "active" and not sub.get("pending_plan_id"):
        raise ValueError(
            f"Your Pro subscription is already active until {sub['current_period_end'][:10]}."
        )
    if sub["plan_id"] == "pro" and sub.get("pending_plan_id") == "free":
        return resume_subscription(root, uid, now=current_dt)

    plans = load_plans()
    pro_plan = plans["pro"]

    user = saas_db.get_user(root, uid)
    email = user["email"] if user is not None else ""
    gateway = payment_gateway.resolve_gateway(gateway_provider)
    checkout = gateway.create_checkout(
        user_id=uid,
        email=email,
        plan=pro_plan,
        amount_idr=int(pro_plan.get("monthly_price_idr") or 0),
        period_start=now_iso,
        period_end=end_iso,
    )

    if str(checkout.status).lower() != "paid":
        with saas_db._connect(root) as conn:
            invoice = _record_invoice(
                conn,
                user_id=uid,
                plan=pro_plan,
                amount_idr=checkout.amount_idr,
                status=checkout.status,
                action="upgrade_pending" if str(checkout.status).lower() == "pending" else "upgrade_failed",
                gateway_provider=checkout.provider,
                gateway_reference=checkout.reference_id,
                period_start=now_iso,
                period_end=end_iso,
                now_iso=now_iso,
            )
        summary = get_billing_summary(root, uid, now=current_dt)
        summary["last_invoice"] = invoice
        summary["released_queued_count"] = 0
        summary["message"] = checkout.message or (
            f"Payment status is '{checkout.status}'. Your plan has not been changed."
        )
        return summary

    with saas_db._connect(root) as conn:
        conn.execute(
            """
            INSERT INTO subscriptions (
                user_id, plan_id, status, trial_started_at, trial_ends_at,
                current_period_start, current_period_end, pending_plan_id,
                cancel_at_period_end, gateway_provider, external_subscription_id, updated_at
            ) VALUES (?, 'pro', 'active', NULL, NULL, ?, ?, NULL, 0, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                plan_id = 'pro',
                status = 'active',
                pending_plan_id = NULL,
                cancel_at_period_end = 0,
                current_period_start = excluded.current_period_start,
                current_period_end = excluded.current_period_end,
                gateway_provider = excluded.gateway_provider,
                external_subscription_id = excluded.external_subscription_id,
                updated_at = excluded.updated_at
            """,
            (
                uid,
                now_iso,
                end_iso,
                checkout.provider,
                checkout.external_subscription_id,
                now_iso,
            ),
        )
        conn.execute(
            """
            UPDATE user_settings
            SET scrape_interval_hours = ?, updated_at = ?
            WHERE user_id = ?
            """,
            (int(pro_plan["scrape_interval_hours"]), now_iso, uid),
        )
        invoice = _record_invoice(
            conn,
            user_id=uid,
            plan=pro_plan,
            amount_idr=checkout.amount_idr,
            status=checkout.status,
            action="upgrade",
            gateway_provider=checkout.provider,
            gateway_reference=checkout.reference_id,
            period_start=now_iso,
            period_end=end_iso,
            now_iso=now_iso,
        )

    released = release_queued_applications(root, uid)
    summary = get_billing_summary(root, uid, now=current_dt)
    summary["last_invoice"] = invoice
    summary["released_queued_count"] = released
    summary["message"] = checkout.message
    return summary


def schedule_downgrade_to_free(
    root: Path,
    user_id: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Schedule Pro -> Gratis downgrade at current_period_end."""
    uid = saas_db.validate_user_id(user_id)
    current_dt = _now_dt(now)
    now_iso = _iso(current_dt)
    sub = resolve_subscription(root, uid, now=current_dt)
    if sub["plan_id"] != "pro":
        raise ValueError("You are already on the Free plan.")
    if sub.get("pending_plan_id") == "free":
        raise ValueError(
            f"Downgrade to Free is already scheduled for {sub['current_period_end'][:10]}."
        )
    plans = load_plans()
    free_plan = plans["free"]

    with saas_db._connect(root) as conn:
        conn.execute(
            """
            UPDATE subscriptions
            SET pending_plan_id = 'free',
                cancel_at_period_end = 1,
                updated_at = ?
            WHERE user_id = ?
            """,
            (now_iso, uid),
        )
        invoice = _record_invoice(
            conn,
            user_id=uid,
            plan=free_plan,
            amount_idr=0,
            status="paid",
            action="downgrade_scheduled",
            gateway_provider=sub["gateway_provider"],
            gateway_reference="downgrade_end_of_period",
            period_start=sub["current_period_start"],
            period_end=sub["current_period_end"],
            now_iso=now_iso,
        )
    summary = get_billing_summary(root, uid, now=current_dt)
    summary["last_invoice"] = invoice
    summary["message"] = (
        f"Downgrade to Free scheduled for the end of this period ({sub['current_period_end'][:10]})."
    )
    return summary


def cancel_subscription(
    root: Path,
    user_id: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Cancel subscription effective at current_period_end (auto-falls back to Gratis)."""
    uid = saas_db.validate_user_id(user_id)
    current_dt = _now_dt(now)
    now_iso = _iso(current_dt)
    sub = resolve_subscription(root, uid, now=current_dt)
    if sub["plan_id"] != "pro":
        raise ValueError("Only an active Pro subscription can be canceled.")
    if sub["status"] == "canceled" and sub.get("pending_plan_id") == "free":
        raise ValueError(
            f"Subscription is already scheduled to end on {sub['current_period_end'][:10]}."
        )
    plans = load_plans()
    current_plan = plans.get(sub["plan_id"], plans["free"])
    gateway = payment_gateway.resolve_gateway(sub.get("gateway_provider"))
    cancel_res = gateway.cancel_subscription(sub.get("external_subscription_id", ""))

    with saas_db._connect(root) as conn:
        conn.execute(
            """
            UPDATE subscriptions
            SET status = 'canceled',
                pending_plan_id = 'free',
                cancel_at_period_end = 1,
                updated_at = ?
            WHERE user_id = ?
            """,
            (now_iso, uid),
        )
        invoice = _record_invoice(
            conn,
            user_id=uid,
            plan=current_plan,
            amount_idr=0,
            status="paid",
            action="cancel_scheduled",
            gateway_provider=cancel_res.provider,
            gateway_reference=cancel_res.external_subscription_id or "cancel_end_of_period",
            period_start=sub["current_period_start"],
            period_end=sub["current_period_end"],
            now_iso=now_iso,
        )
    summary = get_billing_summary(root, uid, now=current_dt)
    summary["last_invoice"] = invoice
    summary["message"] = cancel_res.message
    return summary
