"""The research loop: a name in, evidence-backed facts with provenance out (spec 005).

`packages/orchestration.M1ApplicationPipeline` has always been the clean composition of the
nine ports, and nothing in `apps/` ever constructed it. This package supplies the adapters and
constructs it, keeping the Producer and Committer capabilities in distinct objects so the
pipeline's own `_reject_collapsed_capabilities` guard stays meaningful (INV-109).
"""

from .adapters import (
    DeterministicAdjudicator,
    GleifResearchSource,
    OutboxProjection,
    RetainedDocumentStore,
    SecurityDefinerCommitter,
    StructuredExtractor,
    build_pipeline,
)
from .keys import DEV_KEY_ID, ensure_dev_signing_key
from .run import ResearchOutcome, research_name

__all__ = [
    "DEV_KEY_ID",
    "DeterministicAdjudicator",
    "GleifResearchSource",
    "OutboxProjection",
    "ResearchOutcome",
    "RetainedDocumentStore",
    "SecurityDefinerCommitter",
    "StructuredExtractor",
    "build_pipeline",
    "ensure_dev_signing_key",
    "research_name",
]
