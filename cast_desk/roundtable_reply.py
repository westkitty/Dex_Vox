"""One explicitly requested, private character draft; never a rendered reply."""
from contextlib import closing, nullcontext
from threading import Event, Timer
from unicodedata import category

from .live import LiveBackend
from .studio import CAST, Problem, dialogue

_MAX = 700
_SECONDS = 65
_GUIDANCE = (
    " Answer this single cue in your own voice. Use one or two short spoken "
    "sentences. Return only your dialogue, without headings, speaker labels, "
    "Markdown or stage directions."
)


class _ReplyStop:
    def __init__(self, owner, deadline):
        self.owner, self.deadline = owner, deadline

    def is_set(self):
        return self.owner.is_set() or self.deadline.is_set()


def _text(value):
    clean = dialogue(value)
    if any(category(c) in ("Cc", "Cs") and c not in "\n\r\t" for c in clean):
        raise Problem("The local reply contained unsupported text.")
    return clean


def draft_reply(backend, profiles, speaker, cue, stop):
    if not isinstance(backend, LiveBackend) or not backend.model or speaker not in CAST:
        raise Problem("Choose a verified local conversation model before asking for a character reply.")
    cue = _text(cue)
    deadline = Event()
    effective = _ReplyStop(stop, deadline)
    timer = Timer(_SECONDS, deadline.set)
    timer.daemon = True
    timer.start()
    try:
        if effective.is_set():
            raise Problem("The character reply was stopped.")
        model, digest = backend.model_identity()
        backend.verify_model_details(model)
        backend.check_model_pin(model, digest)
        pinned = profiles.comparison_snapshot([speaker])[speaker]
        settings, _ = pinned
        system = (settings.get("prompt") or CAST[speaker]["persona"]) + _GUIDANCE
        messages = [{"role": "system", "content": system}, {"role": "user", "content": cue}]
        chunks = backend.generate(messages, effective, model=model)
        scope = closing(chunks) if callable(getattr(chunks, "close", None)) else nullcontext(chunks)
        pieces, size = [], 0
        with scope as stream:
            for part in stream:
                if effective.is_set():
                    break
                if type(part) is not str:
                    raise Problem("The local reply had an unexpected format.")
                size += len(part)
                if size > _MAX:
                    raise Problem("The local reply was too long to preview.")
                pieces.append(part)
        if effective.is_set():
            raise Problem("The character reply did not finish in time or was stopped.")
        value = _text("".join(pieces))
        backend.check_model_pin(model, digest)
        if profiles.comparison_snapshot([speaker])[speaker] != pinned:
            raise Problem("This character's settings changed during the draft.")
        if effective.is_set():
            raise Problem("The character reply was stopped.")
        return value
    except Problem:
        if stop.is_set():
            raise Problem("The character reply was stopped.") from None
        if deadline.is_set():
            raise Problem("The local character reply timed out; nothing was rendered.") from None
        raise Problem("The local character reply could not be verified; nothing was rendered.") from None
    finally:
        timer.cancel()
