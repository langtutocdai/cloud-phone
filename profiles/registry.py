"""SQLite registry so lab identities are unique and retired IDs are not reused."""

from __future__ import annotations

import sqlite3
from pathlib import Path

DEFAULT_REGISTRY = Path(__file__).resolve().parent / ".registry.sqlite"

UNIQUE_FIELDS = (
    "imei",
    "imei2",
    "serial",
    "android_id",
    "wifi_mac",
    "bt_mac",
    "instance_id",
)


class IdentityRegistry:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else DEFAULT_REGISTRY
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path)
        self._conn.row_factory = sqlite3.Row
        self._init()

    def _init(self) -> None:
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS identities (
                instance_id TEXT PRIMARY KEY,
                template_id TEXT NOT NULL,
                seed TEXT NOT NULL,
                imei TEXT UNIQUE,
                imei2 TEXT UNIQUE,
                serial TEXT UNIQUE,
                android_id TEXT UNIQUE,
                wifi_mac TEXT UNIQUE,
                bt_mac TEXT UNIQUE,
                status TEXT NOT NULL DEFAULT 'allocated',
                created_at TEXT NOT NULL
            )
            """
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> IdentityRegistry:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def collision(self, values: dict[str, str | None]) -> str | None:
        for field in UNIQUE_FIELDS:
            value = values.get(field)
            if not value:
                continue
            row = self._conn.execute(
                f"SELECT instance_id, status FROM identities WHERE {field} = ?",
                (value,),
            ).fetchone()
            if row:
                return field
        return None

    def get_by_instance(self, instance_id: str) -> sqlite3.Row | None:
        return self._conn.execute(
            "SELECT * FROM identities WHERE instance_id = ?",
            (instance_id,),
        ).fetchone()

    def insert(self, record: dict[str, str | None]) -> None:
        self._conn.execute(
            """
            INSERT INTO identities (
                instance_id, template_id, seed, imei, imei2, serial,
                android_id, wifi_mac, bt_mac, status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'allocated', ?)
            """,
            (
                record["instance_id"],
                record["template_id"],
                record["seed"],
                record.get("imei"),
                record.get("imei2"),
                record["serial"],
                record.get("android_id"),
                record["wifi_mac"],
                record["bt_mac"],
                record["created_at"],
            ),
        )
        self._conn.commit()

    def retire(self, instance_id: str) -> None:
        self._conn.execute(
            "UPDATE identities SET status = 'retired' WHERE instance_id = ?",
            (instance_id,),
        )
        self._conn.commit()

    def all_values(self, field: str) -> set[str]:
        if field not in UNIQUE_FIELDS:
            raise ValueError(f"unknown unique field {field}")
        rows = self._conn.execute(
            f"SELECT {field} FROM identities WHERE {field} IS NOT NULL"
        ).fetchall()
        return {row[0] for row in rows}
