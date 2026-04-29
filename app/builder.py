"""
Convert a Solidatus JSON model into graph nodes and edges.

Solidatus models use a Layer -> Object -> Attribute/Group hierarchy with
transitions (lineage) between attributes. This module converts that
structure into GraphNode/GraphEdge objects ready for FalkorDB import.

Entity type inference (two strategies, tried in order):
  1. Prefix-based: IDs like LYR-xxx, OBJ-xxx, ATR-xxx, GRP-xxx
  2. Hierarchy-based: when IDs are plain UUIDs, position determines type
"""

import logging
from dataclasses import dataclass, field
from typing import Dict, List, Any, Optional

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# LIGHTWEIGHT GRAPH MODELS (no dependency on backend.common)
# ---------------------------------------------------------------------------

@dataclass
class GraphNode:
    urn: str
    entity_type: str
    display_name: str
    qualified_name: str
    properties: dict
    tags: list = field(default_factory=list)
    description: str = ""
    layer_assignment: str = ""
    source_system: str = ""


@dataclass
class GraphEdge:
    id: str
    source_urn: str
    target_urn: str
    edge_type: str
    properties: dict
    confidence: float | None = None


# ---------------------------------------------------------------------------
# ENTITY TYPE DETECTION
# ---------------------------------------------------------------------------

PREFIX_TO_TYPE = {
    "LYR": "layer",
    "OBJ": "object",
    "ATR": "attribute",
    "GRP": "group",
}


def detect_entity_type_from_prefix(solidatus_id: str) -> Optional[str]:
    """Try to derive entity type from a known Solidatus ID prefix."""
    prefix = solidatus_id.split("-", 1)[0].upper()
    return PREFIX_TO_TYPE.get(prefix)


def infer_entity_types(
    entities: Dict[str, Any],
    root_ids: List[str],
) -> Dict[str, str]:
    """Infer entity type for every entity based on prefix or hierarchy position.

    Strategy:
      1. If the ID has a known prefix (LYR-, OBJ-, ATR-, GRP-), use it.
      2. Otherwise infer from hierarchy position:
         - Listed in roots/layers  ->  "layer"
         - Direct child of a layer ->  "object"
         - Has children itself     ->  "group"
         - Leaf (no children)      ->  "attribute"
    """
    result: Dict[str, str] = {}
    root_set = set(root_ids)

    # Build parent -> children lookup
    children_of: Dict[str, List[str]] = {}
    parent_of: Dict[str, str] = {}
    for eid, edef in entities.items():
        kids = edef.get("children", [])
        children_of[eid] = kids
        for kid in kids:
            parent_of[kid] = eid

    for eid in entities:
        # Strategy 1: prefix-based
        from_prefix = detect_entity_type_from_prefix(eid)
        if from_prefix is not None:
            result[eid] = from_prefix
            continue

        # Strategy 2: hierarchy-based
        if eid in root_set:
            result[eid] = "layer"
        elif parent_of.get(eid) in root_set or result.get(parent_of.get(eid, "")) == "layer":
            has_kids = bool(children_of.get(eid))
            result[eid] = "object" if has_kids else "attribute"
        elif children_of.get(eid):
            result[eid] = "group"
        else:
            result[eid] = "attribute"

    return result


# ---------------------------------------------------------------------------
# GRAPH BUILDER
# ---------------------------------------------------------------------------

