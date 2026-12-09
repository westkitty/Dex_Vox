#!/usr/bin/env python3
"""Compare playback lead policies against deterministic, non-audio fixture timelines.

Model of cast_desk/live.js processEvent/clearAudio/complete: decode completions
are serialized; a node starts at max(decoded + 30 ms, playhead). More than
24 seconds already queued at a decode fails; a cancelled generation cannot
schedule more nodes or ACK. The lab excludes microphone, display, WebAudio
device clock, network capture, prediction accuracy and hardware acoustics.
Times are fixture offsets from the end of user input, not measured mic-to-ear.
"""

from dataclasses import asdict, dataclass
import json


FIXED_SAFETY_MS = 30
MAX_ADAPTIVE_START_MS = 120
MAX_QUEUED_MS = 24_000
MAX_FIXTURE_MS = 120_000
MAX_CHUNKS = 5
LATE_FIXTURE_TARGET_MS = 2_000


@dataclass(frozen=True)
class Chunk:
    decoded_ms: int
    duration_ms: int


@dataclass(frozen=True)
class Turn:
    name: str
    chunks: tuple[Chunk, ...]
    drained_ms: int
    cancel_ms: int | None = None

    def __post_init__(self):
        if not isinstance(self.name, str) or not 0 < len(self.name) <= 64:
            raise ValueError("Invalid fixture name.")
        if not 1 <= len(self.chunks) <= MAX_CHUNKS:
            raise ValueError("A fixture must model one to five chunks.")
        prior = 0
        for chunk in self.chunks:
            if (type(chunk.decoded_ms) is not int or type(chunk.duration_ms) is not int
                    or not prior <= chunk.decoded_ms <= MAX_FIXTURE_MS
                    or not 0 < chunk.duration_ms <= MAX_FIXTURE_MS):
                raise ValueError("Invalid or out-of-order fixture chunk.")
            prior = chunk.decoded_ms
        if type(self.drained_ms) is not int or not prior <= self.drained_ms <= MAX_FIXTURE_MS:
            raise ValueError("Drain follows the final decoded chunk.")
        if (self.cancel_ms is not None and
                (type(self.cancel_ms) is not int or not 0 <= self.cancel_ms <= MAX_FIXTURE_MS)):
            raise ValueError("Invalid fixture cancellation time.")


@dataclass(frozen=True)
class Result:
    scheduled_start_ms: int | None
    first_play_ms: int | None
    playback_gaps: int
    playback_gap_ms: int
    clipped_audio_ms: int
    revoked_nodes: int
    stale_chunks_dropped: int
    stale_events_dropped: int
    audible_after_cutoff_ms: int
    played_ms: int
    ack_ms: int | None
    overflow: bool
    observed_required_startup_ms: int | None


def run_turn(turn, startup_ms):
    """Schedule only each ready chunk; do not inspect future times to choose lead."""
    if type(startup_ms) is not int or not FIXED_SAFETY_MS <= startup_ms <= MAX_ADAPTIVE_START_MS:
        raise ValueError("Startup lead is outside the lab bounds.")
    nodes = []
    stale = 0
    overflow = False
    cutoff = turn.cancel_ms
    end = 0
    for chunk in turn.chunks:
        if cutoff is not None and chunk.decoded_ms >= cutoff:
            stale += 1
            continue
        if end - chunk.decoded_ms > MAX_QUEUED_MS:
            cutoff = chunk.decoded_ms
            stale += 1
            overflow = True
            continue
        lead = startup_ms if not nodes else FIXED_SAFETY_MS
        start = max(chunk.decoded_ms + lead, end)
        end = start + chunk.duration_ms
        nodes.append((start, end))

    played = [(start, min(end, cutoff) if cutoff is not None else end)
              for start, end in nodes if cutoff is None or start < cutoff]
    gaps = [start - prev_end for (_, prev_end), (start, _) in zip(played, played[1:])
            if start > prev_end]
    clipped = sum(max(0, end - cutoff) for start, end in nodes if start < cutoff < end) if cutoff is not None else 0
    revoked = sum(start >= cutoff for start, _ in nodes) if cutoff is not None else 0
    completion_ms = max(turn.drained_ms, nodes[-1][1]) if nodes else None
    ack_ms = completion_ms if completion_ms is not None and (cutoff is None or completion_ms < cutoff) else None
    required = None
    if ack_ms is not None:
        first_decode = turn.chunks[0].decoded_ms
        elapsed_content = 0
        lead_needed = [FIXED_SAFETY_MS]
        for chunk in turn.chunks:
            lead_needed.append(chunk.decoded_ms + FIXED_SAFETY_MS - first_decode - elapsed_content)
            elapsed_content += chunk.duration_ms
        required = max(lead_needed)
    return Result(
        scheduled_start_ms=nodes[0][0] if nodes else None,
        first_play_ms=played[0][0] if played else None,
        playback_gaps=len(gaps),
        playback_gap_ms=sum(gaps),
        clipped_audio_ms=clipped,
        revoked_nodes=revoked,
        stale_chunks_dropped=stale,
        stale_events_dropped=stale + int(cutoff is not None and turn.drained_ms >= cutoff),
        audible_after_cutoff_ms=(sum(max(0, end - max(start, cutoff)) for start, end in played)
                                 if cutoff is not None else 0),
        played_ms=sum(end - start for start, end in played),
        ack_ms=ack_ms,
        overflow=overflow,
        observed_required_startup_ms=required,
    )


