"""One explicitly advanced, text-only and no-history roundtable per Desk."""
from dataclasses import dataclass, field
from threading import Event, Lock, Thread
import time
from uuid import uuid4

from .studio import CAST, Problem, dialogue, ident

MAX_TURNS = 9
ROUND_IDLE_SECONDS = 180
TURN_SECONDS = 150
POLL_SECONDS = .08


@dataclass
class _Turn:
    speaker: str
    stop: Event = field(default_factory=Event)


@dataclass
class _Round:
    id: str
    speakers: tuple
    model: str | None
    limit: int
    idle_since: float
    state: str = "ready"
    completed: int = 0
    attempts: int = 0
    result: dict | None = None
    error: str | None = None
    job: _Turn | None = None


class DirectorDesk:
    """Isolated one-shot LiveDesk text sessions, never a shared transcript chain."""
    def __init__(self, live):
        self.live = live
        self._lock = Lock()
        self._round = None
        self._closed = False

    @staticmethod
    def _next(row):
        if row.state in ("cancelled", "complete"):
            return None
        return row.speakers[row.completed % len(row.speakers)]

    def _snapshot(self, row):
        return {"schema": 1, "round": row.id, "state": row.state, "busy": row.job is not None,
                "text_only": True, "no_history": True, "speakers": [
                    {"id": sid, "name": CAST[sid]["name"]} for sid in row.speakers],
                "limit": row.limit, "completed": row.completed, "next_speaker": self._next(row),
                "result": dict(row.result) if row.result else None, "error": row.error}

    def _cancel_locked(self, row, detail=None):
        if row.job:
            row.job.stop.set()
        row.state, row.error, row.result = "cancelled", detail, None

    def _reap_locked(self, now):
        row = self._round
        if row and row.state not in ("thinking", "cancelled") and now - row.idle_since >= ROUND_IDLE_SECONDS:
            self._cancel_locked(row, "The private round expired. Start a new round.")

    def busy(self):
        """An admitted turn remains busy until its engine worker drains."""
        with self._lock:
            return self._round is not None and self._round.job is not None

    def reap(self):
        with self._lock:
            self._reap_locked(time.monotonic())

    def shutdown(self):
        with self._lock:
            self._closed = True
            if self._round:
                self._cancel_locked(self._round)
                self._round = None

    def routes(self, action, payload):
        if not isinstance(payload, dict):
            raise Problem("Director Mode needs a local request object.")
        allowed = {
            "start": {"speakers", "limit", "model"},
            "turn": {"round", "speaker", "text"},
            "poll": {"round"}, "pause": {"round"}, "resume": {"round"}, "cancel": {"round"},
        }
        if not isinstance(action, str) or action not in allowed or payload.keys() - allowed[action]:
            raise Problem("Choose a supported Director Mode action.")
        if action == "start":
            return self.start(payload.get("speakers"), payload.get("limit"), payload.get("model"))
        token = ident(payload.get("round"))
        with self._lock:
            self._reap_locked(time.monotonic())
            row = self._round
            if self._closed or row is None or row.id != token:
                raise Problem("This private round is not open. Start a new round.")
            if action == "turn":
                self._submit_locked(row, payload.get("speaker"), payload.get("text"))
            elif action == "pause":
                if row.state not in ("ready", "thinking", "paused"):
                    raise Problem("There is no active round to pause.")
                if row.job:
                    row.job.stop.set()
                # A paused reply cannot later reappear after Resume.
                row.result = row.error = None
                row.state, row.idle_since = "paused", time.monotonic()
            elif action == "resume":
                if row.state != "paused":
                    raise Problem("Pause the round before resuming it.")
                row.state, row.idle_since = "ready", time.monotonic()
                self._finish_if_limited(row)
            elif action == "cancel":
                self._cancel_locked(row)
            return self._snapshot(row)

    def start(self, speakers, limit=None, model=None):
        if (not isinstance(speakers, list) or not 2 <= len(speakers) <= 3
                or any(not isinstance(sid, str) or sid not in CAST for sid in speakers)
                or len(set(speakers)) != len(speakers)):
            raise Problem("Choose 2 or 3 different named cast members in speaking order.")
        limit = len(speakers) * 2 if limit is None else limit
        if type(limit) is not int or not len(speakers) <= limit <= MAX_TURNS:
            raise Problem("Choose a turn limit from the number of speakers to 9.")
        if model is not None and (not isinstance(model, str) or not 1 <= len(model) <= 180):
            raise Problem("Choose an installed local model.")
        with self._lock:
            now = time.monotonic()
            self._reap_locked(now)
            if self._closed:
                raise Problem("Director Mode is closed.")
            if self._round and (self._round.job or self._round.state not in ("cancelled", "complete")):
                raise Problem("Finish or cancel the current round, and let its current reply stop first.")
            if self.live.release_occupancy()["open_sessions"]:
                raise Problem("End the current Live Talk conversation before starting Director Mode.")
            self._round = _Round(uuid4().hex, tuple(speakers), model, limit, now)
            return self._snapshot(self._round)

    @staticmethod
    def _finish_if_limited(row):
        if row.completed >= row.limit:
            row.state = "complete"
        elif row.attempts >= row.limit + 3:
            row.state = "complete"
            row.error = "This round reached its manual attempt limit. Start a new round to continue."

    def _submit_locked(self, row, speaker, value):
        if row.state != "ready" or row.job is not None:
            raise Problem("Finish or stop the current reply before sending another turn.")
        if speaker != self._next(row):
            raise Problem("Choose the current speaker in the accepted round order.")
        text = dialogue(value)
        if self.live.release_occupancy()["open_sessions"]:
            raise Problem("End the current Live Talk conversation before directing a turn.")
        job = _Turn(speaker)
        row.job, row.state, row.result, row.error = job, "thinking", None, None
        row.attempts += 1
        row.idle_since = time.monotonic()
        try:
            Thread(target=self._run, args=(row, job, text), name="dex-director-turn", daemon=True).start()
        except RuntimeError as exc:
            row.job, row.state = None, "ready"
            row.attempts -= 1
            raise Problem("The local Director turn could not start.") from exc

    def _run(self, row, job, text):
        token = session = result = error = None
        try:
            if job.stop.is_set():
                return
            if self.live.release_occupancy()["open_sessions"]:
                error = "End the current Live Talk conversation before directing a turn."
                return
            opened = self.live.start(job.speaker, model=row.model, recap_id=None, text_only=True,
                                    no_history=True, warm=False, exclusive=True)
            token = opened["session"]
            if opened.get("text_only") is not True or opened.get("no_history") is not True:
                error = "The host could not confirm private text-only mode. Nothing was sent."
                return
            if self.live.release_occupancy()["open_sessions"] != 1:
                error = "End the other Live Talk conversation before directing a turn."
                return
            session = self.live.get(token)
            with self._lock:
                if job.stop.is_set():
                    return
                turn = session.submit_text(text)["turn"]
            cursor = 0
            deadline = time.monotonic() + TURN_SECONDS
            while not job.stop.is_set() and time.monotonic() < deadline:
                data = session.poll(cursor, min(POLL_SECONDS, max(0, deadline - time.monotonic())))
                cursor = data["cursor"]
                if data["closed"]:
                    break
                for event in data["events"]:
                    if event["turn"] != turn:
                        continue
                    if event["type"] == "transcript":
                        result = event["reply"]
                        return
                    if event["type"] in ("error", "empty"):
                        error = "The local model could not finish this text reply. Nothing was retried."
                        return
            if not job.stop.is_set():
                error = "The local text reply did not finish. It was stopped, not retried."
        except Problem:
            error = "The Director could not use the selected local model. Check it and try manually."
        except Exception:
            error = "The local Director turn stopped. Nothing was retried."
        finally:
            try:
                if token is not None:
                    self.live.close(token)
                # Keep the one-turn gate until the old model worker exits.
                # The interrupt is immediate for the UI, even if inference
                # needs a moment to honor its already signaled stop token.
                if session is not None and (work := getattr(session, "future", None)) is not None:
                    try:
                        work.result()
                    except Exception:
                        pass
            finally:
                with self._lock:
                    if row.job is job:
                        row.job = None
                    if self._round is row and row.state == "thinking" and not job.stop.is_set():
                        row.state, row.error = "ready", error
                        row.idle_since = time.monotonic()
                        if result:
                            row.completed += 1
                            row.result = {"index": row.completed, "speaker": job.speaker, "text": result}
                        self._finish_if_limited(row)
                    elif self._round is row and row.state == "ready":
                        self._finish_if_limited(row)
