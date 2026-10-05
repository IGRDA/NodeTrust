"""Production composition for the PostgreSQL-derived Neo4j projection."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from importlib import import_module
from typing import Protocol, cast

from .neo4j import Neo4jCheckpointStore, Neo4jProjectionSink
from .projector import OutboxProjector, OutboxReader, ProjectionError

type _QueryRecord = Mapping[str, object]
type _QueryResult = tuple[Sequence[_QueryRecord], object | None, Sequence[str]]


class _RuntimeDriver(Protocol):
    def verify_connectivity(self) -> None:
        """Fail unless the configured Neo4j endpoint is reachable."""

    def execute_query(
        self,
        query_: str,
        *,
        parameters_: Mapping[str, object] | None = None,
        database_: str | None = None,
    ) -> _QueryResult:
        """Execute one parameterized Cypher statement."""

    def close(self) -> None:
        """Release endpoint resources."""


class _DriverFactory(Protocol):
    def __call__(
        self,
        uri: str,
        *,
        auth: tuple[str, str],
    ) -> object:
        """Construct a Neo4j driver without exposing it to the application."""


def _required_text(value: object, *, code: str, maximum: int | None = None) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ProjectionError(code)
    if maximum is not None and len(value) > maximum:
        raise ProjectionError(code)
    return value


def _default_driver_factory(uri: str, *, auth: tuple[str, str]) -> object:
    """Resolve the optional Neo4j dependency only when composition is requested."""

    module = import_module("neo4j")
    graph_database = getattr(module, "GraphDatabase")
    factory = getattr(graph_database, "driver")
    if not callable(factory):
        raise TypeError("Neo4j GraphDatabase.driver is unavailable")
    return factory(uri, auth=auth)


def _close_without_leaking(driver: object) -> None:
    closer = getattr(driver, "close", None)
    if not callable(closer):
        return
    try:
        closer()
    except Exception:
        pass


class Neo4jProjectionRuntime:
    """Own one verified driver and expose only incremental or event-zero replay."""

    __slots__ = ("__closed", "__driver", "__projector")

    def __init__(
        self,
        *,
        driver: _RuntimeDriver,
        projector: OutboxProjector,
    ) -> None:
        self.__driver = driver
        self.__projector = projector
        self.__closed = False

    def apply_available(self) -> int:
        """Project the authoritative suffix after the durable Neo4j checkpoint."""

        return self.__run(self.__projector.apply_available)

    def rebuild_from_event_zero(self) -> int:
        """Delete the derived view and replay PostgreSQL authority from event zero."""

        return self.__run(self.__projector.rebuild_from_event_zero)

    def close(self) -> None:
        """Release the package-owned Neo4j driver exactly once."""

        if self.__closed:
            return
        self.__closed = True
        closer = getattr(self.__driver, "close", None)
        if not callable(closer):
            raise ProjectionError("neo4j-close-failed")
        try:
            closer()
        except Exception:
            raise ProjectionError("neo4j-close-failed") from None

    def __enter__(self) -> Neo4jProjectionRuntime:
        if self.__closed:
            raise ProjectionError("neo4j-runtime-closed")
        return self

    def __exit__(self, *_error: object) -> None:
        self.close()

    def __repr__(self) -> str:
        state = "closed" if self.__closed else "ready"
        return f"Neo4jProjectionRuntime(state={state!r})"

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass

    def __run(self, operation: Callable[[], int]) -> int:
        if self.__closed:
            raise ProjectionError("neo4j-runtime-closed")
        try:
            return operation()
        except ProjectionError:
            self.__abort()
            raise
        except Exception:
            self.__abort()
            raise ProjectionError("neo4j-projection-failed") from None

    def __abort(self) -> None:
        if self.__closed:
            return
        self.__closed = True
        _close_without_leaking(self.__driver)


def create_neo4j_runtime(
    *,
    uri: str,
    username: str,
    password: str,
    database: str,
    projection_name: str,
    outbox: OutboxReader,
    driver_factory: _DriverFactory | None = None,
) -> Neo4jProjectionRuntime:
    """Construct and verify the capability-minimal production projection runtime."""

    safe_uri = _required_text(uri, code="neo4j-uri-invalid")
    safe_username = _required_text(username, code="neo4j-username-invalid")
    secret = _required_text(password, code="neo4j-password-invalid")
    safe_database = _required_text(database, code="neo4j-database-invalid", maximum=256)
    safe_projection_name = _required_text(
        projection_name,
        code="projection-name-invalid",
        maximum=256,
    )
    selected_factory: _DriverFactory
    if driver_factory is None:
        selected_factory = _default_driver_factory
    elif callable(driver_factory):
        selected_factory = driver_factory
    else:
        raise ProjectionError("neo4j-driver-factory-invalid")

    try:
        raw_driver = selected_factory(safe_uri, auth=(safe_username, secret))
    except Exception:
        raise ProjectionError("neo4j-connectivity-failed") from None

    verifier = getattr(raw_driver, "verify_connectivity", None)
    if not callable(verifier):
        _close_without_leaking(raw_driver)
        raise ProjectionError("neo4j-connectivity-failed")
    try:
        verifier()
    except Exception:
        _close_without_leaking(raw_driver)
        raise ProjectionError("neo4j-connectivity-failed") from None

    driver = cast(_RuntimeDriver, raw_driver)
    try:
        sink = Neo4jProjectionSink(
            driver=driver,
            database=safe_database,
            projection_name=safe_projection_name,
        )
        checkpoint = Neo4jCheckpointStore(
            driver=driver,
            database=safe_database,
            projection_name=safe_projection_name,
        )
        projector = OutboxProjector(
            outbox=outbox,
            sink=sink,
            checkpoint=checkpoint,
        )
    except ProjectionError:
        _close_without_leaking(driver)
        raise
    except Exception:
        _close_without_leaking(driver)
        raise ProjectionError("neo4j-runtime-invalid") from None
    return Neo4jProjectionRuntime(driver=driver, projector=projector)


__all__ = ["create_neo4j_runtime"]
