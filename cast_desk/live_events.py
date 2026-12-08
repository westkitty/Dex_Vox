"""Versioned Live Talk frames and a metadata-only, fixture replay reducer."""
from dataclasses import dataclass, asdict
from typing import Literal

VERSION = 1
MAX_TRACE = 120
Kind = Literal["thinking", "transcribing", "empty", "audio", "drained", "transcript", "review", "error"]


@dataclass(frozen=True)
class Signal:
    pass


@dataclass(frozen=True)
class Audio:
    wav: str
    samples: int
    first_ms: int | None


@dataclass(frozen=True)
class Drained:
    samples: int


@dataclass(frozen=True)
class Transcript:
    input: str
    reply: str


@dataclass(frozen=True)
class Review:
    text: str


@dataclass(frozen=True)
class Fault:
    detail: str


PAYLOADS = {
    "thinking":Signal, "transcribing":Signal, "empty":Signal,
    "audio":Audio, "drained":Drained, "transcript":Transcript, "review":Review, "error":Fault,
}


@dataclass(frozen=True)
class VoiceEvent:
    session_id: str  # Correlation ID; never the session's authentication token.
    turn: int
    seq: int
    kind: Kind
    payload: Signal | Audio | Drained | Transcript | Review | Fault

    @classmethod
    def make(cls, session_id, turn, seq, kind, data):
        if kind not in PAYLOADS or type(turn) is not int or turn < 1 or type(seq) is not int or seq < 1:
            raise ValueError("Invalid live event envelope.")
        item = PAYLOADS[kind](**data)
        if isinstance(item, (Audio,Drained)) and (type(item.samples) is not int or item.samples <= 0):
            raise ValueError("Invalid live event sample count.")
        if isinstance(item,Audio) and (type(item.wav) is not str or not item.wav or
                (item.first_ms is not None and (type(item.first_ms) is not int or item.first_ms < 0))):
            raise ValueError("Invalid live audio payload.")
        if isinstance(item,Transcript) and (type(item.input) is not str or type(item.reply) is not str):
            raise ValueError("Invalid live transcript payload.")
        if isinstance(item,Review) and (type(item.text) is not str or not 1<=len(item.text)<=700):
            raise ValueError("Invalid speech review payload.")
        if isinstance(item,Fault) and type(item.detail) is not str:
            raise ValueError("Invalid live error payload.")
        return cls(session_id,turn,seq,kind,item)

    def wire(self):
        return {"event_version":VERSION,"session_id":self.session_id,"turn":self.turn,
                "seq":self.seq,"type":self.kind,**asdict(self.payload)}

    def redacted(self):
        return self.kind, self.turn, getattr(self.payload,"samples",0)


def replay(tape):
    """Replay one synthetic lifecycle, refusing unknown or truncated records."""
    if not isinstance(tape, (list,tuple)) or len(tape) > MAX_TRACE:
        raise ValueError("Invalid redacted tape.")
    turn=0
    pending=0
    heard=[]
    accepted=[]
    dropped=0
    closed=False
    for row in tape:
        if not isinstance(row,(list,tuple)) or len(row)!=3:
            raise ValueError("Invalid redacted event.")
        kind,generation,samples=row
        if not isinstance(kind,str) or kind not in {*PAYLOADS,"advance","ack","close"} or type(generation) is not int or generation<1:
            raise ValueError("Invalid redacted event identity.")
        if type(samples) is not int or samples<0 or (kind in {"audio","drained","ack"}) != (samples>0):
            raise ValueError("Invalid redacted event sample count.")
        if kind=="advance":
            if closed or generation != turn+1:
                raise ValueError("Incomplete generation sequence.")
            turn,pending=generation,0
        elif closed or generation!=turn:
            dropped+=1
        elif kind=="close":
            closed=True
            pending=0
        elif kind=="ack":
            if pending and samples==pending:
                heard.append(turn)
                pending=0
        else:
            accepted.append((kind,turn))
            if kind=="drained":
                pending=samples
    return {"turn":turn,"closed":closed,"pending":pending,"heard":heard,
            "events":accepted,"dropped":dropped}
