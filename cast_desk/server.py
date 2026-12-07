"""Loopback UI and optional, separately keyed MCP route."""
import argparse
import base64
import binascii
import fcntl
import hmac
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from .mic import transcribe
from .studio import Studio, Problem, cast_list, load_cast, MAX_WAV

HERE = Path(__file__).resolve().parent
WIDGET = "ui://widget/dex-vox-cast-v1.html"
BLOCK = 96 * 1024
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")


def tool(name, description, required, read=True):
    props = {key: ({"type": ["string", "null"]} if key == "expected" else {"type": "string"})
             for key in required}
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": props, "required": required, "additionalProperties": False},
            "annotations": {"readOnlyHint": read, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}}


TOOLS = [
    tool("dex_vox_cast", "List local casting options and whether they are stand-ins.", []),
    tool("dex_vox_scene_lines", "List only line IDs, speaker IDs and selected take IDs for an explicitly named scene. No script text or Talk history.", ["scene_id"]),
    tool("dex_vox_render_line", "Render one explicitly requested line using the local cast card. Pass exact spoken words, a unique stable render ID, and the currently selected take ID (null if none). On timeout check this ID; do not create a second job.", ["line_id", "text", "render_id", "expected"], False),
    tool("dex_vox_render_status", "Look up the existing render job by its exact ID, never resubmit it.", ["render_id"]),
    tool("dex_vox_cancel_render", "Cancel the exact pending render without deleting existing takes.", ["render_id"], False),
]

for d in TOOLS[2:4]:
    d["_meta"] = {"ui": {"resourceUri": WIDGET}, "openai/outputTemplate": WIDGET}
TOOLS.append({
    "name": "dex_vox_wav_chunk",
    "description": "App-only: read audio bytes for an exact completed rendering, not scene or conversation history.",
    "inputSchema": {"type": "object", "properties": {"render_id": {"type": "string"}, "index": {"type": "integer", "minimum": 0}},
                    "required": ["render_id", "index"], "additionalProperties": False},
    "annotations": {"readOnlyHint": True, "openWorldHint": False},
    "_meta": {"ui": {"visibility": ["app"]}, "openai/visibility": "private", "openai/widgetAccessible": True},
})
RESOURCE = {"uri": WIDGET, "name": "Dex Vox Take Player", "mimeType": "text/html;profile=mcp-app"}


