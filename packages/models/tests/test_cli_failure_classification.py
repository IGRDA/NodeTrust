"""How a subscription CLI's failure output becomes a typed, secret-free model failure."""

import pytest
from hypothesis import given
from hypothesis import strategies as st
from nodetrust_models.cli_transport import (
    _AUTH_MARKERS,
    _QUOTA_MARKERS,
    _classified_process_failure,
)

# Verbatim shape of Codex CLI 0.155 output with a rejected ChatGPT login (key prefix elided).
CODEX_REJECTED_LOGIN = (
    "ERROR: Reconnecting... 5/5\n"
    "ERROR: unexpected status 401 Unauthorized: Incorrect API key provided: sk-svcac***fvMA. "
    "You can find your API key at https://platform.openai.com/account/api-keys., "
    "url: https://chatgpt.com/backend-api/codex/responses"
)


@pytest.mark.parametrize(
    ("stderr", "kind"),
    [
        # Regression (2026-09-26): this was reported as a generic provider error and retried.
        (CODEX_REJECTED_LOGIN, "unauthenticated"),
        ("Invalid API key · Please run /login", "unauthenticated"),
        ("Error: 401 invalid x-api-key", "unauthenticated"),
        ("unexpected status 429 Too Many Requests", "quota"),
        ("You've hit your usage limit. Upgrade or try again later.", "quota"),
        # Regression: Claude CLI's real session-limit wording was classified as provider_error.
        ("You've hit your session limit · resets 2:30am (Europe/Madrid)", "quota"),
        ("stream disconnected before completion", "provider_error"),
        ("", "provider_error"),
    ],
)
def test_known_cli_failures_are_classified(stderr: str, kind: str) -> None:
    assert _classified_process_failure(stderr).kind == kind


NOISE = st.text(alphabet=st.characters(blacklist_categories=["Cs"]), max_size=80)


@given(before=NOISE, marker=st.sampled_from(_AUTH_MARKERS), after=NOISE, upper=st.booleans())
def test_any_login_rejection_is_unauthenticated(before: str, marker: str, after: str, upper: bool) -> None:
    text = before + (marker.upper() if upper else marker) + after
    assert _classified_process_failure(text).kind == "unauthenticated"


@given(before=NOISE, marker=st.sampled_from(_QUOTA_MARKERS), after=NOISE)
def test_a_usage_limit_is_quota_unless_the_login_was_rejected(before: str, marker: str, after: str) -> None:
    text = before + marker + after
    expected = (
        "unauthenticated"
        if any(auth in text.casefold() for auth in _AUTH_MARKERS)
        else "quota"
    )
    assert _classified_process_failure(text).kind == expected


@given(secret=st.from_regex(r"sk-[A-Za-z0-9]{8,40}", fullmatch=True), noise=NOISE)
def test_the_failure_never_carries_cli_output(secret: str, noise: str) -> None:
    failure = _classified_process_failure(f"{noise} Incorrect API key provided: {secret} {noise}")
    # A fixed message: nothing the CLI printed, such as a key prefix, reaches logs or the UI.
    assert str(failure) == "subscription CLI authentication is unavailable"
