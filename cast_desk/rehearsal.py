"""Bounded dry runs of Live Talk using fixtures, never the production engines."""
import re
import time

from .live import LiveSession
from .studio import Problem, canonical_wav, dialogue

RATE = 24_000
FIXTURE_MIC = b"\x20\x02" * 16_000
FIXTURE_VOICE = canonical_wav(b"\x00\x01" * (RATE // 10))
REPLY = "A synthetic rehearsal reply."
OPS = {
    "text": {"op", "value"}, "review": {"op", "value"}, "confirm": {"op", "value"},
    "await": {"op", "event"}, "expect_model_input": {"op", "value"},
    "expect_calls": {"op", "value"}, "expect_history": {"op", "value"},
    **{name: {"op"} for name in ("hold", "resume", "discard", "ack")},
}


class FixtureBackend:
    def __init__(self):
        self.recognition = ""
        self.inputs = []

    def hear(self, _, stop):
        return "" if stop.is_set() else self.recognition

    def generate(self, messages, stop):
        if not stop.is_set():
            self.inputs.append(messages[-1]["content"])
            yield REPLY

    def say(self, _, __, stop):
        return b"" if stop.is_set() else FIXTURE_VOICE


def validate(suite):
    if not isinstance(suite,dict) or set(suite)!={"version","cases"} or type(suite["version"]) is not int or suite["version"]!=1:
        raise Problem("Expected a version 1 rehearsal suite.")
    cases=suite["cases"]
    if not isinstance(cases,list) or not 1<=len(cases)<=12:
        raise Problem("Use between 1 and 12 rehearsal cases.")
    used=set()
    for case in cases:
        if not isinstance(case,dict) or set(case)!={"id","mode","no_history","steps"}:
            raise Problem("Invalid rehearsal case.")
        key=case["id"]
        if not isinstance(key,str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,49}",key) or key in used:
            raise Problem("Give each rehearsal case a unique short identifier.")
        used.add(key)
        if case["mode"] not in ("voice","text") or type(case["no_history"]) is not bool:
            raise Problem("Specify voice or text mode and a boolean no_history value.")
        if not isinstance(case["steps"],list) or not 1<=len(case["steps"])<=18:
            raise Problem("Use between 1 and 18 steps per case.")
        for step in case["steps"]:
            op=step.get("op") if isinstance(step,dict) else None
            if not isinstance(op,str) or op not in OPS or set(step)!=OPS[op]:
                raise Problem("Unknown or incomplete rehearsal step.")
            if op in ("text","review","confirm","expect_model_input"):
                if not isinstance(step["value"],str) or dialogue(step["value"])!=step["value"]:
                    raise Problem("Use a nonempty, trimmed fixture message.")
            if op in ("expect_calls","expect_history") and (type(step["value"]) is not int or not 0<=step["value"]<=18):
                raise Problem("Expected counts must be integers between 0 and 18.")
            if op=="await" and step["event"] not in ("review","drained","transcript"):
                raise Problem("Wait for review, drained, or transcript.")
    return cases


def run_suite(suite):
    cases=validate(suite)
    return {"version":1,"evidence":"synthetic-only","cases":[run_case(case) for case in cases]}


def run_case(case):
    backend=FixtureBackend()
    session=LiveSession("dexgpt",backend,settings={"prompt":"Synthetic rehearsal character."},
                        text_only=case["mode"]=="text",no_history=case["no_history"],synthetic=True)
    generation=cursor=0
    review=drained=None
    try:
        for index,step in enumerate(case["steps"],1):
            op=step["op"]
            value=step.get("value")
            if op in ("text","review","confirm"):
                # Observe the same public session methods as a real client.
                if op in ("text","review") and session.last_turn_mono is not None:
                    time.sleep(max(0,.35-(time.monotonic()-session.last_turn_mono)))
                if op=="text":
                    generation=session.submit_text(value)["turn"]
                elif op=="review":
                    backend.recognition=value
                    generation=session.submit(FIXTURE_MIC,review=True)["turn"]
                else:
                    if review is None:raise Problem("Wait for a speech draft before confirming it.")
                    generation=session.confirm_review(review,value)["turn"]
                review=drained=None
            elif op in ("hold","resume","discard"):
                action={"hold":session.hold,"resume":session.resume,"discard":session.interrupt}[op]
                generation=action()["turn"]
                review=drained=None
            elif op=="await":
                deadline=time.monotonic()+1.8
                matched=None
                while time.monotonic()<deadline and matched is None:
                    payload=session.poll(cursor,.08)
                    cursor=payload["cursor"]
                    for event in payload["events"]:
                        if event["turn"]!=generation:continue
                        if event["type"]=="error":raise Problem("Fixture pipeline failed.")
                        if event["type"]==step["event"]:matched=event
                if matched is None:raise Problem("Expected fixture event was missing.")
                if matched["type"]=="review":review=matched["turn"]
                if matched["type"]=="drained":drained=matched["samples"]
            elif op=="ack":
                if drained is None or not session.ack(generation,drained)["heard"]:
                    raise Problem("Wait for the current reply before acknowledging it.")
                drained=None
            elif op=="expect_calls" and len(backend.inputs)!=value:
                raise Problem("Unexpected number of model calls.")
            elif op=="expect_model_input" and (not backend.inputs or backend.inputs[-1]!=value):
                raise Problem("Unexpected model input.")
            elif op=="expect_history" and len(session.heard)!=value:
                raise Problem("Unexpected acknowledged history count.")
        return {"id":case["id"],"status":"pass","steps":len(case["steps"])}
    except Problem as error:
        return {"id":case["id"],"status":"fail","step":index,"operation":op,"reason":str(error)}
    finally:
        session.close()
