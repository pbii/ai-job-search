"""Fase 4.4a: Notion integration adapter with swappable provider and dummy mode.

Follows the unified adapter contract (`portal/adapters/base.py`):
`connect`, `disconnect`, `status`, and `list_databases`, plus `PortalAdapter`
search/detail compatibility without any live network requests.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from portal import saas_db

from .base import (
    STATUS_DISABLED,
    STATUS_ERROR,
    STATUS_OK,
    JobDetail,
    SearchHit,
    SearchResponse,
    SyncAdapter,
    utc_now_iso,
)

DUMMY_NOTION_TOKEN = "DUMMY"
DUMMY_NOTION_DATABASE_ID = "DUMMY"

DUMMY_NOTION_CONFIG: dict[str, Any] = {
    "provider_mode": "dummy",
    "is_dummy": True,
    "token": DUMMY_NOTION_TOKEN,
    "database_id": DUMMY_NOTION_DATABASE_ID,
    "base_url": "DUMMY://notion-offline",
}

DUMMY_DATABASES: tuple[dict[str, Any], ...] = (
    {
        "id": "DUMMY-db-applications",
        "title": "Job Application Tracker (DUMMY)",
        "kind": "applications",
        "is_dummy": True,
        "sample_rows": 3,
    },
    {
        "id": "DUMMY-db-interview",
        "title": "Interview & Skill Notes (DUMMY)",
        "kind": "notes",
        "is_dummy": True,
        "sample_rows": 2,
    },
)


class NotionProvider(ABC):
    """Swappable Notion backend interface (dummy now, live provider later)."""

    provider_name: str = ""
    is_dummy: bool = True

    @abstractmethod
    def connect(
        self,
        *,
        owner_root: Path,
        user_id: str,
        database_id: str | None = None,
    ) -> dict[str, Any]:
        """Connect Notion for *user_id* and persist connection state."""

    @abstractmethod
    def disconnect(self, *, owner_root: Path, user_id: str) -> dict[str, Any]:
        """Disconnect Notion for *user_id* and clear cached state."""

    @abstractmethod
    def status(self, *, owner_root: Path, user_id: str) -> dict[str, Any]:
        """Return persisted connection status for *user_id*."""

    @abstractmethod
    def list_databases(
        self, *, owner_root: Path, user_id: str
    ) -> list[dict[str, Any]]:
        """List accessible databases for *user_id*."""

    def sync_rows(
        self,
        *,
        owner_root: Path,
        user_id: str,
        database_id: str,
        rows: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Push mapped read-only rows to the Notion target database."""
        raise NotImplementedError("Provider Notion belum mengimplementasikan sync_rows.")

    def list_synced_rows(
        self, *, owner_root: Path, user_id: str
    ) -> list[dict[str, Any]]:
        """Return currently mirrored rows stored on the Notion side for *user_id*."""
        return []


def _format_status(record: dict[str, Any]) -> dict[str, Any]:
    connected = bool(record.get("connected"))
    is_dummy = bool(record.get("is_dummy", True))
    if connected:
        label = "terhubung (dummy)" if is_dummy else "terhubung"
    else:
        label = "belum terhubung"
    databases = list(record.get("databases") or []) if connected else []
    synced_rows = list(record.get("synced_rows") or [])
    return {
        "user_id": record["user_id"],
        "provider_mode": str(record.get("provider_mode") or "dummy"),
        "status": str(record.get("status") or "disconnected"),
        "status_label": label,
        "connected": connected,
        "is_dummy": is_dummy,
        "token_placeholder": str(record.get("token_placeholder") or DUMMY_NOTION_TOKEN),
        "database_id": str(record.get("database_id") or DUMMY_NOTION_DATABASE_ID),
        "workspace_name": str(record.get("workspace_name") or ""),
        "databases": databases,
        "databases_count": len(databases),
        "last_sync_at": record.get("last_sync_at"),
        "last_sync_count": int(record.get("last_sync_count") or 0),
        "last_sync_status": str(record.get("last_sync_status") or "never"),
        "last_sync_error": str(record.get("last_sync_error") or ""),
        "synced_rows": synced_rows,
        "synced_rows_count": len(synced_rows),
        "connected_at": record.get("connected_at"),
        "disconnected_at": record.get("disconnected_at"),
        "updated_at": record.get("updated_at"),
    }


