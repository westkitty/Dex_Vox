"""A deterministic installed-model broker for browser protocol fixtures."""
from datetime import UTC, datetime, timedelta

from cast_desk.live import LIVE_CONTEXT_TOKENS


def single_model_broker(name, digest):
    identity = {"name": name, "model": name, "digest": digest}
    resident = None

    def ollama(path, data=None, timeout=4):
        nonlocal resident
        if path == "/api/tags":
            assert data is None
            return {"models": [identity.copy()]}
        if path == "/api/show":
            assert data == {"model": name}
            return {"capabilities": ["completion"]}
        if path == "/api/generate":
            assert data == {
                "model": name,
                "keep_alive": "90s",
                "stream": False,
                "options": {"num_ctx": LIVE_CONTEXT_TOKENS},
            }, "a model preload must not generate a reply or receive user text"
            resident = {
                **identity,
                "context_length": LIVE_CONTEXT_TOKENS,
                "expires_at": (datetime.now(UTC) + timedelta(seconds=90)).isoformat(),
            }
            return {"done": True}
        if path == "/api/ps":
            assert data is None
            if resident and datetime.fromisoformat(resident["expires_at"]) > datetime.now(UTC):
                return {"models": [resident.copy()]}
            return {"models": []}
        raise AssertionError("Unexpected fixture model operation: " + path)

    return ollama
