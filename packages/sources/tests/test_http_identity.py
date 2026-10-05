from typing import Any

import pytest
from nodetrust_sources.http_identity import source_user_agent
from nodetrust_sources.port import SourceRefusal
from nodetrust_sources.web import public_get


def test_sec_contact_is_sent_only_to_sec(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NODETRUST_SEC_CONTACT_EMAIL", "research@example.org")
    for host in ("sec.gov", "www.sec.gov", "data.sec.gov"):
        assert source_user_agent(f"https://{host}/") == "NodeTrust/0.1.0 research@example.org"
    for host in ("example.org", "sec.gov.example.org", "notsec.gov"):
        assert source_user_agent(f"https://{host}/") == "NodeTrust/0.1.0"


@pytest.mark.parametrize(
    "contact",
    ["", "missing-at.example.org", "a@example.org\r\nInjected: true", "a@example.org extra"],
)
def test_missing_or_unsafe_contact_refuses_before_network(
    monkeypatch: pytest.MonkeyPatch,
    contact: str,
) -> None:
    monkeypatch.setenv("NODETRUST_SEC_CONTACT_EMAIL", contact)

    def network(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("No network request should occur")

    monkeypatch.setattr("nodetrust_sources.web.validate_public_url", network)
    with pytest.raises(SourceRefusal, match="NODETRUST_SEC_CONTACT_EMAIL"):
        public_get("https://www.sec.gov/Archives/test.htm")


def test_public_transport_uses_the_declared_identity(monkeypatch: pytest.MonkeyPatch) -> None:
    requests: list[dict[str, str]] = []
    monkeypatch.setenv("NODETRUST_SEC_CONTACT_EMAIL", "research@example.org")
    monkeypatch.setattr(
        "nodetrust_sources.web.validate_public_url", lambda url: ("www.sec.gov", "1.1.1.1", 80)
    )

    class Response:
        status = 200

        def read(self, count: int) -> bytes:
            return b"filing"

        def getheader(self, name: str, default: str = "") -> str:
            return "text/plain"

    class Connection:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def connect(self) -> None:
            pass

        def request(self, method: str, path: str, *, headers: dict[str, str]) -> None:
            requests.append(headers)

        def getresponse(self) -> Response:
            return Response()

        def close(self) -> None:
            pass

    monkeypatch.setattr("nodetrust_sources.web.http.client.HTTPConnection", Connection)
    assert public_get("http://www.sec.gov/Archives/test.htm")[0] == b"filing"
    assert requests[0]["User-Agent"] == "NodeTrust/0.1.0 research@example.org"
