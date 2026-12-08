"""Bounded, cancelable streaming transport to the existing local Ollama model."""
from http.client import HTTPConnection, HTTPException
import json
import socket
from threading import Event, Thread
from time import monotonic

from .studio import Problem

CONNECT_SECONDS = 4
COLD_START_SECONDS = 110
STREAM_IDLE_SECONDS = 45


def stream_chat(payload, stop, *, connect=HTTPConnection, cold=COLD_START_SECONDS,
                idle=STREAM_IDLE_SECONDS):
    if stop.is_set():
        return
    conn=connect("127.0.0.1",11434,timeout=CONNECT_SECONDS)
    finished=Event()
    canceler=None
    started=False
    connected=False
    try:
        conn.connect()
        connected=True
        sock=conn.sock
        deadline=monotonic()+cold
        sock.settimeout(cold)

        def cancel_blocking_io():
            while not finished.wait(.05):
                if stop.is_set():
                    try:
                        sock.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    return

        canceler=Thread(target=cancel_blocking_io,daemon=True,name="vox-model-cancel")
        canceler.start()
        if stop.is_set():
            return
        conn.request("POST","/api/chat",body=json.dumps(payload).encode(),
                     headers={"Content-Type":"application/json"})
        with conn.getresponse() as reply:
            if reply.status != 200:
                raise Problem("The local model rejected the turn.")
            for _ in range(350):
                if stop.is_set():
                    return
                wait=idle if started else deadline-monotonic()
                if wait<=0:
                    raise Problem("The local model took too long to start. Try again after it loads.")
                sock.settimeout(wait)
                line=reply.readline(32001)
                if not line:
                    if stop.is_set():
                        return
                    raise Problem("The local model disconnected before finishing the reply.")
                if len(line)>32000:
                    raise Problem("The local model response exceeded the live limit.")
                data=json.loads(line)
                if data.get("error"):
                    raise Problem("The local model rejected the turn.")
                piece=data.get("message",{}).get("content","")
                if isinstance(piece,str) and piece:
                    started=started or bool(piece.strip())
                    if not stop.is_set():
                        yield piece
                if data.get("done") or stop.is_set():
                    return
            raise Problem("The local model response exceeded the live limit.")
    except Problem:
        if not stop.is_set():
            raise
    except TimeoutError as e:
        if not stop.is_set():
            if not connected:
                detail="Could not connect to Ollama on this computer."
            elif not started:
                detail="The local model took too long to start. Try again after it loads."
            else:
                detail="The local model stopped replying mid-turn. Try again."
            raise Problem(detail) from e
    except (OSError,HTTPException,ValueError,TypeError,AttributeError) as e:
        if not stop.is_set():
            raise Problem("Local Ollama did not complete this turn.") from e
    finally:
        finished.set()
        conn.close()
        if canceler:
            canceler.join(.2)