class DummyNotionProvider(NotionProvider):
    """Offline dummy Notion provider with canned databases and DUMMY placeholders."""

    provider_name = "dummy"
    is_dummy = True

    def connect(
        self,
        *,
        owner_root: Path,
        user_id: str,
        database_id: str | None = None,
    ) -> dict[str, Any]:
        # Zero network calls and zero real credentials: force DUMMY token placeholder.
        selected_db = str(database_id or DUMMY_NOTION_DATABASE_ID).strip() or DUMMY_NOTION_DATABASE_ID
        canned_dbs = [dict(entry) for entry in DUMMY_DATABASES]
        row = saas_db.upsert_notion_connection(
            owner_root,
            user_id,
            status="connected",
            provider_mode="dummy",
            is_dummy=True,
            token_placeholder=DUMMY_NOTION_TOKEN,
            database_id=selected_db,
            workspace_name="Workspace Contoh (DUMMY)",
            databases=canned_dbs,
        )
        return _format_status(row)

    def disconnect(self, *, owner_root: Path, user_id: str) -> dict[str, Any]:
        row = saas_db.upsert_notion_connection(
            owner_root,
            user_id,
            status="disconnected",
            provider_mode="dummy",
            is_dummy=True,
            token_placeholder=DUMMY_NOTION_TOKEN,
            database_id=DUMMY_NOTION_DATABASE_ID,
            workspace_name="",
            databases=[],
        )
        return _format_status(row)

    def status(self, *, owner_root: Path, user_id: str) -> dict[str, Any]:
        row = saas_db.get_notion_connection(owner_root, user_id)
        return _format_status(row)

    def list_databases(
        self, *, owner_root: Path, user_id: str
    ) -> list[dict[str, Any]]:
        current = self.status(owner_root=owner_root, user_id=user_id)
        if not current["connected"]:
            return []
        return [dict(item) for item in current["databases"]]

    def sync_rows(
        self,
        *,
        owner_root: Path,
        user_id: str,
        database_id: str,
        rows: list[dict[str, Any]],
    ) -> dict[str, Any]:
        current = self.status(owner_root=owner_root, user_id=user_id)
        if not current["connected"]:
            raise RuntimeError("Notion belum terhubung. Hubungkan Notion terlebih dahulu.")
        # Strictly one-way read-only mirror: replace dummy Notion-side view without touching portal.
        stored_rows = [
            {
                **dict(row),
                "database_id": database_id or current["database_id"],
                "read_only": True,
                "is_dummy": True,
            }
            for row in rows
        ]
        updated = saas_db.record_notion_sync_result(
            owner_root,
            user_id,
            sync_status="ok",
            synced_count=len(stored_rows),
            sync_error="",
            synced_rows=stored_rows,
        )
        return _format_status(updated)

    def list_synced_rows(
        self, *, owner_root: Path, user_id: str
    ) -> list[dict[str, Any]]:
        row = saas_db.get_notion_connection(owner_root, user_id)
        return [dict(item) for item in (row.get("synced_rows") or [])]


