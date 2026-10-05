"""T478 configured-production composition contract for PATH, SCREEN, and ASK."""

from __future__ import annotations

from collections.abc import Mapping
from importlib import import_module
from typing import Any, cast

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute

_CHAIN_ID = "d1000000-0000-4000-8000-000000000001"
_SOURCE_ID = "d2000000-0000-4000-8000-000000000002"
_TARGET_ID = "d3000000-0000-4000-8000-000000000003"
_AS_OF = "2026-09-09T00:00:00Z"


class _NoGenericStorage:
    """Production query composition may not rediscover facts through a broad handle."""

    def __getattr__(self, name: str) -> object:
        raise AssertionError(f"configured query composition attempted generic storage access: {name}")


class _PathPort:
    def __init__(self) -> None:
        self.requests: list[Mapping[str, object]] = []

    def path(self, request: Mapping[str, object]) -> Mapping[str, object]:
        self.requests.append(request)
        return {
            "document_type": "PATH_RESULT",
            "outcome": "determinate",
            "ordered_hops": [{"citation_chain": {"citation_chain_id": _CHAIN_ID}}],
        }


class _ScreenPort:
    def __init__(self) -> None:
        self.requests: list[Mapping[str, object]] = []

    def screen(self, request: Mapping[str, object]) -> Mapping[str, object]:
        self.requests.append(request)
        return {
            "document_type": "SCREEN_RESULT",
            "rows": [{"citations": [{"citation_chain_id": _CHAIN_ID}]}],
        }


class _AskPort:
    def __init__(self) -> None:
        self.requests: list[Mapping[str, object]] = []

    def ask(self, request: Mapping[str, object]) -> Mapping[str, object]:
        self.requests.append(request)
        if request["question"] == "What cannot accepted knowledge establish?":
            return {
                "document_type": "ASK_RESULT",
                "outcome": "abstain",
                "assertions": [],
                "missing_knowledge": ["No accepted fact supports that proposition"],
                "follow_up": ["Research a dated primary source"],
            }
        return {
            "document_type": "ASK_RESULT",
            "outcome": "answered",
            "assertions": [{"citations": [{"citation_chain_id": _CHAIN_ID}]}],
            "citations": [{"citation_chain_id": _CHAIN_ID}],
        }


def _configured_ports(
    path_port: _PathPort,
    screen_port: _ScreenPort,
    ask_port: _AskPort,
) -> object:
    runtime = import_module("nodetrust_api.runtime")
    adapter_type = getattr(runtime, "PostgresAcceptedKnowledgePorts", None)
    assert isinstance(adapter_type, type), (
        "configured production must expose PostgresAcceptedKnowledgePorts"
    )
    try:
        return adapter_type(
            storage_read_port=_NoGenericStorage(),
            run_submission_port=object(),
            path_port=path_port,
            screen_port=screen_port,
            ask_port=ask_port,
        )
    except TypeError as error:
        pytest.fail(
            "PostgresAcceptedKnowledgePorts must accept narrow path_port, screen_port, and "
            f"ask_port dependencies; it must not compose queries from a generic handle: {error}",
            pytrace=False,
        )


def _route(app: FastAPI, path: str) -> APIRoute:
    matches = [
        route
        for route in app.routes
        if isinstance(route, APIRoute) and route.path == path and route.methods == {"POST"}
    ]
    assert len(matches) == 1, f"configured production must expose one POST {path} route"
    return matches[0]


def test_configured_postgres_composition_exposes_narrow_provenance_backed_queries() -> None:
    path_port = _PathPort()
    screen_port = _ScreenPort()
    ask_port = _AskPort()
    ports = _configured_ports(path_port, screen_port, ask_port)

    for forbidden_capability in (
        "connection",
        "database",
        "execute",
        "graph",
        "neo4j",
        "query",
        "session",
    ):
        assert not hasattr(ports, forbidden_capability)

    api_main = import_module("nodetrust_api.main")
    create_app = getattr(api_main, "create_app", None)
    assert callable(create_app), "configured production must use the public create_app factory"
    app = cast(FastAPI, create_app(ports))
    contracts = import_module("nodetrust_contracts")
    assert _route(app, "/paths").response_model is contracts.QueryPath
    assert _route(app, "/screens").response_model is contracts.QueryScreen
    assert _route(app, "/asks").response_model is contracts.QueryAsk

    path_request = {
        "document_type": "PATH_REQUEST",
        "schema_version": "1.0.0",
        "source_entity_ref": _SOURCE_ID,
        "target_entity_ref": _TARGET_ID,
        "as_of": _AS_OF,
        "temporal_view": "belief",
    }
    screen_request = {
        "document_type": "SCREEN_REQUEST",
        "schema_version": "1.0.0",
        "entity_refs": ["Northwind Trading"],
        "as_of": _AS_OF,
        "topics": ["sanctions"],
    }
    ask_request = {
        "document_type": "ASK_REQUEST",
        "schema_version": "1.0.0",
        "question": "What accepted ownership evidence links Northwind to the target?",
        "as_of": _AS_OF,
        "scope": [_SOURCE_ID, _TARGET_ID],
    }

    path = cast(Any, ports).path(path_request)
    screen = cast(Any, ports).screen(screen_request)
    answer = cast(Any, ports).ask(ask_request)

    assert path_port.requests == [path_request]
    assert screen_port.requests == [screen_request]
    assert ask_port.requests == [ask_request]
    assert path["ordered_hops"][0]["citation_chain"]["citation_chain_id"] == _CHAIN_ID
    assert screen["rows"][0]["citations"][0]["citation_chain_id"] == _CHAIN_ID
    assert answer["assertions"][0]["citations"][0]["citation_chain_id"] == _CHAIN_ID
    assert answer["citations"][0]["citation_chain_id"] == _CHAIN_ID

    unsupported = cast(Any, ports).ask(
        {
            **ask_request,
            "question": "What cannot accepted knowledge establish?",
        }
    )
    assert unsupported["outcome"] == "abstain"
    assert unsupported["assertions"] == []
    assert unsupported["missing_knowledge"]


def test_configured_production_does_not_accept_a_derived_graph_fallback() -> None:
    path_port = _PathPort()
    screen_port = _ScreenPort()
    ask_port = _AskPort()
    ports = _configured_ports(path_port, screen_port, ask_port)

    with pytest.raises(TypeError):
        cast(Any, type(ports))(
            storage_read_port=_NoGenericStorage(),
            run_submission_port=object(),
            path_port=path_port,
            screen_port=screen_port,
            ask_port=ask_port,
            neo4j_fallback=object(),
        )
    assert path_port.requests == []
    assert screen_port.requests == []
    assert ask_port.requests == []
