from __future__ import annotations

import json
import os
import secrets
import sqlite3
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Optional

from .config import settings


class JobStore:
    def __init__(self) -> None:
        os.makedirs(settings.data_dir, exist_ok=True)
        self.db_path = os.path.join(settings.data_dir, "jobs.sqlite3")
        self._lock = threading.Lock()
        self._executor = ThreadPoolExecutor(
            max_workers=max(1, settings.deep_max_concurrent_jobs),
            thread_name_prefix="deep-research",
        )
        self._init_db()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock, self._conn() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    read_token TEXT NOT NULL,
                    topic TEXT NOT NULL,
                    focus TEXT,
                    lang TEXT NOT NULL,
                    status TEXT NOT NULL,
                    stage TEXT,
                    result_json TEXT,
                    metrics_json TEXT,
                    error TEXT,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL,
                    completed_at REAL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs(created_at)"
            )

    def prune_old(self, max_age_seconds: int = 48 * 3600) -> None:
        cutoff = time.time() - max_age_seconds
        with self._lock, self._conn() as conn:
            conn.execute("DELETE FROM jobs WHERE created_at < ?", (cutoff,))

    def create_job(
        self,
        *,
        topic: str,
        focus: str,
        lang: str,
        runner: Callable[[str], None],
        auto_start: bool = True,
    ) -> dict[str, Any]:
        self.prune_old()
        job_id = "job_" + uuid.uuid4().hex[:16]
        read_token = secrets.token_urlsafe(20)
        now = time.time()
        with self._lock, self._conn() as conn:
            conn.execute(
                """
                INSERT INTO jobs(
                    job_id, read_token, topic, focus, lang, status, stage,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'queued', 'queued', ?, ?)
                """,
                (job_id, read_token, topic, focus, lang, now, now),
            )
        if auto_start:
            self._executor.submit(runner, job_id)
        return {
            "job_id": job_id,
            "read_token": read_token,
            "status": "queued",
            "created_at": now,
        }

    def start_job(self, job_id: str, runner: Callable[[str], None]) -> None:
        """Start a queued job's background worker (called strictly after x402 settlement succeeds)."""
        self._executor.submit(runner, job_id)

    def delete_job(self, job_id: str) -> None:
        """Remove an unstarted job if x402 settlement failed."""
        with self._lock, self._conn() as conn:
            conn.execute("DELETE FROM jobs WHERE job_id=?", (job_id,))

    def update_stage(self, job_id: str, status: str, stage: str) -> None:
        with self._lock, self._conn() as conn:
            conn.execute(
                "UPDATE jobs SET status=?, stage=?, updated_at=? WHERE job_id=?",
                (status, stage, time.time(), job_id),
            )

    def complete_job(
        self, job_id: str, result: dict[str, Any], metrics: dict[str, Any]
    ) -> None:
        now = time.time()
        with self._lock, self._conn() as conn:
            conn.execute(
                """
                UPDATE jobs
                SET status='completed', stage='done',
                    result_json=?, metrics_json=?, updated_at=?, completed_at=?
                WHERE job_id=?
                """,
                (
                    json.dumps(result, ensure_ascii=False),
                    json.dumps(metrics, ensure_ascii=False),
                    now,
                    now,
                    job_id,
                ),
            )

    def fail_job(self, job_id: str, error: str) -> None:
        now = time.time()
        with self._lock, self._conn() as conn:
            conn.execute(
                """
                UPDATE jobs
                SET status='failed', stage='failed', error=?, updated_at=?, completed_at=?
                WHERE job_id=?
                """,
                (error[:1000], now, now, job_id),
            )

    def get_job(self, job_id: str, token: str) -> Optional[dict[str, Any]]:
        with self._lock, self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE job_id=?", (job_id,)
            ).fetchone()
        if not row:
            return None
        if not secrets.compare_digest(row["read_token"], token or ""):
            return {"_unauthorized": True}
        out: dict[str, Any] = {
            "job_id": row["job_id"],
            "topic": row["topic"],
            "focus": row["focus"] or "",
            "lang": row["lang"],
            "status": row["status"],
            "stage": row["stage"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "completed_at": row["completed_at"],
        }
        if row["metrics_json"]:
            out["metrics"] = json.loads(row["metrics_json"])
        if row["status"] == "completed" and row["result_json"]:
            out["result"] = json.loads(row["result_json"])
        if row["error"]:
            out["error"] = row["error"]
        return out


job_store = JobStore()
