"""
Solidatus Generator Service -- orchestrates generate -> build -> push.
"""

import asyncio
import logging

from .builder import SolidatusGraphBuilder
from .falkordb_client import FalkorDBClient
from .generator import SolidatusModelGenerator
from .models import GeneratorJob, JobStore, _now
from .schemas import GenerateRequest

logger = logging.getLogger(__name__)


class SolidatusGeneratorService:
    """Orchestrates model generation and FalkorDB import."""

    def __init__(self, job_store: JobStore, client: FalkorDBClient):
        self._store = job_store
        self._client = client
        self._active_tasks: dict[str, asyncio.Task] = {}

    def trigger(self, request: GenerateRequest) -> GeneratorJob:
        """Create a job and dispatch background execution."""
        params = request.model_dump(by_alias=False)
        graph_name = params.pop("graph_name")

        job = self._store.create(graph_name=graph_name, params=params)

        task = asyncio.create_task(
            self._execute(job.id), name=f"solgen-{job.id}"
        )
        self._active_tasks[job.id] = task
        task.add_done_callback(lambda t: self._on_done(job.id, t))

        return job

    def _on_done(self, job_id: str, task: asyncio.Task):
        self._active_tasks.pop(job_id, None)
        if task.cancelled():
            self._store.update(job_id, status="failed", error_message="Cancelled")
        elif task.exception():
            exc = task.exception()
            logger.error("Job %s failed: %s", job_id, exc)

    async def _execute(self, job_id: str):
        job = self._store.get(job_id)
        if job is None:
            return

        self._store.update(job_id, status="running", started_at=_now())
        params = job.params

        try:
            # Phase 1: Generate model
            logger.info("[%s] Generating model (layers=%d)...", job_id, params["num_layers"])
            gen = SolidatusModelGenerator(
                num_layers=params["num_layers"],
                objects_per_layer=(params["min_objects_per_layer"], params["max_objects_per_layer"]),
                attrs_per_object=(params["min_attrs_per_object"], params["max_attrs_per_object"]),
                groups_chance=params["groups_chance"],
                transition_density=params["transition_density"],
                seed=params.get("seed"),
            )
            model = gen.generate()

            total_entities = len(model["entities"])
            total_transitions = len(model["transitions"])
            self._store.update(
                job_id,
                progress=20,
                total_entities=total_entities,
                total_transitions=total_transitions,
            )
            logger.info(
                "[%s] Generated %d entities, %d transitions",
                job_id, total_entities, total_transitions,
            )

            # Phase 2: Build graph objects
            logger.info("[%s] Building graph nodes/edges...", job_id)
            builder = SolidatusGraphBuilder(source_system=params.get("source_system", "solidatus"))
            builder.build(model)
            self._store.update(job_id, progress=40)

            total_nodes = len(builder.nodes)
            total_edges = len(builder.edges)
            logger.info("[%s] Built %d nodes, %d edges", job_id, total_nodes, total_edges)

            # Phase 3: Push nodes to FalkorDB
            logger.info("[%s] Pushing %d nodes to graph '%s'...", job_id, total_nodes, job.graph_name)
            chunk = 10_000
            for i in range(0, total_nodes, chunk):
                batch_nodes = builder.nodes[i : i + chunk]
                self._client.push_nodes(job.graph_name, batch_nodes)
                pushed = min(i + chunk, total_nodes)
                pct = 40 + int(30 * pushed / max(total_nodes, 1))
                self._store.update(job_id, progress=pct, nodes_pushed=pushed)
                # Yield to event loop between chunks
                await asyncio.sleep(0)

            # Phase 4: Push edges to FalkorDB
            logger.info("[%s] Pushing %d edges...", job_id, total_edges)
            for i in range(0, total_edges, chunk):
                batch_edges = builder.edges[i : i + chunk]
                self._client.push_edges(job.graph_name, batch_edges)
                pushed = min(i + chunk, total_edges)
                pct = 70 + int(25 * pushed / max(total_edges, 1))
                self._store.update(job_id, progress=pct, edges_pushed=pushed)
                await asyncio.sleep(0)

            # Phase 5: Ensure indices
            logger.info("[%s] Creating indices...", job_id)
            labels = {n.entity_type for n in builder.nodes}
            self._client.ensure_indices(job.graph_name, labels)

            self._store.update(
                job_id,
                status="completed",
                progress=100,
                nodes_pushed=total_nodes,
                edges_pushed=total_edges,
                completed_at=_now(),
            )
            logger.info("[%s] Complete! %d nodes, %d edges pushed", job_id, total_nodes, total_edges)

        except Exception as exc:
            logger.exception("[%s] Failed: %s", job_id, exc)
            self._store.update(
                job_id,
                status="failed",
                error_message=str(exc)[:2000],
                completed_at=_now(),
            )
            raise
