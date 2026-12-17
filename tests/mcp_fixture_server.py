"""Real Desk App fixture for the official MCP SDK contract (tests/mcp.cjs).

Fixture voices with a deterministic tone renderer: the probe verifies the
connector transport, authorization boundary and checksum-verified audio
delivery — not a speech engine — so it needs no ffmpeg, flite, voice
service, model or approval workflow. Fresh temporary data per start.
"""
import os
import sys
import tempfile
from http.server import ThreadingHTTPServer

from cast_desk.server import App, Handler
from cast_desk.studio import Studio, canonical_wav


def tone(speaker, text):
    return canonical_wav(b"\x11\x01" * (1100 + len(text) * 8))


def main():
    key = os.environ.get("DEX_VOX_MCP_KEY", "")
    if len(key) < 32 or not key.isascii() or any(ch.isspace() for ch in key):
        raise SystemExit("DEX_VOX_MCP_KEY needs at least 32 printable non-space ASCII characters.")
    with tempfile.TemporaryDirectory() as home:
        studio = Studio(home, renderer=tone, test_voices=True)
        with ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler) as server:
            server.app = App(studio, key)
            print(f"MCP fixture ready: http://127.0.0.1:{server.server_port}/", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                server.app.close()


if __name__ == "__main__":
    main()