class SolidatusGraphBuilder:
    """Converts a Solidatus JSON export into GraphNode/GraphEdge lists."""

    def __init__(self, source_system: str = "solidatus"):
        self.source_system = source_system
        self.nodes: List[GraphNode] = []
        self.edges: List[GraphEdge] = []
        self._urn_map: Dict[str, str] = {}  # solidatus_id -> synodic URN

    def _make_urn(self, entity_type: str, solidatus_id: str) -> str:
        return f"urn:synodic:{self.source_system}:{entity_type}:{solidatus_id}"

    def _get_or_create_urn(self, solidatus_id: str, entity_type: str = "object") -> str:
        if solidatus_id not in self._urn_map:
            self._urn_map[solidatus_id] = self._make_urn(entity_type, solidatus_id)
        return self._urn_map[solidatus_id]

    def build(self, data: Dict[str, Any]) -> None:
        """Parse a Solidatus JSON export and populate nodes + edges."""
        entities = data.get("entities", {})
        root_ids: List[str] = data.get("layers", []) or data.get("roots", [])
        transitions = data.get("transitions", {})

        # Pre-pass: Infer entity types
        type_map = infer_entity_types(entities, root_ids)

        # Pass 1: Create nodes for every entity
        for solidatus_id, entity_def in entities.items():
            entity_type = type_map.get(solidatus_id, "object")
            urn = self._get_or_create_urn(solidatus_id, entity_type)

            props = dict(entity_def.get("properties", {}))
            props["solidatusId"] = solidatus_id

            if solidatus_id in root_ids:
                props["isLayer"] = True

            self.nodes.append(GraphNode(
                urn=urn,
                entity_type=entity_type,
                display_name=entity_def.get("name", solidatus_id),
                qualified_name=entity_def.get("name", solidatus_id),
                properties=props,
                tags=[],
            ))

        # Pass 2: Create containment edges (parent -> child)
        for solidatus_id, entity_def in entities.items():
            children = entity_def.get("children", [])
            parent_urn = self._get_or_create_urn(solidatus_id)

            for child_id in children:
                if child_id not in entities:
                    logger.warning(
                        "Child %s referenced by %s not found — skipping",
                        child_id, solidatus_id,
                    )
                    continue

                child_urn = self._get_or_create_urn(child_id)
                self.edges.append(GraphEdge(
                    id=f"has-{parent_urn}-{child_urn}",
                    source_urn=parent_urn,
                    target_urn=child_urn,
                    edge_type="HAS",
                    properties={},
                ))

        # Pass 3: Create lineage edges (transitions)
        for tid, transition_def in transitions.items():
            source_id = transition_def.get("source")
            target_id = transition_def.get("target")

            if not source_id or not target_id:
                logger.warning("Transition %s missing source/target — skipping", tid)
                continue

            # Create placeholder nodes for external references
            for ref_id in (source_id, target_id):
                if ref_id not in entities and ref_id not in self._urn_map:
                    ref_type = detect_entity_type_from_prefix(ref_id) or "attribute"
                    logger.info("Creating placeholder for external ref %s", ref_id)
                    urn = self._get_or_create_urn(ref_id, ref_type)
                    self.nodes.append(GraphNode(
                        urn=urn,
                        entity_type=ref_type,
                        display_name=ref_id,
                        qualified_name=ref_id,
                        properties={"solidatusId": ref_id, "placeholder": True},
                        tags=[],
                    ))

            source_urn = self._get_or_create_urn(source_id)
            target_urn = self._get_or_create_urn(target_id)

            props = dict(transition_def.get("properties", {}))
            props["solidatusTransitionId"] = tid

            confidence = props.pop("confidence", None)

            self.edges.append(GraphEdge(
                id=f"flows-{source_urn}-{target_urn}",
                source_urn=source_urn,
                target_urn=target_urn,
                edge_type="FLOWS_TO",
                properties=props,
                confidence=confidence,
            ))

    def stats(self) -> dict:
        """Return summary statistics."""
        type_counts: Dict[str, int] = {}
        for n in self.nodes:
            type_counts[n.entity_type] = type_counts.get(n.entity_type, 0) + 1

        edge_counts: Dict[str, int] = {}
        for e in self.edges:
            edge_counts[e.edge_type] = edge_counts.get(e.edge_type, 0) + 1

        return {
            "nodes": len(self.nodes),
            "node_types": type_counts,
            "edges": len(self.edges),
            "edge_types": edge_counts,
        }
