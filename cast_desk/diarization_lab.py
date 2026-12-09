"""Optional offline evaluation of existing anonymous, time-aligned annotations.

This does not identify people, acquire audio, run a classifier, verify human
consent, or create files. A caller must obtain affirmative consent beforehand
and immediately revoke the per-evaluation gate if anyone withdraws or joins.
Never share a gate between sessions or annotation artifacts.

The aggregate uses the standard time-weighted diarization error decomposition
with zero collar and overlap scored. The original implementation below does
not import any model, metric library, or platform runtime. See the metric:
https://pyannote.github.io/pyannote-metrics/reference.html#diarization
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
import math
from threading import Lock
import time
from typing import Callable


_MAX_SPEAKERS = 8
_MAX_SEGMENTS = 2048
_MAX_DURATION_MS = 3_600_000
_PERMISSION_SECONDS = 900.0
_HYPOTHESIS_LABELS = frozenset(f"S{i}" for i in range(1, _MAX_SPEAKERS + 1))


class ConsentRequired(ValueError):
    """No current, unanimous permission for this private evaluation."""


@dataclass(frozen=True)
class Segment:
    start_ms: int
    end_ms: int
    speaker: str | None


@dataclass(frozen=True)
class Report:
    reference_speaker_ms: int
    correct_speaker_ms: int
    missed_speech_ms: int
    false_alarm_ms: int
    confused_speaker_ms: int
    reference_overlap_wall_ms: int
    anonymous_hypothesis_wall_ms: int

    @property
    def error_rate(self) -> float | None:
        """Unclamped; over-reporting can exceed 1, and zero truth is undefined."""
        if not self.reference_speaker_ms:
            return None
        return (self.missed_speech_ms + self.false_alarm_ms + self.confused_speaker_ms) / self.reference_speaker_ms


class EvaluationGate:
    """A single episode's in-memory, opt-in admission gate.

    Reference annotators use P1..Pn, one opaque label per consenting participant;
    classifier exports may use S1..S8 and None for unattributed speech. Concurrent
    unattributed intervals count as one unknown speech stream, not identities.
    Label namespaces are independent; this API never accepts names or returns
    mappings. An authorization change invalidates prior permits even when all
    agree again.
    """

    def __init__(self, participant_count: int, *, clock: Callable[[], float] = time.monotonic):
        if type(participant_count) is not int or not 1 <= participant_count <= _MAX_SPEAKERS:
            raise ValueError("Evaluation requires one to eight anonymous participants.")
        self._reference = frozenset(f"P{i}" for i in range(1, participant_count + 1))
        self._clock = clock
        self._lock = Lock()
        self._permit = None
        self._issued = self._expires = 0.0

    def authorize(self, *, enabled: bool, decisions: dict[str, bool]) -> object:
        """Start a new 15-minute permit only with exact unanimous opt-in."""
        with self._lock:
            self._permit = None
            if (enabled is not True or type(decisions) is not dict or len(decisions) != len(self._reference)
                    or decisions.keys() != self._reference or not all(v is True for v in decisions.values())):
                raise ConsentRequired("Each participant must opt in before checking speaker labels.")
            issued = self._clock()
            if not math.isfinite(issued):
                raise ConsentRequired("Cannot establish a current evaluation permission.")
            self._issued = issued
            self._expires = issued + _PERMISSION_SECONDS
            self._permit = object()
            return self._permit

    def revoke(self) -> None:
        """Withdraw immediately; no episode data or permit is persisted."""
        with self._lock:
            self._permit = None

    def _admit(self, permit: object) -> None:
        with self._lock:
            if self._permit is None or self._permit is not permit:
                raise ConsentRequired("The evaluation permission is missing, replaced, or revoked.")
            if not self._issued <= self._clock() < self._expires:
                self._permit = None
                raise ConsentRequired("The evaluation permission expired; confirm consent again.")

    def score(
        self, permit: object, duration_ms: int, reference: list[Segment] | tuple[Segment, ...],
        hypothesis: list[Segment] | tuple[Segment, ...],
    ) -> Report:
        # Do not touch annotation data unless currently authorized. Recheck after
        # scoring so an intervening withdrawal or renewal invalidates the result.
        self._admit(permit)
        result = _score(duration_ms, reference, hypothesis, self._reference)
        self._admit(permit)
        return result


def _validate(segments, duration, permitted_labels, *, anonymous: bool):
    if type(segments) not in (tuple, list) or len(segments) > _MAX_SEGMENTS:
        raise ValueError("Supply a bounded list or tuple of annotation segments.")
    # Snapshot before reading segment fields; data is not retained by the gate.
    snapshot = tuple(segments)
    if len(snapshot) > _MAX_SEGMENTS:
        raise ValueError("Too many annotation segments.")
    for segment in snapshot:
        if type(segment) is not Segment:
            raise ValueError("Annotation must contain Segments.")
        start, end, label = segment.start_ms, segment.end_ms, segment.speaker
        if type(start) is not int or type(end) is not int or not 0 <= start < end <= duration:
            raise ValueError("Segment's integer time bounds must be inside the episode.")
        if not (label is None and anonymous) and (type(label) is not str or label not in permitted_labels):
            raise ValueError("Annotation label must be anonymous and in scope.")
    return snapshot


def _max_correct_ms(weights: dict[tuple[str, str], int], reference_labels: frozenset[str]) -> int:
    # Exact one-to-one assignment over at most eight aliases. A hypothesis
    # with no chosen match remains unmatched, and labels never leave the lab.
    possible = {0: 0}
    ref = sorted(reference_labels)
    for hyp in sorted({label for label, _ in weights}):
        updated = possible.copy()
        for used, duration in possible.items():
            for index, label in enumerate(ref):
                bit = 1 << index
                weight = weights.get((hyp, label), 0)
                if weight and not used & bit:
                    updated[used | bit] = max(updated.get(used | bit, 0), duration + weight)
        possible = updated
    return max(possible.values())


def _score(duration_ms, reference, hypothesis, reference_labels) -> Report:
    if type(duration_ms) is not int or not 0 < duration_ms <= _MAX_DURATION_MS:
        raise ValueError("Evaluation requires a positive integer episode length, at most one hour.")
    reference = _validate(reference, duration_ms, reference_labels, anonymous=False)
    hypothesis = _validate(hypothesis, duration_ms, _HYPOTHESIS_LABELS, anonymous=True)
    boundaries = defaultdict(list)
    for side, segments in enumerate((reference, hypothesis)):
        for segment in segments:
            boundaries[segment.start_ms].append((side, segment.speaker, 1))
            boundaries[segment.end_ms].append((side, segment.speaker, -1))

    previous = 0
    ref_count, hyp_count = Counter(), Counter()
    active = (ref_count, hyp_count)
    weights = defaultdict(int)
    ref_ms = missed = false_alarm = comparable = overlap = anonymous_ms = 0
    for now, events in sorted(boundaries.items()):
        duration = now - previous
        nr, nh = len(ref_count), len(hyp_count)
        ref_ms += duration * nr
        missed += duration * max(0, nr - nh)
        false_alarm += duration * max(0, nh - nr)
        comparable += duration * min(nr, nh)
        overlap += duration if nr > 1 else 0
        anonymous_ms += duration if None in hyp_count else 0
        for h in hyp_count:
            if h is not None:
                for r in ref_count:
                    weights[h, r] += duration
        for side, label, change in events:
            active[side][label] += change
            if not active[side][label]:
                del active[side][label]
        previous = now

    correct = _max_correct_ms(weights, reference_labels)
    return Report(ref_ms, correct, missed, false_alarm, comparable - correct, overlap, anonymous_ms)
