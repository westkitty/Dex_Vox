"""Same-cue comparison of two independently generated local text replies."""
from dataclasses import dataclass, field
from secrets import randbelow
from threading import Event, Lock, Thread
import time
from uuid import uuid4

from .live import LiveBackend, inference_selection, STANDARD_INFERENCE_PRESET
from .studio import CAST, Problem, dialogue, ident


class Changed(Problem):
    pass


@dataclass
class _Pair:
    id: str
    order: tuple
    busy: bool = True
    state: str = "thinking"
    options: tuple = ()
    choice: str | None = None
    error: str | None = None
    model: str | None = None
    ended: float = 0
    stop: Event = field(default_factory=Event)


class BlindComparison:
    def __init__(self, live):
        self.live = live
        self.lock = Lock()
        self.pair = None
        self.closed = False

    def busy(self):
        with self.lock:
            return bool(self.pair and self.pair.busy)

    def _clear(self, pair):
        pair.stop.set()
        pair.state = "cancelled"
        pair.options = ()
        pair.choice = pair.error = pair.model = None

    def _reap(self, now):
        if self.pair and not self.pair.busy and now - self.pair.ended >= 180:
            self._clear(self.pair)
            self.pair = None

    def reap(self):
        with self.lock:
            self._reap(time.monotonic())

    def shutdown(self):
        with self.lock:
            self.closed = True
            if self.pair:
                self._clear(self.pair)
            self.pair = None

    @staticmethod
    def _snapshot(pair):
        named = pair.state == "revealed"
        return {
            "schema": 1, "pair": pair.id, "state": pair.state, "busy": pair.busy,
            "text_only": True, "no_history": True, "model": pair.model,
            "replies": [{"label": label, "text": answer, **(
                         {"character": CAST[actor]["name"], "revision": revision} if named else {}
                        )} for label, (actor, revision, answer) in zip("AB", pair.options)],
            "choice": pair.choice if named else None, "error": pair.error,
        }

    def routes(self, action, args):
        allowed = {"start": {"speakers", "cue", "model"}, "poll": {"pair"},
                   "choose": {"pair", "choice"}, "cancel": {"pair"}}
        if not isinstance(args, dict) or action not in allowed or args.keys() - allowed[action]:
            raise Problem("Choose a supported private comparison action.")
        if action == "start":
            return self._start(args)
        token = ident(args.get("pair"))
        with self.lock:
            self._reap(time.monotonic())
            pair = self.pair
            if not pair or pair.id != token:
                raise Problem("This comparison has been cleared or expired.")
            if action == "choose":
                if pair.state != "ready" or args.get("choice") not in ("A", "B", "tie"):
                    raise Problem("Choose A, B or Neither once the two replies are ready.")
                pair.choice = args["choice"]
                pair.state = "revealed"
            elif action == "cancel":
                self._clear(pair)
            return self._snapshot(pair)

    def _start(self, args):
        actors, requested = args.get("speakers"), args.get("model")
        if (not isinstance(actors, list) or len(actors) != 2
                or any(not isinstance(actor, str) or actor not in CAST for actor in actors)
                or actors[0] == actors[1]):
            raise Problem("Choose two different named characters.")
        if requested is not None and (not isinstance(requested, str) or not 1 <= len(requested) <= 180):
            raise Problem("Choose an installed local model.")
        cue = dialogue(args.get("cue"))
        with self.lock:
            self._reap(time.monotonic())
            if self.closed or not isinstance(self.live.backend, LiveBackend) or not self.live.profiles:
                raise Problem("This comparison requires a verified local model and character profiles.")
            if self.pair and self.pair.busy:
                raise Problem("Wait for the interrupted local comparison to stop.")
            if any(self.live.release_occupancy().values()):
                raise Problem("End the current conversation or local model check first.")
            if self.pair:
                self._clear(self.pair)
            # Randomize the displayed labels, independent of dropdown ordering.
            pair = self.pair = _Pair(uuid4().hex, tuple(actors if randbelow(2) else reversed(actors)))
            try:
                Thread(target=self._run, args=(pair, cue, requested), name="dex-blind-pair", daemon=True).start()
            except RuntimeError as exc:
                self.pair = None
                raise Problem("The comparison could not start. No prompt was sent.") from exc
            return self._snapshot(pair)

    def _answer(self, pair, actor, cue, model_pin, settings):
        token = session = None
        try:
            opened = self.live.start(actor, model=model_pin[0], text_only=True, no_history=True,
                                     exclusive=True, comparison_pin=(*model_pin, settings))
            token = opened["session"]
            expected = inference_selection(STANDARD_INFERENCE_PRESET)
            if (opened.get("text_only") is not True or opened.get("no_history") is not True
                    or opened.get("model") != model_pin[0] or any(opened.get(k) != v for k, v in expected.items())):
                raise Changed()
            session = self.live.get(token)
            with self.lock:
                if pair.stop.is_set():
                    return None
                turn = session.submit_text(cue)["turn"]
            cursor, deadline = 0, time.monotonic() + 90
            while not pair.stop.is_set() and time.monotonic() < deadline:
                result = session.poll(cursor, .10)
                cursor = result["cursor"]
                if result["closed"]:
                    break
                for event in result["events"]:
                    if event["turn"] != turn:
                        continue
                    if event["type"] == "transcript":
                        return event["reply"]
                    if event["type"] in ("error", "empty"):
                        return None
            return None
        finally:
            if token is not None:
                self.live.close(token)
            # No second speaker or competing foreground action while old work drains.
            if session is not None and (work := getattr(session, "future", None)) is not None:
                try:
                    work.result()
                except Exception:
                    pass

    def _run(self, pair, cue, requested):
        replies, error, model = [], None, None
        try:
            if pair.stop.is_set():
                return
            backend = self.live.backend
            model_pin = backend.model_identity(requested)
            if not model_pin[1]:
                raise Problem("The local model could not be pinned.")
            model = model_pin[0]
            profiles = self.live.profiles
            pins = profiles.comparison_snapshot(pair.order)

            def check():
                if (backend.model_identity(model) != model_pin
                        or profiles.comparison_snapshot(pair.order) != pins):
                    raise Changed()

            for actor in pair.order:
                if pair.stop.is_set():
                    return
                check()
                settings, revision = pins[actor]
                text = self._answer(pair, actor, cue, model_pin, settings)
                check()
                if not text:
                    raise Problem("One local reply did not finish.")
                # The latest settings-change marker plus the content fingerprint makes
                # this attribution useful even for never-edited built-in characters.
                fingerprint = profiles._settings_digest(settings)[:12]
                replies.append((actor, f"{revision[:8]} · {fingerprint}" if revision else fingerprint, text))
            check()
        except Changed:
            error = "The model or a character profile changed. Both replies were discarded."
        except Exception:
            error = "The local pair did not finish. Neither reply was kept or retried."
        finally:
            with self.lock:
                pair.busy = False
                pair.ended = time.monotonic()
                if self.pair is pair and not pair.stop.is_set():
                    pair.state = "ready" if not error and len(replies) == 2 else "failed"
                    pair.options = tuple(replies) if pair.state == "ready" else ()
                    pair.error, pair.model = error, model
