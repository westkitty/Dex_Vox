"""Fixture-only reference: tentative/final captions for the existing speech review.

A future ASR adapter can use a new capture epoch and the existing VoiceEvent
session/turn identifiers. This module is not an ASR provider, UI, feature
switch, persistence system, or authorization layer. Outputs remain ephemeral;
normal owner-authorized Live Talk must still validate review and playback.
"""

from dataclasses import dataclass
import re


MAX_CAPTION_CHARS = 700  # Same input ceiling as the existing editable review.
MAX_COUNTER = 2**31 - 1  # Safe to round-trip through JSON / JavaScript.
_SESSION = re.compile(r"[A-Za-z0-9_-]{1,80}\Z")
_ACTOR = re.compile(r"[a-z0-9-]{1,80}\Z")


@dataclass(frozen=True)
class CaptionTicket:
    event_session: str  # Existing opaque event ID, never an authentication token.
    actor: str          # Selected cast actor; the caption itself is owner speech.
    turn: int
    epoch: int          # Locally minted for one capture; prevents old scope revival.


def _counter(value):
    return type(value) is int and 1 <= value <= MAX_COUNTER


def _bounded_text(text):
    if (not isinstance(text, str) or not 1 <= len(text) <= MAX_CAPTION_CHARS
            or any((ord(ch) < 32 and ch not in "\n\t") or ord(ch) == 127 for ch in text)):
        raise ValueError("Invalid caption text.")
    try:
        text.encode("utf-8")
    except UnicodeError as exc:
        raise ValueError("Invalid caption text.") from exc
    result = text.strip()
    if not result:
        raise ValueError("Invalid caption text.")
    return result


class CaptionReducer:
    """One ephemeral caption slot; stale state cannot cross generation or actor."""

    def __init__(self):
        self._epoch = 0
        self._clear()

    def _clear(self):
        self._ticket = None
        self._private = True
        self._stage = None
        self._sequence = 0
        self._text = None
        self._confirmed = False

    def begin(self, event_session, actor, turn, *, no_history=True):
        """Begin an authorized capture; old tickets become ineligible immediately."""
        if (not isinstance(event_session, str) or not _SESSION.fullmatch(event_session)
                or not isinstance(actor, str) or not _ACTOR.fullmatch(actor)
                or not _counter(turn) or type(no_history) is not bool or self._epoch == MAX_COUNTER):
            raise ValueError("Invalid caption capture scope.")
        self._clear()
        self._epoch += 1
        self._ticket = CaptionTicket(event_session, actor, turn, self._epoch)
        self._private = no_history
        return self._ticket

    def _matches(self, ticket):
        return (self._ticket is not None and type(ticket) is CaptionTicket
                and _counter(ticket.turn) and _counter(ticket.epoch) and ticket == self._ticket)

    def update(self, ticket, sequence, stage, text):
        """Replace the tentative text or seal it with an explicit final."""
        if not self._matches(ticket):
            return False
        if stage not in ("partial", "final") or not _counter(sequence):
            raise ValueError("Invalid caption update.")
        if sequence <= self._sequence or self._stage == "final":
            return False
        self._text = _bounded_text(text)
        self._sequence, self._stage = sequence, stage
        return True

    def preview(self, ticket):
        """Return a read-only display snapshot, never context for a downstream action."""
        if not self._matches(ticket) or self._text is None:
            return None
        return {"stage": self._stage, "sequence": self._sequence, "text": self._text}

    def confirm_final(self, ticket, sequence, replacement=None):
        """Hand off the exact, explicitly confirmed final once to the existing reply gate."""
        if (not self._matches(ticket) or not _counter(sequence) or sequence != self._sequence
                or self._stage != "final" or self._confirmed):
            return None
        accepted = self._text if replacement is None else _bounded_text(replacement)
        self._confirmed = True
        self._text = None if self._private else accepted
        return accepted

    def context_after_reply_ack(self, ticket, sequence, *, reply_acknowledged=False):
        """Safe candidate only. Caller must supply its existing validated ACK for this exact reply."""
        if (not self._matches(ticket) or not _counter(sequence) or sequence != self._sequence
                or self._stage != "final" or not self._confirmed or self._private
                or reply_acknowledged is not True):
            return None
        return self._text

    def interrupt(self, ticket):
        """Clear caption text on hold, cancel, close, or transport failure for this capture."""
        if not self._matches(ticket):
            return False
        self._clear()
        return True
