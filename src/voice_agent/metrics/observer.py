"""Per-turn latency observer: stage-boundary timestamps written to JSONL.

A turn is one user turn plus the agent's response to it. It opens when the aggregator
asks the LLM to answer (or announces the user's turn ended), whichever the turn-taking
mode uses to decide that, and closes when the bot finishes speaking, the user interrupts
it, or the next turn begins. Raw VAD stops are not turn boundaries: a pause inside an
utterance produces one, and so does every mode that detects turns on the server. Every timestamp
comes from the pipeline clock at the moment the frame was pushed, not when this
observer got around to handling it, then is shifted onto wall-clock time.

``playback_handoff`` is when the output transport took the first audio chunk;
``playback_start`` adds the output device's reported latency to that, estimating
when the sound becomes audible.
"""

import asyncio
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from loguru import logger
from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    CancelFrame,
    EndFrame,
    InterruptionFrame,
    LLMContextFrame,
    LLMFullResponseEndFrame,
    LLMTextFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
    TTSStoppedFrame,
    UserStoppedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.observers.base_observer import BaseObserver, FramePushed
from pipecat.processors.frame_processor import FrameDirection

# (name, start mark, end mark): consecutive stage boundaries, in pipeline order.
STAGES = (
    ("stt", "speech_end", "final_transcript"),
    ("turn_wait", "final_transcript", "llm_request"),
    ("llm_ttft", "llm_request", "llm_first_token"),
    ("tts_ttfb", "llm_first_token", "tts_first_audio"),
    ("handoff", "tts_first_audio", "playback_handoff"),
    ("device", "playback_handoff", "playback_start"),
    ("total", "speech_end", "playback_start"),
)


@dataclass
class _Turn:
    turn_id: int
    marks: dict[str, float] = field(default_factory=dict)  # pipeline-clock seconds
    user_text: str = ""
    interrupted: bool = False
    output_latency_s: float = 0.0
    speculative: bool = False  # LLM request was issued ahead of the committed end of turn
    eager_missed: bool = False  # ...and discarded, so the request was made again
    user_stopped: bool = False  # the aggregator announced the end of the user's turn
    llm_ended: bool = False
    tts_stopped: bool = False


