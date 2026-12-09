"""Local HTTP fixture with actual sessions and a silent model that checks branch inputs."""
from collections import Counter
from http.server import ThreadingHTTPServer
import sys
import tempfile
import time

from cast_desk.server import App, Handler
from cast_desk.studio import Studio
from dexgpt_path_fixture import TextFixture


class BranchFixture(TextFixture):
    def __init__(self, studio):
        super().__init__(studio, "test:latest", "/fixture")
        self.requests=Counter()
        self.original={}

    def generate(self, messages, stop, **kwargs):
        user=messages[-1]["content"]
        lane,action=user.split(": ",1)
        self.requests[user]+=1
        time.sleep(.42)
        if stop.is_set():
            return
        if action=="First.":
            assert len(messages)==2
            yield "First reply."
        elif action=="Branch.":
            assert messages[1:-1]==[{"role":"user","content":lane+": First."},
                                     {"role":"assistant","content":"First reply."}]
            if self.requests[user]==1:
                self.original[lane]=messages
                yield "Original branch reply."
            else:
                assert messages==self.original[lane]
                yield "Alternative branch reply."
        elif action=="Next.":
            assert messages[1:-1]==[
                {"role":"user","content":lane+": First."},{"role":"assistant","content":"First reply."},
                {"role":"user","content":lane+": Branch."},
                {"role":"assistant","content":"Alternative branch reply." if lane=="Keep" else "Original branch reply."},
            ]
            yield "Only the selected reply was carried forward."

    def hear(self,*_):
        raise AssertionError("History branch used microphone ASR.")

    def say(self,*_):
        raise AssertionError("History branch used synthesis.")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as home, ThreadingHTTPServer(("127.0.0.1",int(sys.argv[1])),Handler) as server:
        studio=Studio(home)
        server.app=App(studio,model="test:latest",whisper="/fixture")
        server.app.live.backend=BranchFixture(studio)
        try:
            server.serve_forever()
        finally:
            server.app.close()
