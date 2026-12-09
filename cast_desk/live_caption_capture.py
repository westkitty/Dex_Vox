"""Ephemeral preview transport state for one authorized, opt-in voice session.

The LiveSession condition protects capture ownership and sequencing. Only the
injected worker runs outside it. The owner sends committed prefixes: trailing
silence that may still be removed by the browser VAD must stay local. The
ordinary full turn must start with those same bytes but may contain more. Only
that fresh whole-turn ASR can become the ordinary editable speech review.
"""

from hashlib import sha256
from uuid import uuid4

from .incremental_asr import FRAME_BYTES, MAX_TURN_FRAMES, PREFIX_FRAMES, PrefixASR
from .live_captions import CaptionReducer
from .studio import Problem


MAX_BATCH_FRAMES = 15


class LiveCaptionCapture:
    def __init__(self, event_session, actor):
        self._event_session = event_session
        self._actor = actor
        self._recognition = PrefixASR()
        self._captions = CaptionReducer()
        self._ticket = None
        self._capture = None
        self._turn = None
        self._offset = 0
        self._hash = None
        self.revision = 0

    def begin(self, turn):
        if self._capture:
            raise Problem("Finish or cancel this speech capture first.")
        ticket = self._captions.begin(self._event_session, self._actor, turn+1)
        self._recognition.begin(ticket)
        self._ticket = ticket
        self._capture = uuid4().hex
        self._turn = turn
        self._offset = 0
        self._hash = sha256()
        return {"turn": turn, "capture": self._capture, "offset": 0, "frame_bytes": FRAME_BYTES,
                "max_batch_frames": MAX_BATCH_FRAMES, "max_prefix_frames": PREFIX_FRAMES[-1]}

    def require(self, turn, capture):
        if (type(turn) is not int or type(capture) is not str or not self._ticket
                or turn != self._turn or capture != self._capture):
            raise Problem("This speech capture is no longer current. Start a new capture.")

    def append(self, turn, capture, offset, pcm):
        self.require(turn, capture)
        if type(offset) is not int or offset != self._offset:
            raise Problem("Send caption frames in order, once.")
        frames, remainder = divmod(len(pcm), FRAME_BYTES)
        if remainder or not 1 <= frames <= MAX_BATCH_FRAMES or offset + frames > PREFIX_FRAMES[-1]:
            raise Problem("Send 1–15 whole frames within the committed preview prefix.")
        for index in range(0, len(pcm), FRAME_BYTES):
            if not self._recognition.append(self._ticket, pcm[index:index+FRAME_BYTES]):
                raise Problem("This speech capture is no longer accepting audio.")
        self._hash.update(pcm)
        self._offset += frames
        schedule = any(offset < threshold <= self._offset for threshold in PREFIX_FRAMES)
        if schedule:
            self.revision += 1
        return {"turn": turn, "capture": capture, "offset": self._offset}, schedule

    def read(self, turn, capture):
        self.require(turn, capture)
        snapshot = self._recognition.read(self._ticket)
        draft = snapshot.draft if snapshot else None
        if draft and draft.stage == "partial":
            self._captions.update(draft.ticket, draft.sequence, draft.stage, draft.text)
        return {"turn": turn, "capture": capture, "phase": "collecting", "caption": self._captions.preview(self._ticket)}

    def validate_final(self, turn, capture, pcm):
        self.require(turn, capture)
        committed = self._offset * FRAME_BYTES
        if (len(pcm) % FRAME_BYTES or not committed <= len(pcm) <= MAX_TURN_FRAMES * FRAME_BYTES
                or sha256(pcm[:committed]).digest() != self._hash.digest()):
            raise Problem("The final audio does not match the committed speech prefix. Cancel and start a new capture.")

    def reset(self):
        if self._ticket:
            self._recognition.cancel(self._ticket)
            self._captions.interrupt(self._ticket)
        self._ticket = self._capture = self._turn = self._hash = None
        self._offset = 0
        self.revision += 1

    def run_next(self, recognize):
        return self._recognition.run_next(recognize)
