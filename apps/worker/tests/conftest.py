from __future__ import annotations

from pathlib import Path

import pytest

_ED25519_PKCS8_PEM = b"""-----BEGIN PRIVATE KEY-----
MC4CAQAwBQYDK2VwBCIEIGtra2tra2tra2tra2tra2tra2tra2tra2tra2tra2tr
-----END PRIVATE KEY-----
"""


@pytest.fixture
def ed25519_signing_key(tmp_path: Path) -> Path:
    key_path = tmp_path / "claimset-signing.pem"
    key_path.write_bytes(_ED25519_PKCS8_PEM)
    return key_path