class Adaptive:
    """Use the previous uninterrupted, acknowledged turn; never peek before start."""

    def __init__(self):
        self.startup_ms = FIXED_SAFETY_MS

    def observe(self, result):
        if result.observed_required_startup_ms is not None:
            self.startup_ms = min(MAX_ADAPTIVE_START_MS, result.observed_required_startup_ms)


def _turn(name, times, first_duration=250, cancel_ms=None):
    chunks = tuple(Chunk(ready, first_duration) for ready in times)
    return Turn(name, chunks, times[-1] + 20, cancel_ms)


def fixture_scenarios():
    return {
        "stable": [_turn("steady first", [350, 530, 745, 1000]),
                   _turn("steady repeat", [400, 595, 800, 1060])],
        "repeat-jitter": [_turn("learnable jitter first", [600, 900, 1120, 1380]),
                          _turn("same jitter next turn", [610, 910, 1130, 1390]),
                          _turn("settled connection", [600, 790, 1010, 1220])],
        "late-burst": [_turn("single burst", [620, 1030, 1160, 1390], first_duration=210),
                       _turn("already close to two seconds", [1930, 2090, 2330, 2570]),
                       _turn("steady again", [600, 770, 1000, 1240])],
        "cancel-and-replace": [_turn("cancel before buffered start", [450, 500, 880], 300, 525),
                               _turn("cancel during speech", [500, 730, 1000], 300, 650),
                               _turn("new generation", [545, 730, 935, 1140])],
        "route-reset": [_turn("fresh output route has no inherited jitter", [480, 640, 842, 1080])],
    }


def compare():
    report = {
        "version": 1,
        "evidence": "Deterministic fixture schedule only, not real audio, latency or throughput.",
        "runtime_changed": False,
        "target_first_play_ms": LATE_FIXTURE_TARGET_MS,
        "methods": {
            "current": "fixed 30 ms at each decode",
            "fixed-startup": "120 ms first chunk only, 30 ms later",
            "adaptive": "previous completed turn, capped 30–120 ms first chunk only",
        },
        "scenarios": {},
    }
    for pattern, turns in fixture_scenarios().items():
        learner = Adaptive()  # Device/route changes start without historical timing.
        rows = []
        for turn in turns:
            baseline = run_turn(turn, FIXED_SAFETY_MS)
            fixtures = {
                "current": (FIXED_SAFETY_MS, baseline),
                "fixed-startup": (MAX_ADAPTIVE_START_MS, run_turn(turn, MAX_ADAPTIVE_START_MS)),
                "adaptive": (learner.startup_ms, run_turn(turn, learner.startup_ms)),
            }
            values = {}
            for method, (lead, result) in fixtures.items():
                first = result.first_play_ms
                values[method] = {
                    **asdict(result),
                    "startup_lead_ms": lead,
                    "additional_first_play_ms": (first - baseline.first_play_ms
                        if first is not None and baseline.first_play_ms is not None else None),
                    "misses_fixture_first_play_target": first is not None and first > LATE_FIXTURE_TARGET_MS,
                }
            learner.observe(fixtures["adaptive"][1])
            rows.append({"turn": turn.name, "cancel_ms": turn.cancel_ms,
                         "chunks": [asdict(chunk) for chunk in turn.chunks], "methods": values})
        report["scenarios"][pattern] = rows
    report["assessment"] = {
        "decision": "Keep current live policy; candidate only for controlled follow-up.",
        "why": (
            "Causal history removes repeat jitter in its second fixture turn, "
            "but cannot anticipate the first burst or a route change. "
            "Inherited headroom can push an otherwise compliant reply past 2 s."
        ),
        "next_proof": "Collect consented device-time first-play, audible gaps and stale-node cancellation on both Macs.",
    }
    return report


if __name__ == "__main__":
    print(json.dumps(compare(), indent=2))
