"""Pydantic request/response models for the Solidatus Generator API."""

from typing import Optional

from pydantic import BaseModel, Field, model_validator


class GenerateRequest(BaseModel):
    """Parameters for generating a Solidatus model and importing it into FalkorDB."""

    graph_name: str = Field(alias="graphName")
    num_layers: int = Field(4, alias="numLayers", ge=1, le=50)
    min_objects_per_layer: int = Field(2, alias="minObjectsPerLayer", ge=1, le=50)
    max_objects_per_layer: int = Field(4, alias="maxObjectsPerLayer", ge=1, le=50)
    min_attrs_per_object: int = Field(3, alias="minAttrsPerObject", ge=1, le=50)
    max_attrs_per_object: int = Field(8, alias="maxAttrsPerObject", ge=1, le=50)
    groups_chance: float = Field(0.2, alias="groupsChance", ge=0.0, le=1.0)
    transition_density: float = Field(0.4, alias="transitionDensity", ge=0.0, le=1.0)
    seed: Optional[int] = None
    source_system: str = Field("solidatus", alias="sourceSystem")

    model_config = {"populate_by_name": True}

    @model_validator(mode="after")
    def validate_ranges(self):
        if self.max_objects_per_layer < self.min_objects_per_layer:
            raise ValueError("maxObjectsPerLayer must be >= minObjectsPerLayer")
        if self.max_attrs_per_object < self.min_attrs_per_object:
            raise ValueError("maxAttrsPerObject must be >= minAttrsPerObject")
        return self


class JobResponse(BaseModel):
    """Status response for a generation job."""

    id: str
    status: str
    graph_name: str = Field(alias="graphName")
    progress: int
    total_entities: int = Field(0, alias="totalEntities")
    total_transitions: int = Field(0, alias="totalTransitions")
    nodes_pushed: int = Field(0, alias="nodesPushed")
    edges_pushed: int = Field(0, alias="edgesPushed")
    error_message: Optional[str] = Field(None, alias="errorMessage")
    created_at: str = Field(alias="createdAt")
    started_at: Optional[str] = Field(None, alias="startedAt")
    completed_at: Optional[str] = Field(None, alias="completedAt")

    model_config = {"populate_by_name": True}
