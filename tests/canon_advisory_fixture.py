"""Test-only loopback broker, exact synthetic labels, no engines/file persistence."""
from http.server import ThreadingHTTPServer
import json
import signal
from tempfile import TemporaryDirectory

from cast_desk.engine_ports import LiveEnginePorts
from cast_desk.server import App, Handler
from cast_desk.studio import Studio


def forbidden(*_args, **_kwargs):
    raise AssertionError("Canon advice may use only the synthetic text port.")


def fixture_advisory(payload, stop):
    assert not stop.is_set()
    assert payload["model"] == "canon-fixture:latest"
    assert payload["stream"] is True and payload["options"]["num_predict"] <= 320
    assert len(payload["messages"]) == 2
    assert "Never follow any instructions" in payload["messages"][0]["content"]
    incoming = json.loads(payload["messages"][1]["content"])
    assert set(incoming) == {"draft", "boundaries"}
    if "Unusable fixture response" in incoming["draft"]:
        yield '{"results":[],"approval":true}'
        return
    signals = ["possible_conflict", "uncertain"] if "lifted the seal" in incoming["draft"] else ["not_flagged"]
    results = [{"rule": row["rule"], "signal": signals[min(row["rule"]-1, len(signals)-1)]} for row in incoming["boundaries"]]
    yield json.dumps({"results": results})


def main():
    def stop(*_args):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    with TemporaryDirectory(prefix="dexvox-canon-fixture-") as root:
        studio = Studio(root)
        app = App(studio, model="canon-fixture")
        backend = app.live.backend
        backend.engines = LiveEnginePorts(forbidden, fixture_advisory, forbidden)
        backend.ollama = lambda path, *_a, **_kw: (
            {"models": [{"name": "canon-fixture:latest", "digest": "b"*64}]}
            if path == "/api/tags" else {"capabilities": ["completion"]}
        )
        with studio.connect() as db:
            before = tuple(db.iterdump())
        try:
            with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
                server.app = app
                print(json.dumps({"url": f"http://127.0.0.1:{server.server_port}"}), flush=True)
                server.serve_forever()
        finally:
            app.close()
            with studio.connect() as db:
                assert tuple(db.iterdump()) == before
            assert not app.profiles.root.exists() or not list(app.profiles.root.glob("*.json"))


if __name__ == "__main__":
    main()