class NotionAdapter(SyncAdapter):
    """Notion integration adapter built on top of `portal/adapters/base.py`."""

    name = "notion"
    display_name = "Notion (Dummy)"
    adapter_tier = 2
    source_type = "notion_dummy"
    tos_notice = (
        "Mode adapter Notion DUMMY aktif — tidak ada panggilan jaringan ke Notion "
        "dan kredensial menggunakan placeholder DUMMY."
    )

    def __init__(
        self,
        *,
        provider: NotionProvider | None = None,
        enabled: bool = True,
        disabled_reason: str | None = None,
    ) -> None:
        super().__init__(enabled=enabled, disabled_reason=disabled_reason)
        self.provider: NotionProvider = provider or DummyNotionProvider()
        if not self.provider.is_dummy:
            self.display_name = "Notion"
            self.source_type = "notion_api"

    def connect(
        self,
        *,
        owner_root: Path,
        user_id: str,
        database_id: str | None = None,
    ) -> dict[str, Any]:
        if not self.enabled:
            return {
                "status": STATUS_DISABLED,
                "status_label": "nonaktif",
                "connected": False,
                "is_dummy": self.provider.is_dummy,
                "error": self.disabled_reason or "Adapter Notion nonaktif.",
            }
        kwargs: dict[str, Any] = {"owner_root": owner_root, "user_id": user_id}
        if database_id is not None:
            kwargs["database_id"] = database_id
        return self.provider.connect(**kwargs)

    def disconnect(self, *, owner_root: Path, user_id: str) -> dict[str, Any]:
        if not self.enabled:
            return {
                "status": STATUS_DISABLED,
                "status_label": "nonaktif",
                "connected": False,
                "is_dummy": self.provider.is_dummy,
                "error": self.disabled_reason or "Adapter Notion nonaktif.",
            }
        return self.provider.disconnect(owner_root=owner_root, user_id=user_id)

    def status(self, *, owner_root: Path, user_id: str) -> dict[str, Any]:
        if not self.enabled:
            return {
                "user_id": user_id,
                "status": STATUS_DISABLED,
                "status_label": "nonaktif",
                "connected": False,
                "is_dummy": self.provider.is_dummy,
                "token_placeholder": DUMMY_NOTION_TOKEN,
                "database_id": DUMMY_NOTION_DATABASE_ID,
                "databases": [],
                "databases_count": 0,
            }
        return self.provider.status(owner_root=owner_root, user_id=user_id)

    def list_databases(
        self, *, owner_root: Path, user_id: str
    ) -> list[dict[str, Any]]:
        if not self.enabled:
            return []
        return self.provider.list_databases(owner_root=owner_root, user_id=user_id)

    def sync_applications(
        self,
        *,
        owner_root: Path,
        user_id: str,
        rows: list[dict[str, Any]],
        database_id: str | None = None,
    ) -> dict[str, Any]:
        """Push mapped application rows one-way to Notion via the active provider."""
        if not self.enabled:
            raise RuntimeError(self.disabled_reason or "Adapter Notion nonaktif.")
        target_db = str(
            database_id
            or self.status(owner_root=owner_root, user_id=user_id).get("database_id")
            or DUMMY_NOTION_DATABASE_ID
        )
        return self.provider.sync_rows(
            owner_root=owner_root,
            user_id=user_id,
            database_id=target_db,
            rows=rows,
        )

    def list_synced_rows(
        self, *, owner_root: Path, user_id: str
    ) -> list[dict[str, Any]]:
        if not self.enabled:
            return []
        return self.provider.list_synced_rows(owner_root=owner_root, user_id=user_id)

    def search(
        self,
        query: str,
        *,
        location: str = "",
        jobage_days: int = 14,
        page: int = 1,
        limit: int = 20,
    ) -> SearchResponse:
        if not self.enabled:
            return self._disabled_search_response(query, page=page)
        hits = [
            SearchHit(
                id=str(db["id"]),
                title=str(db["title"]),
                company="Workspace Contoh (DUMMY)",
                location="Notion (DUMMY)",
                date=None,
                url=f"dummy://notion/{db['id']}",
                portal=self.name,
                source=self.source_type,
                query=query,
                status=STATUS_OK,
                raw=dict(db),
            )
            for db in DUMMY_DATABASES
            if not query.strip() or query.strip().casefold() in str(db["title"]).casefold()
        ][: max(1, int(limit))]
        return SearchResponse(
            meta={
                "count": len(hits),
                "page": max(1, int(page)),
                "portal": self.name,
                "source": self.source_type,
                "status": STATUS_OK,
                "is_dummy": self.provider.is_dummy,
                "fetched_at": utc_now_iso(),
            },
            results=hits,
        )

    def detail(self, url_or_id: str, *, query: str = "") -> JobDetail:
        if not self.enabled:
            return self._disabled_detail(url_or_id, query=query)
        match = next(
            (
                db
                for db in DUMMY_DATABASES
                if url_or_id in {db["id"], f"dummy://notion/{db['id']}"}
            ),
            None,
        )
        if match is None:
            return JobDetail(
                id=None,
                url=str(url_or_id),
                canonical_url=str(url_or_id),
                title=None,
                company=None,
                location=None,
                date=None,
                portal=self.name,
                source=self.source_type,
                query=query,
                status=STATUS_ERROR,
                is_active=False,
                manual_reason="Database contoh Notion tidak ditemukan.",
                tos_notice=self.tos_notice,
            )
        return JobDetail(
            id=str(match["id"]),
            url=f"dummy://notion/{match['id']}",
            canonical_url=f"dummy://notion/{match['id']}",
            title=str(match["title"]),
            company="Workspace Contoh (DUMMY)",
            location="Notion (DUMMY)",
            date=None,
            portal=self.name,
            source=self.source_type,
            query=query,
            description_text=f"Canned dummy database ({match['kind']})",
            status=STATUS_OK,
            is_active=True,
            tos_notice=self.tos_notice,
            raw=dict(match),
        )
