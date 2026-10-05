"""FR-115: the five contract defects `003` recorded in its spec and left open.

Each was a place where the browser client and the contract disagreed, invisible because every
browser test was a `route.fulfill` mock. One test per defect.
"""

from __future__ import annotations

import json
from importlib import import_module
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).resolve().parents[3]
WEB = ROOT / "apps/web/src"


def test_profile_client_reads_the_field_the_contract_returns() -> None:
    """Defect 1: the client read `profile.exposure_summary`; QueryProfile returns `exposure`."""

    schema = json.loads(
        (ROOT / "contracts/schema/query_profile.schema.json").read_text(encoding="utf-8")
    )
    served = set(cast(dict[str, Any], schema["properties"]).keys())
    assert "exposure" in served
    assert "exposure_summary" not in served

    client = (WEB / "api/client.ts").read_text(encoding="utf-8")
    assert "exposure_summary" not in client, (
        "the client still reads a field the PROFILE contract never returns"
    )


def test_ask_client_does_not_expect_a_field_the_contract_forbids() -> None:
    """Defect 2: the client expected `AskResponse.audit[]`; QueryAsk forbids extra properties."""

    schema = json.loads(
        (ROOT / "contracts/schema/query_ask.schema.json").read_text(encoding="utf-8")
    )
    assert schema.get("additionalProperties") is False
    assert "audit" not in cast(dict[str, Any], schema["properties"])

    client = (WEB / "api/client.ts").read_text(encoding="utf-8")
    assert "AskAuditEntry" not in client, "the client still models a field ASK cannot return"


def test_path_client_matches_the_served_path_shape() -> None:
    """Defect 3: the client expected `status`/`lower`/`upper`/`paths[].edges`; PATH returns
    `outcome`/`exposure_derivation`/`ordered_hops`, and `weakest_hop` is an integer."""

    schema = json.loads(
        (ROOT / "contracts/schema/query_path.schema.json").read_text(encoding="utf-8")
    )
    served = set(cast(dict[str, Any], schema["properties"]).keys())
    assert {"outcome", "ordered_hops"} <= served
    assert "status" not in served and "paths" not in served

    client = (WEB / "api/client.ts").read_text(encoding="utf-8")
    # Stronger than checking the fields: the client no longer restates the shape at all, so it
    # cannot drift from it again. `QueryPathResult` is generated from CTR-018.
    assert "export type PathResult = QueryPathResult;" in client
    assert "export interface PathResult" not in client


def test_watch_targets_remains_unmounted_and_the_reason_is_recorded() -> None:
    """Defect 4 is deliberately NOT repaired by `004`, and this test pins why.

    `create_watch_target_router` requires a `WatchTargetStore` with `create`/`list`. No such
    store exists: there is no `watch_targets` table, no commit function and no read model, and
    the router is used only by the test-only `create_m6_screen_api`. Mounting it against an
    in-memory store would accept a watch target and silently lose it, which is worse for a user
    than the route being absent. Building the persistent store is real work outside this spec's
    scope, so it is named as deferred rather than faked.

    This test fails the moment someone mounts the router, which is the point: mounting it must
    come with a store.
    """

    main = (ROOT / "apps/api/src/nodetrust_api/main.py").read_text(encoding="utf-8")
    assert "create_watch_target_router" not in main, (
        "the router is now mounted; it needs a persistent WatchTargetStore before it can be"
    )
    store = (ROOT / "apps/api/src/nodetrust_api/routes/watch_targets.py").read_text(encoding="utf-8")
    assert "class WatchTargetStore" in store, "the store protocol still describes what is needed"


def test_profile_route_does_not_require_an_as_of() -> None:
    """Defect 5: `GET /profile/{id}` declared `as_of: datetime` with no default, so the
    client's no-`as_of` branch always produced a 422."""

    module = import_module("nodetrust_api.routes.profile")
    source = Path(cast(str, module.__file__)).read_text(encoding="utf-8")
    assert "as_of: datetime | None = None" in source or "as_of: datetime = " in source, (
        "the profile route still requires an as_of the client does not always send"
    )


def test_the_client_does_not_hand_model_a_shape_the_contract_generates() -> None:
    """The defect class behind all five repairs above, closed rather than re-fixed.

    Every one of those bugs was a hand-written interface that drifted from the shape the API
    actually serves, with nothing to detect it. `PathHop` declared `citation_chain` as a list
    of identifiers when it is an object, and `AskAssertion` declared `fact_id`/
    `citation_chain_id` when ASK serves `fact_ids`/`citations`. Both rendered nonsense against
    the real API and typechecked perfectly.

    So: if the generated bindings define a shape, the client aliases it. It does not restate it.
    """

    import re

    client = (WEB / "api/client.ts").read_text(encoding="utf-8")
    generated = (
        ROOT / "packages/contracts-codegen/generated/typescript/index.ts"
    ).read_text(encoding="utf-8")
    generated_names = set(re.findall(r"^export interface (\w+)", generated, re.M))

    declared = set(re.findall(r"^export interface (\w+)", client, re.M))
    # A client name maps to a generated one by the `Query*` prefix the generator applies.
    collisions = {
        name
        for name in declared
        if name in generated_names
        or any(candidate.endswith(name) for candidate in generated_names)
    }
    assert not collisions, (
        "these client interfaces restate a generated contract shape instead of aliasing it: "
        f"{sorted(collisions)}"
    )
