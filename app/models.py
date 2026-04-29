"""
In-memory job tracking store.

Jobs are ephemeral -- they don't survive restarts. This is appropriate
for a test/demo utility service.
"""

import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _job_id() -> str:
    return f"solgen_{uuid.uuid4().hex[:12]}"


@dataclass
class GeneratorJob:
    id: str
    status: str  # pending | running | completed | failed
    graph_name: str
    params: dict
    progress: int = 0
    total_entities: int = 0
    total_transitions: int = 0
    nodes_pushed: int = 0
    edges_pushed: int = 0
    error_message: Optional[str] = None
    created_at: str = field(default_factory=_now)
    started_at: Optional[str] = None
    completed_at: Optional[str] = None


class JobStore:
    """Thread-safe in-memory job registry."""

    def __init__(self):
        self._jobs: dict[str, GeneratorJob] = {}
        self._lock = threading.Lock()

    def create(self, graph_name: str, params: dict) -> GeneratorJob:
        job = GeneratorJob(
            id=_job_id(),
            status="pending",
            graph_name=graph_name,
            params=params,
        )
        with self._lock:
            self._jobs[job.id] = job
        return job

    def get(self, job_id: str) -> Optional[GeneratorJob]:
        with self._lock:
            return self._jobs.get(job_id)

    def list_jobs(self, limit: int = 20) -> list[GeneratorJob]:
        with self._lock:
            jobs = sorted(
                self._jobs.values(),
                key=lambda j: j.created_at,
                reverse=True,
            )
            return jobs[:limit]

    def update(self, job_id: str, **fields):
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            for key, value in fields.items():
                if hasattr(job, key):
                    setattr(job, key, value)
