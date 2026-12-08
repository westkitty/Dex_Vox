"""Use a loopback fixture to exercise real socket deadlines and cancellation."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Event, Thread
import time
import unittest

from cast_desk.model_stream import stream_chat
from cast_desk.studio import Problem


def write(handler, text, done=False):
    data=json.dumps({"message":{"content":text},"done":done}).encode()+b"\n"
    handler.wfile.write(data)
    handler.wfile.flush()


@contextmanager
def fixture(respond):
    entered=Event()
    requests=[]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def do_POST(self):
            requests.append((self.path,json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            entered.set()
            try:
                respond(self)
            except (BrokenPipeError,ConnectionResetError):
                pass

    with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
        thread=Thread(target=lambda:server.serve_forever(poll_interval=.01),daemon=True)
        thread.start()
        try:
            yield lambda h,p,**kw:HTTPConnection(h,server.server_port,**kw),entered,requests
        finally:
            server.shutdown()
            thread.join(1)


class ModelStream(unittest.TestCase):
    def test_delayed_first_reply_then_normal_stream(self):
        def respond(h):
            time.sleep(.13)
            h.send_response(200);h.end_headers()
            write(h,"Ready. ",False);write(h,"Still here.",True)
        with fixture(respond) as (connect,_,requests):
            result=list(stream_chat({"model":"kept-exact"},Event(),connect=connect,cold=1,idle=.07))
            self.assertEqual(result,["Ready. ","Still here."])
            self.assertEqual(requests,[("/api/chat",{"model":"kept-exact"})])

    def test_warm_idle_budget_not_extended(self):
        def respond(h):
            h.send_response(200);h.end_headers()
            write(h,"First.")
            time.sleep(.3)
        with fixture(respond) as (connect,_,_):
            reply=stream_chat({},Event(),connect=connect,cold=1,idle=.07)
            self.assertEqual(next(reply),"First.")
            with self.assertRaisesRegex(Problem,"mid-turn"):
                next(reply)

    def test_cancel_wakes_blocking_cold_socket(self):
        def respond(h):
            time.sleep(1)
        with fixture(respond) as (connect,entered,_), ThreadPoolExecutor() as pool:
            stop=Event()
            future=pool.submit(lambda:list(stream_chat({},stop,connect=connect,cold=5)))
            self.assertTrue(entered.wait(1))
            stop.set()
            self.assertEqual(future.result(.6),[])

    def test_cold_deadline_has_specific_recovery(self):
        with fixture(lambda h:time.sleep(.3)) as (connect,_,_):
            with self.assertRaisesRegex(Problem,"too long to start"):
                list(stream_chat({},Event(),connect=connect,cold=.07))
