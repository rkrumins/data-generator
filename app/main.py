"""
Solidatus Generator Service -- standalone FastAPI app.

Generates synthetic Solidatus models of any size and pushes them
directly into FalkorDB on demand.
"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query, Response

from .config import settings
from .falkordb_client import FalkorDBClient
from .models import JobStore
from .schemas import GenerateRequest, JobResponse
from .service import SolidatusGeneratorService

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(name)s  %(levelname)s  %(message)s",
)
logger = logging.getLogger(__name__)


# -- Singletons initialised in lifespan --
_job_store = JobStore()
_client = FalkorDBClient(host=settings.falkordb_host, port=settings.falkordb_port)
_service: SolidatusGeneratorService | None = None


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _service

    _client.connect()
    _service = SolidatusGeneratorService(job_store=_job_store, client=_client)
    logger.info(
        "Solidatus Generator Service started (FalkorDB=%s:%d)",
        settings.falkordb_host, settings.falkordb_port,
    )

    yield

    _client.close()
    logger.info("Solidatus Generator Service stopped")


app = FastAPI(
    title="Solidatus Generator Service",
    description="Generate and import synthetic Solidatus models into FalkorDB on demand.",
    version="1.0.0",
    lifespan=lifespan,
)


def _get_service() -> SolidatusGeneratorService:
    if _service is None:
        raise HTTPException(503, "Service not initialised")
    return _service


def _job_to_response(job) -> JobResponse:
    return JobResponse(
        id=job.id,
        status=job.status,
        graphName=job.graph_name,
        progress=job.progress,
        totalEntities=job.total_entities,
        totalTransitions=job.total_transitions,
        nodesPushed=job.nodes_pushed,
        edgesPushed=job.edges_pushed,
        errorMessage=job.error_message,
        createdAt=job.created_at,
        startedAt=job.started_at,
        completedAt=job.completed_at,
    )


# ---------------------------------------------------------------------------
# ENDPOINTS
# ---------------------------------------------------------------------------


@app.post(
    "/api/v1/solidatus-generator/jobs",
    response_model=JobResponse,
    status_code=202,
    summary="Trigger generation and import of a synthetic Solidatus model",
)
async def trigger_generation(body: GenerateRequest, response: Response):
    svc = _get_service()
    job = svc.trigger(body)
    response.headers["Location"] = f"/api/v1/solidatus-generator/jobs/{job.id}"
    return _job_to_response(job)


@app.get(
    "/api/v1/solidatus-generator/jobs",
    response_model=list[JobResponse],
    summary="List generation jobs",
)
async def list_jobs(limit: int = Query(20, ge=1, le=100)):
    svc = _get_service()
    jobs = svc._store.list_jobs(limit=limit)
    return [_job_to_response(j) for j in jobs]


@app.get(
    "/api/v1/solidatus-generator/jobs/{job_id}",
    response_model=JobResponse,
    summary="Get generation job status",
)
async def get_job(job_id: str):
    svc = _get_service()
    job = svc._store.get(job_id)
    if job is None:
        raise HTTPException(404, f"Job not found: {job_id}")
    return _job_to_response(job)


@app.get("/health", summary="Health check")
async def health():
    return {"status": "ok"}
