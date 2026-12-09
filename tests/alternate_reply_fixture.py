"""Real local Dex Vox text state machine with a deterministic, text-only model."""
from collections import Counter
from http.server import ThreadingHTTPServer
import sys
import tempfile
import time

from cast_desk.server import App, Handler
from cast_desk.studio import Studio
from dexgpt_path_fixture import TextFixture


class AlternateFixture(TextFixture):
    def __init__(self, studio):
        super().__init__(studio, "test:latest", "/fixture")
        self.requests = Counter()

    def generate(self, messages, stop, **kwargs):
        assert len(messages) == 2, "No-history turn carried an earlier branch to the model"
        assert [m["role"] for m in messages] == ["system", "user"]
        user = messages[-1]["content"]
        self.requests[user] += 1
        time.sleep(.40)
        if not stop.is_set():
            if user == "Fresh standalone request.":
                yield "Fresh turn received no previous branch."
            else:
                label = "Original" if self.requests[user] == 1 else "Alternative"
                yield f"{label} answer to {user}"

    def hear(self, *args, **kwargs):
        raise AssertionError("Alternate text test must never open speech recognition")

    def say(self, *args, **kwargs):
        raise AssertionError("Alternate text test must never synthesize audio")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as home:
        studio = Studio(home)
        with ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler) as server:
            server.app = App(studio, model="test:latest", whisper="/fixture")
            server.app.live.backend = AlternateFixture(studio)
            server.serve_forever()