class App:
    def __init__(self, studio, key="", model=None, whisper=None):
        self.studio, self.key, self.model, self.whisper = studio, key, model, whisper
        self.wake = threading.Event()
        self.stop = threading.Event()
        self.talking = threading.Lock()
        studio.recover()
        threading.Thread(target=self.worker, daemon=True).start()
        self.wake.set()

    def worker(self):
        while not self.stop.is_set():
            self.wake.wait(0.5)
            self.wake.clear()
            for job in self.studio.pending():
                if self.stop.is_set():
                    return
                try:
                    self.studio.run(job)
                except Problem as e:
                    with self.studio.connect() as c:
                        c.execute("UPDATE job SET status='failed',error=? WHERE id=? AND status='running'", (str(e), job))

    def start(self, line_id, text, render_id, expected):
        value = self.studio.start(line_id, text, render_id, expected)
        self.wake.set()
        return value

    def routes(self, path, a):
        s = self.studio
        if path == "/api/start":
            return self.start(a["line_id"], a["text"], a["render_id"], a.get("expected"))
        if path == "/api/cancel":
            return s.cancel(a["render_id"])
        if path == "/api/scene":
            return s.add_scene(a["title"])
        if path == "/api/line":
            return s.add_line(a["scene_id"], a["speaker"], a["text"], a["gap"])
        if path == "/api/select":
            s.select(a["line_id"], a["take_id"])
            return {"ok": True}
        if path == "/api/import":
            return {"take_id": s.import_take(a["line_id"], a["text"], base64.b64decode(a["wav"], validate=True))}
        if path == "/api/transcribe":
            return {"text": transcribe(base64.b64decode(a["audio"], validate=True), self.whisper)}
        if path == "/api/talk":
            if not self.talking.acquire(blocking=False):
                raise Problem("A Talk turn is still running.")
            try:
                reply, wav = s.turn(a["session"], a["speaker"], a["text"], self.model)
                return {"text": reply, "wav": base64.b64encode(wav).decode("ascii")}
            finally:
                self.talking.release()
        raise Problem("Unknown action.")

    def rpc(self, request):
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request."}}
        m, p = request.get("method"), request.get("params", {})
        if isinstance(m, str) and m.startswith("notifications/") and "id" not in request:
            return None
        envelope = {"jsonrpc": "2.0", "id": request.get("id")}
        try:
            if not isinstance(p, dict):
                raise Problem("Invalid parameters.")
            if m == "initialize":
                want = p.get("protocolVersion")
                value = {"protocolVersion": want if want in VERSIONS else VERSIONS[0],
                         "capabilities": {"tools": {}, "resources": {}}, "serverInfo": {"name": "dex-vox-cast", "version": "0.1.0"}}
            elif m == "ping":
                value = {}
            elif m == "tools/list":
                value = {"tools": TOOLS}
            elif m == "resources/list":
                value = {"resources": [RESOURCE]}
            elif m == "resources/read":
                if p.get("uri") != WIDGET:
                    raise Problem("Unknown resource.")
                value = {"contents": [{**RESOURCE, "text": (HERE / "widget.html").read_text(encoding="utf-8")}]}
            elif m == "tools/call":
                name, a = p.get("name"), p.get("arguments", {})
                d = next((d for d in TOOLS if d["name"] == name), None)
                if not d or not isinstance(a, dict) or set(a) != set(d["inputSchema"]["required"]):
                    raise Problem("Unknown tool or invalid arguments.")
                if any(not isinstance(v, str) and not (k == "expected" and v is None) and not (k == "index" and type(v) is int) for k, v in a.items()):
                    raise Problem("Invalid arguments.")
                try:
                    if name == "dex_vox_cast":
                        v = {"cast": cast_list()}
                    elif name == "dex_vox_scene_lines":
                        s = self.studio.scene(a["scene_id"])
                        v = {"scene_id": s["id"], "lines": [{"line_id": l["id"], "speaker": l["speaker"],
                                                               "selected": l["active"]} for l in s["lines"]]}
                    elif name == "dex_vox_render_line":
                        v = self.start(**a)
                    elif name == "dex_vox_render_status":
                        v = self.studio.status(a["render_id"])
                    elif name == "dex_vox_wav_chunk":
                        status = self.studio.status(a["render_id"])
                        if status["status"] != "complete":
                            raise Problem("Render not complete.")
                        raw = self.studio.wav(a["render_id"])
                        index = a["index"]
                        if type(index) is not int or not 0 <= index < (len(raw) + BLOCK - 1) // BLOCK:
                            raise Problem("Invalid audio chunk.")
                        begin = index * BLOCK
                        return {**envelope, "result": {"content": [{"type": "text", "text": "Audio segment."}],
                            "_meta": {"chunk": {"index": index, "bytes": len(raw),
                            "sha": status["take"]["sha"], "b64": base64.b64encode(raw[begin:begin+BLOCK]).decode("ascii")}}}}
                    else:
                        v = self.studio.cancel(a["render_id"])
                    value = {"content": [{"type": "text", "text": json.dumps(v)}], "structuredContent": v}
                except Problem as e:
                    value = {"isError": True, "content": [{"type": "text", "text": str(e)}]}
            else:
                return {**envelope, "error": {"code": -32601, "message": "Unknown method."}}
            return {**envelope, "result": value}
        except (Problem, TypeError):
            return {**envelope, "error": {"code": -32602, "message": "Invalid parameters."}}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def payload(self, code, body=b"", mime="application/json", headers=()):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; media-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        for h, v in headers:
            self.send_header(h, v)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def json(self, code, value):
        self.payload(code, json.dumps(value, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def allowed(self, mcp=False):
        host = "127.0.0.1:" + str(self.server.server_port)
        origin = self.headers.get("Origin")
        return self.headers.get("Host") == host and (origin is None if mcp else origin in (None, "http://" + host))

    def do_GET(self):
        if not self.allowed():
            return self.json(403, {"error": "Only the local app origin is allowed."})
        path = urlsplit(self.path).path
        app = self.server.app
        static = {"/": ("index.html", "text/html"), "/desk.js": ("desk.js", "text/javascript"), "/desk.css": ("desk.css", "text/css")}
        try:
            if path in static:
                f, mime = static[path]
                return self.payload(200, (HERE / f).read_bytes(), mime + "; charset=utf-8")
            if path == "/api/cast":
                return self.json(200, {"cast": cast_list(), "talk_enabled": bool(app.model), "mic_enabled": bool(app.whisper)})
            if path == "/api/scenes":
                return self.json(200, app.studio.scenes())
            if path.startswith("/api/scene/"):
                return self.json(200, app.studio.scene(path.split("/")[-1]))
            if path.startswith("/api/status/"):
                return self.json(200, app.studio.status(path.split("/")[-1]))
            if path.startswith("/audio/"):
                return self.payload(200, app.studio.wav(path.split("/")[-1]), "audio/wav")
            if path.startswith("/mix/"):
                return self.payload(200, app.studio.export(path.split("/")[-1]), "audio/wav")
            if path.startswith("/export/"):
                sid = path.split("/")[-1]
                return self.payload(200, app.studio.export(sid), "audio/wav",
                                    [("Content-Disposition", 'attachment; filename="dex-vox-scene.wav"')])
            return self.json(404, {"error": "Not found."})
        except Problem as e:
            return self.json(400, {"error": str(e)})

    def do_POST(self):
        path = urlsplit(self.path).path
        is_mcp = path == "/mcp"
        if not self.allowed(is_mcp):
            return self.json(403, {"error": "Local origin required."})
        a = self.server.app
        if is_mcp and (not a.key or not hmac.compare_digest(self.headers.get("Authorization", "").encode(),
                         ("Bearer " + a.key).encode())):
            return self.payload(401, headers=[("WWW-Authenticate", "Bearer")])
        if not is_mcp and (self.headers.get("X-Dex-Vox") != "desk" or not path.startswith("/api/")):
            return self.json(403, {"error": "Use the Recording Desk interface."})
        if self.headers.get_content_type() != "application/json":
            return self.json(415, {"error": "JSON required."})
        try:
            n = int(self.headers.get("Content-Length", "0"))
            limit = MAX_WAV * 4 // 3 + 2048 if path == "/api/import" else 2_668_000 if path == "/api/transcribe" else 16000
            if not 0 < n <= limit:
                return self.json(413, {"error": "Request too large or empty."})
            request = json.loads(self.rfile.read(n))
            if is_mcp:
                result = a.rpc(request)
                return self.payload(202) if result is None else self.json(200, result)
            if not isinstance(request, dict):
                raise Problem("JSON object required.")
            return self.json(200, a.routes(path, request))
        except (Problem, KeyError, TypeError, ValueError, binascii.Error) as e:
            return self.json(400, {"error": str(e) if isinstance(e, Problem) else "Invalid request."})


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--host-port", type=int, default=4298)
    p.add_argument("--data", type=Path, default=Path.home() / ".dex-vox-cast")
    p.add_argument("--ollama-model", default=None)
    p.add_argument("--cast-config", type=Path, default=None, help="Optional owner-written local character cards.")
    p.add_argument("--whisper-model-dir", type=Path, default=None, help="An existing local MLX Whisper model folder; never downloaded.")
    ns = p.parse_args()
    if ns.whisper_model_dir is not None:
        ns.whisper_model_dir = ns.whisper_model_dir.expanduser().resolve()
        if not (ns.whisper_model_dir / "config.json").is_file():
            p.error("--whisper-model-dir must point to an existing model directory with config.json.")
    if ns.cast_config:
        try: load_cast(ns.cast_config)
        except Problem as e: p.error(str(e))
    key = os.environ.get("DEX_VOX_MCP_KEY", "")
    if key and (len(key) < 32 or not key.isascii() or any(ch.isspace() for ch in key)):
        p.error("DEX_VOX_MCP_KEY needs at least 32 printable non-space ASCII characters.")
    ns.data.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(ns.data / "server.lock", os.O_CREAT | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            p.error("This data directory is already in use by another Desk.")
        with ThreadingHTTPServer(("127.0.0.1", ns.host_port), Handler) as server:
            server.app = App(Studio(ns.data), key, ns.ollama_model, ns.whisper_model_dir)
            print(f"Dex Vox Cast: http://127.0.0.1:{server.server_port}/", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                server.app.stop.set()


if __name__ == "__main__":
    main()
