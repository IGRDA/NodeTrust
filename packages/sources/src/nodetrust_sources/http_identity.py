"""Identify automated source requests without impersonating an interactive browser."""

from __future__ import annotations

import os
import re
from urllib.parse import urlsplit

from .port import SourceRefusal, SourceRefusalReason


def source_user_agent(url: str) -> str:
    agent = "NodeTrust/0.1.0"
    host = (urlsplit(url).hostname or "").lower()
    if host != "sec.gov" and not host.endswith(".sec.gov"):
        return agent
    contact = os.environ.get("NODETRUST_SEC_CONTACT_EMAIL", "").strip()
    if (
        len(contact) > 254
        or not contact.isascii()
        or re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", contact)
        is None
    ):
        raise SourceRefusal(
            SourceRefusalReason.SOURCE_INELIGIBLE,
            "SEC access needs a contact email. Set NODETRUST_SEC_CONTACT_EMAIL on the "
            "research worker to a project contact address; it is sent to SEC in request headers.",
        )
    return f"{agent} {contact}"