class TurnLatencyObserver(BaseObserver):
    def __init__(
        self,
        log_path: Path,
        label: str = "",
        output_latency: Callable[[], float] | None = None,
        settings: dict | None = None,
        **kwargs,
    ):
        super().__init__(observe_every_push=False, **kwargs)
        self._path = log_path
        self._label = label
        self._settings = settings or {}
        self._output_latency = output_latency or (lambda: 0.0)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._turn_count = 0
        self._turn: _Turn | None = None
        self._wall_offset: float | None = None  # wall-clock seconds minus pipeline-clock seconds
        self._transcripts: list[tuple[float, str]] = []
        self._last_vad_stop: tuple[float, float] | None = None  # (pipeline time, stop_secs)

    async def on_push_frame(self, data: FramePushed):
        frame, now = data.frame, data.timestamp / 1e9
        downstream = data.direction == FrameDirection.DOWNSTREAM
        if self._wall_offset is None:
            self._wall_offset = time.time() - now

        if isinstance(frame, TranscriptionFrame):
            self._transcripts.append((now, frame.text.strip()))
        elif isinstance(frame, VADUserStoppedSpeakingFrame):
            if downstream:  # the VAD broadcasts a copy upstream; count the stop once
                self._last_vad_stop = (now, frame.stop_secs)
        elif isinstance(frame, LLMContextFrame):
            await self._ensure_turn(now)
            self._mark_llm_request(frame, now)
        elif isinstance(frame, UserStoppedSpeakingFrame):
            if downstream:
                await self._user_stopped(now)
        elif isinstance(frame, (EndFrame, CancelFrame)):
            await self._finish_turn()
        elif self._turn is None:
            return
        elif isinstance(frame, LLMTextFrame):
            self._mark_first("llm_first_token", now)
            self._capture_transcript()
        elif isinstance(frame, LLMFullResponseEndFrame):
            self._turn.llm_ended = True
        elif isinstance(frame, TTSAudioRawFrame):
            self._mark_first("tts_first_audio", now)
        elif isinstance(frame, TTSStoppedFrame):
            self._turn.tts_stopped = True
        elif isinstance(frame, BotStartedSpeakingFrame):
            self._mark_playback(now)
        elif isinstance(frame, BotStoppedSpeakingFrame):
            # The bot also falls silent between sentences while the response is still coming.
            if self._turn.llm_ended and self._turn.tts_stopped:
                await self._finish_turn()
        elif isinstance(frame, InterruptionFrame):
            # Broadcast whenever the user starts speaking. A turn still open here has an
            # unfinished response, so if one was requested the user cut it off.
            self._turn.interrupted = "llm_request" in self._turn.marks
            await self._finish_turn()

    async def _ensure_turn(self, now: float) -> None:
        """Open a turn for this request, unless it belongs to the user turn already open."""
        if self._turn is not None and not self._turn.user_stopped:
            return
        await self._finish_turn()
        self._turn_count += 1
        self._turn = _Turn(self._turn_count)
        if self._last_vad_stop is not None:
            vad_now, stop_secs = self._last_vad_stop
            self._turn.marks["vad_stop"] = vad_now
            self._turn.marks["speech_end"] = vad_now - stop_secs
            self._last_vad_stop = None
        else:
            self._turn.marks["speech_end"] = now

    async def _user_stopped(self, now: float) -> None:
        """The aggregator announced the end of the user's turn."""
        if self._turn is None or self._turn.user_stopped:
            await self._ensure_turn(now)
        self._turn.user_stopped = True

    def _mark_first(self, name: str, now: float) -> None:
        self._turn.marks.setdefault(name, now)

    def _mark_llm_request(self, frame: LLMContextFrame, now: float) -> None:
        turn = self._turn
        if frame.speculation:
            turn.speculative = True
            turn.marks.setdefault("llm_request", now)
        elif turn.speculative and "llm_first_token" not in turn.marks:
            # A speculation was discarded; this request is the one that counts.
            turn.eager_missed = True
            turn.marks["llm_request"] = now
        else:
            turn.marks.setdefault("llm_request", now)

    def _mark_playback(self, now: float) -> None:
        if "playback_handoff" in self._turn.marks:
            return
        self._turn.output_latency_s = self._output_latency()
        self._turn.marks["playback_handoff"] = now
        self._turn.marks["playback_start"] = now + self._turn.output_latency_s

    def _capture_transcript(self) -> None:
        """Take the latest transcript seen so far as the turn's final one."""
        if "final_transcript" in self._turn.marks or not self._transcripts:
            return
        self._turn.marks["final_transcript"] = self._transcripts[-1][0]
        self._turn.user_text = " ".join(text for _, text in self._transcripts)
        self._transcripts.clear()

    async def _finish_turn(self) -> None:
        turn, self._turn = self._turn, None
        if turn is None:
            return
        record = self._record(turn)
        logger.info(
            f"turn {turn.turn_id}: total={_fmt(record['ms'].get('total'))} "
            f"(stt={_fmt(record['ms'].get('stt'))} turn={_fmt(record['ms'].get('turn_wait'))} "
            f"llm={_fmt(record['ms'].get('llm_ttft'))} "
            f"tts={_fmt(record['ms'].get('tts_ttfb'))}) interrupted={turn.interrupted}"
        )
        await asyncio.to_thread(self._append, json.dumps(record))

    def _record(self, turn: _Turn) -> dict:
        marks = turn.marks
        ms = {
            name: round((marks[end] - marks[start]) * 1000, 1)
            for name, start, end in STAGES
            if start in marks and end in marks
        }
        return {
            "label": self._label,
            "settings": self._settings,
            "turn_id": turn.turn_id,
            "complete": "playback_start" in marks,
            "interrupted": turn.interrupted,
            "output_latency_ms": round(turn.output_latency_s * 1000, 1),
            "speculative": turn.speculative,
            "eager_missed": turn.eager_missed,
            "user_text": turn.user_text,
            "t": {k: round(v + self._wall_offset, 4) for k, v in marks.items()},
            "ms": ms,
        }

    def _append(self, line: str) -> None:
        with self._path.open("a") as f:
            f.write(line + "\n")


def _fmt(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.0f}ms"
