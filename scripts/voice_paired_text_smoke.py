#!/usr/bin/env python3
"""Explicit text-only release check through the MacBook's existing Dex Vox tunnel."""
from argparse import ArgumentParser
import json
import re
import sys
import subprocess
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

_BASE = "http://127.0.0.1:4298/api/"
_LIMIT = 128 * 1024
_OCCUPANCY = {"open_sessions", "model_preparations", "pronunciation_rehearsals"}
_PROMPT = "Reply with the word ready only."


class SmokeError(Exception):
    """A sanitized diagnostic. Never include transport bodies or model output."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise SmokeError("App endpoint attempted a redirect.")


def listener_is_ssh():
    if sys.platform != "darwin":
        return False
    try:
        report = subprocess.run(
            ["/usr/sbin/lsof", "-nP", "-iTCP:4298", "-sTCP:LISTEN", "-Fcun"],
            capture_output=True, text=True, timeout=3, check=True,
        ).stdout.splitlines()
    except (OSError, subprocess.SubprocessError):
        return False
    return ([row for row in report if row.startswith("c")] == ["cssh"]
            and [row for row in report if row.startswith("n")] == ["n127.0.0.1:4298"])


def local_request(path, data=None, *, timeout=5):
    request = Request(
        _BASE + path, data=None if data is None else json.dumps(data).encode(),
        headers={"X-Dex-Vox": "desk", "Content-Type": "application/json"},
    )
    try:
        with build_opener(ProxyHandler({}), _NoRedirect()).open(request, timeout=timeout) as response:
            if response.geturl() != request.full_url:
                raise SmokeError("App endpoint changed direction.")
            payload = response.read(_LIMIT + 1)
        if len(payload) > _LIMIT:
            raise SmokeError("App response exceeded the check limit.")
        reply = json.loads(payload)
    except (OSError, URLError, ValueError) as e:
        raise SmokeError(f"App request failed at {path}.") from e
    if not isinstance(reply, dict):
        raise SmokeError(f"App returned an invalid response at {path}.")
    return reply


def run(build, call=local_request):
    if not isinstance(build, str) or not re.fullmatch("[0-9a-f]{40}", build):
        raise SmokeError("Expected an exact 40-character Git build.")
    if (identity := call("health")).get("build") != build or (
        identity.get("app") != "Dex Vox" or identity.get("synthetic") is not False
        or type(identity.get("protocol")) is not int or identity["protocol"] != 1
    ):
        raise SmokeError("The installed app did not confirm the expected release.")
    occupancy = call("release-occupancy", {})
    if set(occupancy) != _OCCUPANCY or any(type(n) is not int or n < 0 for n in occupancy.values()):
        raise SmokeError("Cannot verify that the app is idle.")
    if any(occupancy.values()):
        return {"status": "busy", "build": build, "submitted": False}
    models = call("live/models", {})
    model = models.get("default")
    if not isinstance(model, str) or not isinstance(models.get("installed"), list) or model not in models["installed"]:
        raise SmokeError("The app host has no confirmed installed default conversation model.")
    start = call("live/start", {"speaker": "dexgpt", "text_only": True, "no_history": True, "model": model}, timeout=12)
    token = start.get("session")
    if not isinstance(token, str) or not re.fullmatch("[0-9a-f]{32}", token):
        raise SmokeError("The host did not return a valid session.")
    try:
        if any(start.get(k) is not True for k in ("no_history", "text_only")) or start.get("model") != model:
            raise SmokeError("The host did not confirm private text-only mode and the exact model.")
        submitted = call("live/text", {"session": token, "text": _PROMPT})
        turn = submitted.get("turn")
        if type(turn) is not int or turn < 1:
            raise SmokeError("The host did not acknowledge the submitted turn.")
        cursor = 0
        for _ in range(4):
            response = call("live/poll", {"session": token, "cursor": cursor}, timeout=14)
            events, next_cursor = response.get("events"), response.get("cursor")
            if (response.get("closed") is not False or not isinstance(events, list)
                or len(events) > 8 or type(next_cursor) is not int or next_cursor < cursor):
                raise SmokeError("The host returned an invalid turn status.")
            reply_seen = False
            for event in events:
                if not isinstance(event, dict) or event.get("turn") != turn:
                    raise SmokeError("The app returned an unexpected turn.")
                kind = event.get("type")
                if kind in ("audio", "drained", "review", "transcribing"):
                    raise SmokeError("A text-only turn unexpectedly entered the audio path.")
                if kind == "error":
                    raise SmokeError("The app host did not complete inference.")
                if (kind == "transcript" and event.get("input") == _PROMPT
                    and isinstance(event.get("reply"), str) and event["reply"].strip()):
                    reply_seen = True
            if reply_seen:
                return {"status": "passed", "build": build, "submitted": True,
                        "text_reply": True, "no_history": True, "audio": False,
                        "mic_or_speaker_tested": False}
            cursor = next_cursor
        raise SmokeError("The host did not reply within the bounded check.")
    finally:
        if call("live/close", {"session": token}).get("closed") is not True:
            raise SmokeError("The check could not confirm closure of its own session.")


def main(argv=None):
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--build", required=True, help="Exact server and Dock release from Git.")
    args = parser.parse_args(argv)
    try:
        if not listener_is_ssh():
            raise SmokeError("Cannot verify the existing MacBook SSH forward. Open the Dex Vox Dock app first.")
        result = run(args.build)
    except SmokeError as e:
        print(str(e), file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "passed" else 3


if __name__ == "__main__":
    raise SystemExit(main())
