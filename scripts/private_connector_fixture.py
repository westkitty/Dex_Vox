"""Read-only transport fixture. Never imports or configures a production store."""
import argparse
import base64
import hashlib
from http.server import ThreadingHTTPServer
import io
import math
import os
import secrets
import struct
from threading import Event, Timer
import wave

from cast_desk.server import Handler, VERSIONS


NAME = "Calibration Lantern 731"
TOOL_NAME = "dex_vox_fixture_status"
URI = "dex-vox-fixture://calibration/lantern-731.wav"
RESOURCE = {"uri": URI, "name": NAME, "mimeType": "audio/wav",
            "description": "A synthetic calibration tone, not a person's recording."}



STATUS_FIELDS = {
    "label": {"type": "string", "const": NAME},
    "status": {"type": "string", "const": "ready"},
    "synthetic": {"type": "boolean", "const": True},
    "uri": {"type": "string", "const": URI},
    "sha256": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
    "rehearsal_id": {"type": "string", "pattern": "^[a-f0-9]{12}$"},
}
STATUS_SCHEMA = {"type": "object", "properties": STATUS_FIELDS,
                 "required": list(STATUS_FIELDS), "additionalProperties": False}


def synthetic_wav():
    output = io.BytesIO()
    frames = (struct.pack("<h", round(3500 * min(1, i / 400, (6399 - i) / 400)
                                        * math.sin(2 * math.pi * 440 * i / 16000))) for i in range(6400))
    with wave.open(output, "wb") as clip:
        clip.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        clip.writeframes(b"".join(frames))
    return output.getvalue()


class Fixture:
    def __init__(self, key):
        self.key = key
        self.rehearsal_id = secrets.token_hex(6)
        data = synthetic_wav()
        self.checksum = hashlib.sha256(data).hexdigest()
        self.audio = base64.b64encode(data).decode("ascii")

    def rpc(self, message):
        envelope = {"jsonrpc": "2.0", "id": None}
        if type(message) is not dict or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
            return {**envelope, "error": {"code": -32600, "message": "Invalid request."}}
        method, params = message["method"], message.get("params", {})
        envelope["id"] = message.get("id")
        if method == "notifications/initialized" and "id" not in message and type(params) is dict:
            return None
        if type(params) is not dict or "id" not in message:
            return {**envelope, "error": {"code": -32602, "message": "Invalid parameters."}}
        if method == "initialize":
            wanted = params.get("protocolVersion")
            result = {"protocolVersion": wanted if wanted in VERSIONS else VERSIONS[0],
                      "capabilities": {"tools": {}, "resources": {}},
                      "serverInfo": {"name": "dex-vox-connector-fixture", "version": "1.0.0"}}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": [{"name": TOOL_NAME,
                                 "description": "Check the one seeded synthetic audition marker. Never reads real voices.",
                                 "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
                                 "outputSchema": STATUS_SCHEMA,
                                 "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}}]}
        elif method == "tools/call" and params.get("name") == TOOL_NAME and params.get("arguments", {}) == {}:
            result = {"content": [{"type": "text", "text": f"{NAME}: synthetic fixture ready. Rehearsal {self.rehearsal_id}."}],
                      "structuredContent": {"label": NAME, "status": "ready", "synthetic": True, "uri": URI,
                                            "sha256": self.checksum, "rehearsal_id": self.rehearsal_id}}
        elif method == "resources/list":
            result = {"resources": [RESOURCE]}
        elif method == "resources/read" and params.get("uri") == URI:
            result = {"contents": [{**RESOURCE, "blob": self.audio}]}
        elif method == "prompts/list":
            result = {"prompts": []}
        else:
            return {**envelope, "error": {"code": -32601, "message": "Not available in the read-only fixture."}}
        return {**envelope, "result": result}


class FixtureHandler(Handler):
    def do_POST(self):
        if self.path != "/mcp":
            return self.json(404, {"error": "Only the fixture MCP endpoint is available."})
        return super().do_POST()

    def do_GET(self):
        if self.path != "/mcp":
            return self.json(404, {"error": "Only the fixture MCP endpoint is available."})
        self.payload(405, headers=[("Allow", "POST")])


def build_server(port, key):
    if not isinstance(key, str) or len(key) < 32 or not all(33 <= ord(c) <= 126 for c in key):
        raise ValueError("Supply a distinct fixture key of at least 32 printable non-space ASCII characters.")
    server = ThreadingHTTPServer(("127.0.0.1", port), FixtureHandler)
    server.app = Fixture(key)
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=0, help="Loopback port; default chooses an unused port.")
    parser.add_argument("--ttl", type=int, default=900,
                        help="Fixture listener lifetime in seconds (1 to 1800; default 900).")
    args = parser.parse_args()
    if not 1 <= args.ttl <= 1800:
        parser.error("--ttl must be between 1 and 1800 seconds.")
    try:
        server = build_server(args.port, os.environ.get("DEX_VOX_FIXTURE_KEY", ""))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    with server:
        print(f"Fixture only: http://127.0.0.1:{server.server_port}/mcp", flush=True)
        print(f"Rehearsal ID: {server.app.rehearsal_id}", flush=True)
        expired = Event()

        def expire():
            expired.set()
            server.shutdown()

        timer = Timer(args.ttl, expire)
        timer.daemon = True
        timer.start()
        try:
            server.serve_forever(poll_interval=0.1)
        except KeyboardInterrupt:
            pass
        finally:
            timer.cancel()
        if expired.is_set():
            print("Fixture lease expired.", flush=True)


if __name__ == "__main__":
    main()
