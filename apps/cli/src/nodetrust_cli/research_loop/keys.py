"""The development signing key.

`experiments/configs/m1-synthetic.json` already pins a `claimset_key_manifest` whose only entry
is the **RFC 8032 test-vector public key**. That key is published in the RFC; it is not a secret
and must never sign anything that matters. It is exactly right for a local loop, because it lets
the signer and verifier agree with no operator-supplied credential (FR-209) while being
self-evidently unusable in production to anyone who looks it up.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Final

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

DEV_KEY_ID: Final = "producer-signing-key-rfc8032-1"

# RFC 8032 §7.1 Test 1 secret key. Public, by design.
_RFC_8032_TEST_SEED: Final = bytes.fromhex(
    "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60"
)
_BANNER: Final = (
    b"# NodeTrust development signing key.\n"
    b"# This is the RFC 8032 test-vector key. It is PUBLIC and provides NO security.\n"
    b"# It exists so the local research loop can sign and verify with no credential.\n"
)


def ensure_dev_signing_key(path: Path) -> Path:
    """Write the development private key if absent and return its path."""

    if path.is_file() and path.stat().st_size > 0:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    key = Ed25519PrivateKey.from_private_bytes(_RFC_8032_TEST_SEED)
    pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(descriptor, _BANNER + pem)
    finally:
        os.close(descriptor)
    return path


__all__ = ["DEV_KEY_ID", "ensure_dev_signing_key"]
