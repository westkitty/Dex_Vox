"""Passive proof that an explicitly selected local model needs no second preload.

Ollama's running-model response documents name, digest, context_length and
expires_at (https://docs.ollama.com/api/ps). Old or incomplete brokers do not
qualify for reuse. This module does not cache, refresh or unload a model.
"""
from datetime import UTC, datetime
from math import floor

from .local_model import local_catalog
from .studio import Problem

# The existing UI marks an explicit preparation ready for 80 seconds. Leave
# five seconds for the remaining local pin recheck and handoff, without
# extending a confirmed resident runner's existing expiry.
MIN_REMAINING_SECONDS = 85
PASSIVE_TIMEOUT = .4


def resident_seconds(reply, selected, digest, *, context, now=None):
    try:
        catalog = local_catalog(reply)
    except Problem:
        return None
    if catalog.get(selected) != digest or selected not in catalog:
        return None
    row = next(item for item in reply["models"] if isinstance(item, dict) and item.get("name") == selected)
    if row.get("model", selected) != selected or type(row.get("context_length")) is not int or row["context_length"] != context:
        return None
    remaining = reported_lease_seconds(row, now=now)
    return remaining if remaining is not None and remaining >= MIN_REMAINING_SECONDS else None


def reported_lease_seconds(row, *, now=None):
    """Return seconds for an explicit timezone-aware broker lease, if valid."""
    raw = row.get("expires_at")
    if not isinstance(raw, str) or not 1 <= len(raw) <= 64:
        return None
    try:
        expiration = datetime.fromisoformat(raw)
    except ValueError:
        return None
    if expiration.tzinfo is None or expiration.utcoffset() is None:
        return None
    remaining = floor((expiration - (now if now is not None else datetime.now(UTC))).total_seconds())
    return remaining
