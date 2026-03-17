from __future__ import annotations

import csv
import io
import json
from datetime import date, datetime, time, timezone
from pathlib import Path
from typing import Any

import aiosqlite

from .models import Fill, Position


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _dt(value: str) -> datetime:
    return datetime.fromisoformat(value)


class LedgerStore:
    def __init__(self, path: Path, initial_cash_tao: float):
        self.path = path
        self.initial_cash_tao = initial_cash_tao
        self.db: aiosqlite.Connection | None = None

    async def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = await aiosqlite.connect(self.path)
        self.db.row_factory = aiosqlite.Row
        await self.db.execute("PRAGMA journal_mode=WAL")
        await self.db.execute("PRAGMA synchronous=NORMAL")
        await self._create_schema()
        await self._ensure_state_defaults()
        await self.db.commit()

    async def close(self) -> None:
        if self.db is not None:
            await self.db.close()
            self.db = None

    async def _create_schema(self) -> None:
        assert self.db is not None
        await self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS state (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS positions (
                netuid INTEGER PRIMARY KEY,
                symbol TEXT NOT NULL,
                alpha_amount REAL NOT NULL,
                entry_price_tao REAL NOT NULL,
                cost_basis_tao REAL NOT NULL,
                peak_price_tao REAL NOT NULL,
                last_price_tao REAL NOT NULL,
                score REAL,
                opened_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS fills (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                netuid INTEGER NOT NULL,
                symbol TEXT NOT NULL,
                side TEXT NOT NULL,
                amount_tao REAL NOT NULL,
                amount_alpha REAL NOT NULL,
                price_tao REAL NOT NULL,
                slippage_pct REAL NOT NULL,
                endpoint TEXT NOT NULL,
                reason TEXT NOT NULL,
                dry_run INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS decisions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                netuid INTEGER,
                symbol TEXT,
                decision_type TEXT NOT NULL,
                score REAL,
                passed INTEGER,
                reason TEXT NOT NULL,
                payload TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS metrics (
                created_at TEXT PRIMARY KEY,
                total_equity_tao REAL NOT NULL,
                cash_tao REAL NOT NULL,
                drawdown_pct REAL NOT NULL,
                kill_switch INTEGER NOT NULL
            );
            """
        )

    async def _ensure_state_defaults(self) -> None:
        await self.set_state_default("cash_tao", self.initial_cash_tao)
        await self.set_state_default("paused", False)
        await self.set_state_default("kill_switch", False)

    async def set_state_default(self, key: str, value: Any) -> None:
        assert self.db is not None
        await self.db.execute(
            "INSERT OR IGNORE INTO state (key, value) VALUES (?, ?)",
            (key, json.dumps(value)),
        )

    async def get_state(self, key: str, default: Any = None) -> Any:
        assert self.db is not None
        cursor = await self.db.execute("SELECT value FROM state WHERE key = ?", (key,))
        row = await cursor.fetchone()
        await cursor.close()
        if row is None:
            return default
        return json.loads(row["value"])

    async def set_state(self, key: str, value: Any) -> None:
        assert self.db is not None
        await self.db.execute(
            "INSERT INTO state (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value)),
        )
        await self.db.commit()

    async def get_cash_tao(self) -> float:
        return float(await self.get_state("cash_tao", self.initial_cash_tao))

    async def set_cash_tao(self, value: float) -> None:
        await self.set_state("cash_tao", value)

    async def set_paused(self, paused: bool) -> None:
        await self.set_state("paused", paused)

    async def is_paused(self) -> bool:
        return bool(await self.get_state("paused", False))

    async def set_kill_switch(self, enabled: bool) -> None:
        await self.set_state("kill_switch", enabled)

    async def kill_switch_enabled(self) -> bool:
        return bool(await self.get_state("kill_switch", False))

    async def list_positions(self) -> dict[int, Position]:
        assert self.db is not None
        cursor = await self.db.execute("SELECT * FROM positions ORDER BY netuid")
        rows = await cursor.fetchall()
        await cursor.close()
        positions: dict[int, Position] = {}
        for row in rows:
            positions[row["netuid"]] = Position(
                netuid=row["netuid"],
                symbol=row["symbol"],
                alpha_amount=row["alpha_amount"],
                entry_price_tao=row["entry_price_tao"],
                cost_basis_tao=row["cost_basis_tao"],
                peak_price_tao=row["peak_price_tao"],
                last_price_tao=row["last_price_tao"],
                opened_at=_dt(row["opened_at"]),
                updated_at=_dt(row["updated_at"]),
                score=row["score"],
            )
        return positions

    async def upsert_position(self, position: Position) -> None:
        assert self.db is not None
        await self.db.execute(
            """
            INSERT INTO positions (
                netuid, symbol, alpha_amount, entry_price_tao, cost_basis_tao,
                peak_price_tao, last_price_tao, score, opened_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(netuid) DO UPDATE SET
                symbol = excluded.symbol,
                alpha_amount = excluded.alpha_amount,
                entry_price_tao = excluded.entry_price_tao,
                cost_basis_tao = excluded.cost_basis_tao,
                peak_price_tao = excluded.peak_price_tao,
                last_price_tao = excluded.last_price_tao,
                score = excluded.score,
                opened_at = excluded.opened_at,
                updated_at = excluded.updated_at
            """,
            (
                position.netuid,
                position.symbol,
                position.alpha_amount,
                position.entry_price_tao,
                position.cost_basis_tao,
                position.peak_price_tao,
                position.last_price_tao,
                position.score,
                position.opened_at.isoformat(),
                position.updated_at.isoformat(),
            ),
        )
        await self.db.commit()

    async def delete_position(self, netuid: int) -> None:
        assert self.db is not None
        await self.db.execute("DELETE FROM positions WHERE netuid = ?", (netuid,))
        await self.db.commit()

    async def record_fill(self, fill: Fill) -> None:
        assert self.db is not None
        await self.db.execute(
            """
            INSERT INTO fills (
                created_at, netuid, symbol, side, amount_tao, amount_alpha,
                price_tao, slippage_pct, endpoint, reason, dry_run
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                fill.created_at.isoformat(),
                fill.netuid,
                fill.symbol,
                fill.side.value,
                fill.amount_tao,
                fill.amount_alpha,
                fill.price_tao,
                fill.slippage_pct,
                fill.endpoint,
                fill.reason,
                int(fill.dry_run),
            ),
        )
        await self.db.commit()

    async def list_fills(
        self,
        *,
        limit: int | None = None,
        dry_run_only: bool = False,
        side: str | None = None,
        netuid: int | None = None,
        ascending: bool = True,
    ) -> list[dict[str, Any]]:
        assert self.db is not None
        query = "SELECT * FROM fills"
        params: list[Any] = []
        clauses: list[str] = []
        if dry_run_only:
            clauses.append("dry_run = 1")
        if side is not None:
            clauses.append("side = ?")
            params.append(side)
        if netuid is not None:
            clauses.append("netuid = ?")
            params.append(netuid)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += f" ORDER BY id {'ASC' if ascending else 'DESC'}"
        if limit is not None:
            query += " LIMIT ?"
            params.append(limit)
        cursor = await self.db.execute(query, params)
        rows = [dict(row) for row in await cursor.fetchall()]
        await cursor.close()
        return rows

    async def record_decision(
        self,
        decision_type: str,
        reason: str,
        payload: dict[str, Any],
        netuid: int | None = None,
        symbol: str | None = None,
        score: float | None = None,
        passed: bool | None = None,
    ) -> None:
        assert self.db is not None
        await self.db.execute(
            """
            INSERT INTO decisions (
                created_at, netuid, symbol, decision_type, score, passed, reason, payload
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                _utc_now().isoformat(),
                netuid,
                symbol,
                decision_type,
                score,
                None if passed is None else int(passed),
                reason,
                json.dumps(payload, default=str, sort_keys=True),
            ),
        )
        await self.db.commit()

    async def recent_decisions(self, limit: int = 50) -> list[dict[str, Any]]:
        assert self.db is not None
        cursor = await self.db.execute(
            "SELECT * FROM decisions ORDER BY id DESC LIMIT ?",
            (limit,),
        )
        rows = await cursor.fetchall()
        await cursor.close()
        return [dict(row) for row in rows]

    async def record_metric(
        self,
        total_equity_tao: float,
        cash_tao: float,
        drawdown_pct: float,
        kill_switch: bool,
    ) -> None:
        assert self.db is not None
        timestamp = _utc_now().isoformat()
        await self.db.execute(
            "INSERT INTO metrics (created_at, total_equity_tao, cash_tao, drawdown_pct, kill_switch) VALUES (?, ?, ?, ?, ?)",
            (timestamp, total_equity_tao, cash_tao, drawdown_pct, int(kill_switch)),
        )
        await self.db.commit()

    async def list_metrics(
        self,
        *,
        limit: int | None = None,
        start_at: datetime | None = None,
        ascending: bool = True,
    ) -> list[dict[str, Any]]:
        assert self.db is not None
        query = "SELECT * FROM metrics"
        params: list[Any] = []
        if start_at is not None:
            query += " WHERE created_at >= ?"
            params.append(start_at.isoformat())
        query += f" ORDER BY created_at {'ASC' if ascending else 'DESC'}"
        if limit is not None:
            query += " LIMIT ?"
            params.append(limit)
        cursor = await self.db.execute(query, params)
        rows = [dict(row) for row in await cursor.fetchall()]
        await cursor.close()
        return rows

    async def starting_equity_for_day(self, target_date: date | None = None) -> float | None:
        assert self.db is not None
        if target_date is None:
            target_date = _utc_now().date()
        day_start = datetime.combine(target_date, time.min, tzinfo=timezone.utc).isoformat()
        cursor = await self.db.execute(
            "SELECT total_equity_tao FROM metrics WHERE created_at >= ? ORDER BY created_at ASC LIMIT 1",
            (day_start,),
        )
        row = await cursor.fetchone()
        await cursor.close()
        return float(row["total_equity_tao"]) if row is not None else None

    async def export_tables(self, export_path: Path) -> dict[str, str]:
        assert self.db is not None
        export_path.mkdir(parents=True, exist_ok=True)
        fills_path = export_path / "fills.csv"
        decisions_path = export_path / "decisions.csv"
        metrics_path = export_path / "metrics.csv"

        fills = await self._query_all("SELECT * FROM fills ORDER BY id ASC")
        decisions = await self._query_all("SELECT * FROM decisions ORDER BY id ASC")
        metrics = await self._query_all("SELECT * FROM metrics ORDER BY created_at ASC")

        self._write_csv(fills_path, fills)
        self._write_csv(decisions_path, decisions)
        self._write_csv(metrics_path, metrics)
        return {
            "fills": str(fills_path),
            "decisions": str(decisions_path),
            "metrics": str(metrics_path),
        }

    async def export_decisions_csv_text(self, limit: int = 500) -> str:
        rows = await self.recent_decisions(limit=limit)
        buffer = io.StringIO()
        fieldnames = [
            "id",
            "created_at",
            "netuid",
            "symbol",
            "decision_type",
            "score",
            "passed",
            "reason",
            "payload",
        ]
        writer = csv.DictWriter(buffer, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
        return buffer.getvalue()

    async def _query_all(self, query: str) -> list[dict[str, Any]]:
        assert self.db is not None
        cursor = await self.db.execute(query)
        rows = [dict(row) for row in await cursor.fetchall()]
        await cursor.close()
        return rows

    def _write_csv(self, path: Path, rows: list[dict[str, Any]]) -> None:
        if not rows:
            path.write_text("", encoding="utf-8")
            return
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            for row in rows:
                writer.writerow(row)
