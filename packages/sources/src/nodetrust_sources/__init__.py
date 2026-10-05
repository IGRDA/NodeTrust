"""Public Source port, policy, storage, and M1 adapter composition."""

from __future__ import annotations

from collections.abc import Callable, Mapping

from .adapters import M1_ADAPTER_IDS, DelegatingM1Source, create_m1_source, create_runtime_source
from .blob_store import ContentAddressedBlobStore, create_verified_blob_reader
from .mcp_registry import get_runtime_mcp_registry
from .policy import ClockBoundary, SourceAdmission, admit_source
from .port import Source, SourceRefusal, SourceRefusalReason
from .web import WebSources as WebSources
from .web import validate_public_url as validate_public_url


def create_source(
    *,
    adapter_id: str,
    source: Mapping[str, object],
    retrieve: Callable[[Mapping[str, object]], Mapping[str, object]],
    preserve: Callable[[str, bytes], str],
    acquire_rate_limit: Callable[[str], bool],
) -> Source:
    """Compose a thin retriever behind the one shared Source boundary."""

    return create_m1_source(
        adapter_id=adapter_id,
        source=source,
        retrieve=retrieve,
        preserve=preserve,
        acquire_rate_limit=acquire_rate_limit,
    )


__all__ = (
    "ContentAddressedBlobStore",
    "ClockBoundary",
    "DelegatingM1Source",
    "M1_ADAPTER_IDS",
    "Source",
    "SourceAdmission",
    "SourceRefusal",
    "SourceRefusalReason",
    "admit_source",
    "create_source",
    "create_verified_blob_reader",
    "create_runtime_source",
    "get_runtime_mcp_registry",
)
