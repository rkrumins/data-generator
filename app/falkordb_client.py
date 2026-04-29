"""
Lightweight async FalkorDB client for graph writes.

Uses the falkordb Python package directly with raw Cypher queries.
No connection pooling, no Redis cache -- just the essential UNWIND+MERGE
operations needed to push generated Solidatus models into FalkorDB.
"""

import json
import logging
from collections import defaultdict
from typing import List

from falkordb import FalkorDB

from .builder import GraphNode, GraphEdge

logger = logging.getLogger(__name__)

BATCH_SIZE = 500


def _sanitize_label(s: str) -> str:
    """Alphanumeric + underscore only (matching FalkorDBProvider convention)."""
    return "".join(c if c.isalnum() or c == "_" else "_" for c in str(s))


class FalkorDBClient:
    """Minimal FalkorDB client for bulk graph writes."""

    def __init__(self, host: str = "localhost", port: int = 6379):
        self._host = host
        self._port = port
        self._db: FalkorDB | None = None

    def connect(self):
        self._db = FalkorDB(host=self._host, port=self._port)
        logger.info("Connected to FalkorDB at %s:%d", self._host, self._port)

    def _graph(self, graph_name: str):
        if self._db is None:
            raise RuntimeError("Not connected -- call connect() first")
        return self._db.select_graph(graph_name)

    def push_nodes(
        self, graph_name: str, nodes: List[GraphNode], batch_size: int = BATCH_SIZE
    ) -> int:
        """Push nodes to FalkorDB using UNWIND+MERGE, grouped by label."""
        graph = self._graph(graph_name)

        # Group nodes by entity_type (label)
        by_label: dict[str, list[dict]] = defaultdict(list)
        for node in nodes:
            label = _sanitize_label(node.entity_type)
            by_label[label].append({
                "urn": node.urn,
                "displayName": node.display_name or "",
                "qualifiedName": node.qualified_name or "",
                "description": node.description or "",
                "properties": json.dumps(node.properties),
                "tags": json.dumps(node.tags or []),
                "sourceSystem": node.source_system or "",
            })

        pushed = 0
        for label, items in by_label.items():
            query = (
                f"UNWIND $batch AS item "
                f"MERGE (n:{label} {{urn: item.urn}}) "
                f"SET n.displayName = item.displayName, "
                f"n.qualifiedName = item.qualifiedName, "
                f"n.description = item.description, "
                f"n.properties = item.properties, "
                f"n.tags = item.tags, "
                f"n.sourceSystem = item.sourceSystem"
            )
            for i in range(0, len(items), batch_size):
                batch = items[i : i + batch_size]
                graph.query(query, {"batch": batch})
                pushed += len(batch)
                logger.debug("Pushed %d/%d nodes (label=%s)", pushed, len(nodes), label)

        return pushed

    def push_edges(
        self, graph_name: str, edges: List[GraphEdge], batch_size: int = BATCH_SIZE
    ) -> int:
        """Push edges to FalkorDB using MATCH+MATCH+MERGE, grouped by type."""
        graph = self._graph(graph_name)

        # Group edges by edge_type (relationship type)
        by_type: dict[str, list[dict]] = defaultdict(list)
        for edge in edges:
            rel_type = _sanitize_label(edge.edge_type)
            by_type[rel_type].append({
                "src": edge.source_urn,
                "tgt": edge.target_urn,
                "eid": edge.id,
                "conf": edge.confidence,
                "props": json.dumps(edge.properties),
            })

        pushed = 0
        for rel_type, items in by_type.items():
            query = (
                f"UNWIND $batch AS item "
                f"MATCH (a {{urn: item.src}}) "
                f"MATCH (b {{urn: item.tgt}}) "
                f"MERGE (a)-[r:{rel_type}]->(b) "
                f"SET r.id = item.eid, r.confidence = item.conf, "
                f"r.properties = item.props"
            )
            for i in range(0, len(items), batch_size):
                batch = items[i : i + batch_size]
                graph.query(query, {"batch": batch})
                pushed += len(batch)
                logger.debug("Pushed %d/%d edges (type=%s)", pushed, len(edges), rel_type)

        return pushed

    def ensure_indices(self, graph_name: str, labels: set[str]):
        """Create indices on (urn, displayName, qualifiedName) for each label."""
        graph = self._graph(graph_name)
        properties = ["urn", "displayName", "qualifiedName"]

        for label in labels:
            safe_label = _sanitize_label(label)
            for prop in properties:
                try:
                    graph.query(f"CREATE INDEX FOR (n:{safe_label}) ON (n.{prop})")
                except Exception:
                    pass  # Index already exists -- idempotent

        logger.info("Ensured indices for %d labels", len(labels))

    def close(self):
        self._db = None
