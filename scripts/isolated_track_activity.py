"""Offline anonymous channel activity for two already-isolated PCM WAVs.

This is not speech detection, voice identification, or single-mic diarization.
Someone who knows the source must verify the shared capture clock, aligned
start, frame count, isolation, and each participant's present consent. Equal
length WAVs alone cannot prove synchronization. The report contains only
relative time ranges; cancellation discards the whole in-progress report.

Manifest version 1 fields:
  "isolated_tracks": true, "clock_verified": true, "consent": {"P1": true, "P2": true}
  "tracks": exactly two objects, with slots "S1" and "S2" in that order.
Each track has exactly slot, file (WAV basename beside the manifest), sha256
(entire WAV lowercase SHA-256), clock_id (same opaque label), start_sample
(the same integer sample offset), and sample_count (same total PCM samples).
Run via python3 -B -m scripts.isolated_track_activity with --manifest,
--manifest-sha256 and --participants-opted-in. Use sha256sum or shasum -a 256
on the manifest itself and each complete WAV. No audio or report files are
written. Cancel before publication to discard; a report already shown cannot
be retracted. Correlation flags some possible bleed but cannot rule it out.
"""

import argparse
from array import array
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
from threading import Lock
from time import monotonic
import wave

from cast_desk.diarization_lab import ConsentRequired, EvaluationGate, Segment


_RATE = 16000
_WINDOW = 320
_MAX_SAMPLES = 300 * _RATE
_MAX_SEGMENTS = 2048  # Compatible with the existing annotation scorer.
_MAX_MANIFEST = 8192
_MAX_WAV = 2 * _MAX_SAMPLES + 64 * 1024
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_CLOCK = re.compile(r"[A-Za-z0-9_-]{1,64}\Z")
_HINT = "Detected isolated-channel audio activity, not speech or speaker identity. Shared clock is owner-attested."
_ACTIVE_RMS, _WEAK_RMS = 512, 128
# Small lags cover some bleed (including polarity reversals); not all echoes.
_LAGS = (0, -4, 4, -8, 8, -16, 16, -24, 24, -32, 32)


class ActivityError(ValueError):
    """Invalid or changed private input. No raw diagnostics are emitted by the CLI."""


@dataclass(frozen=True)
class ActivityReport:
    duration_ms: int
    segments: tuple[Segment, ...]
    overlap_ms: int
    unknown_ms: int

    def wire(self):
        return {"version":1,"kind":"isolated-channel-activity","meaning":_HINT,
                "duration_ms":self.duration_ms,"overlap_ms":self.overlap_ms,"unknown_ms":self.unknown_ms,
                "segments":[{"start_ms":s.start_ms,"end_ms":s.end_ms,"channel":s.speaker} for s in self.segments]}


def _identity(info):
    if not stat.S_ISREG(info.st_mode):
        raise ActivityError("Use exact regular local files, not links or devices.")
    return info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns,info.st_ctime_ns


@dataclass(frozen=True, repr=False)
class _Pin:
    path: Path
    reader: object
    identity: tuple

    def check(self):
        try:
            if _identity(os.fstat(self.reader.fileno()))!=self.identity or _identity(self.path.lstat())!=self.identity:
                raise ActivityError("A pinned input changed. Nothing was released.")
        except OSError:
            raise ActivityError("A pinned input changed. Nothing was released.") from None


@contextmanager
def _open_pinned(path, expected, maximum, check):
    if type(expected) is not str or not _DIGEST.fullmatch(expected):
        raise ActivityError("Use an exact lowercase SHA-256 for each input.")
    check()
    try:
        if path!=path.resolve(strict=True):
            raise ActivityError("Use exact regular local files, not links or devices.")
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,"rb") as reader:
            identity=_identity(os.fstat(reader.fileno()))
            if not 0<identity[2]<=maximum:
                raise ActivityError("A pinned input exceeded its size bound.")
            pin=_Pin(path,reader,identity)
            pin.check()
            digest=hashlib.sha256()
            remaining=identity[2]
            while remaining:
                check()
                part=reader.read(min(remaining,64*1024))
                if not part:
                    raise ActivityError("A pinned input was truncated.")
                digest.update(part)
                remaining-=len(part)
            pin.check()
            if digest.hexdigest()!=expected:
                raise ActivityError("An input does not match its SHA-256 pin.")
            reader.seek(0)
            check()
            yield pin
    except OSError:
        raise ActivityError("Could not read an exact private local input.") from None


def _unique(pairs):
    result={}
    for key,value in pairs:
        if key in result:
            raise ActivityError("The manifest repeats a field.")
        result[key]=value
    return result


def _parse_manifest(raw):
    try:
        data=json.loads(raw,object_pairs_hook=_unique)
    except (UnicodeError,ValueError,RecursionError):
        raise ActivityError("Use a valid, complete version 1 JSON manifest.") from None
    if (type(data) is not dict or set(data)!={"version","isolated_tracks","clock_verified","consent","tracks"}
            or type(data["version"]) is not int or data["version"]!=1
            or data["isolated_tracks"] is not True or data["clock_verified"] is not True):
        raise ActivityError("Explicitly attest isolation and a known shared clock in a version 1 manifest.")
    return data


def _tracks(data):
    rows=data["tracks"]
    if type(rows) is not list or len(rows)!=2:
        raise ActivityError("Declare exactly two isolated tracks.")
    for slot,row in zip(("S1","S2"),rows):
        if (type(row) is not dict or set(row)!={"slot","file","sha256","clock_id","start_sample","sample_count"}
                or row["slot"]!=slot or type(row["file"]) is not str or not 0<len(row["file"])<=255
                or any(ch in row["file"] for ch in ("/","\\","\0")) or not row["file"].lower().endswith(".wav")
                or type(row["sha256"]) is not str or not _DIGEST.fullmatch(row["sha256"])
                or type(row["clock_id"]) is not str or not _CLOCK.fullmatch(row["clock_id"])
                or type(row["start_sample"]) is not int or not 0<=row["start_sample"]<2**53
                or type(row["sample_count"]) is not int or not _WINDOW<=row["sample_count"]<=_MAX_SAMPLES
                or row["start_sample"]+row["sample_count"]>=2**53):
            raise ActivityError("Declare two safe WAV basenames, opaque clock IDs and valid sample bounds.")
    if any(rows[0][name]!=rows[1][name] for name in ("clock_id","start_sample","sample_count")):
        raise ActivityError("The two tracks need the same known clock, start and sample count.")
    return rows


def _as_pcm(reader,count):
    raw=reader.readframes(count)
    if len(raw)!=count*2:
        raise ActivityError("The declared PCM audio is truncated.")
    samples=array("h")
    samples.frombytes(raw)
    if sys.byteorder=="big":
        samples.byteswap()
    return samples


def _variance(values):
    return len(values)*sum(v*v for v in values)-sum(values)**2


def _related(a,b):
    n=len(a)
    for lag in _LAGS:
        x,y=(a[lag:],b[:n-lag]) if lag>=0 else (a[:n+lag],b[-lag:])
        if len(x)<_WINDOW//2:
            continue
        vx,vy=_variance(x),_variance(y)
        if vx<=0 or vy<=0:
            continue
        covariance=len(x)*sum(left*right for left,right in zip(x,y))-sum(x)*sum(y)
        if 100*covariance*covariance>=81*vx*vy:  # Absolute correlation at least .90.
            return True
    return False


def _window_labels(a,b):
    window_squared=len(a)**2
    va,vb=_variance(a),_variance(b)
    labels=set()
    if va>=window_squared*_ACTIVE_RMS**2:
        labels.add("S1")
    if vb>=window_squared*_ACTIVE_RMS**2:
        labels.add("S2")
    if labels and min(va,vb)>=window_squared*_WEAK_RMS**2 and _related(a,b):
        return {None}  # Conservative: do not call the stronger channel a proved person.
    return labels


def _scan_channels(readers,total,check):
    active={}
    segments=[]
    unknown=overlap=sample=0
    def commit(label,start,end):
        if start<end:
            if len(segments)>=_MAX_SEGMENTS:
                raise ActivityError("This audio is too fragmented for one bounded report.")
            segments.append(Segment(start,end,label))
    while sample<total:
        check()
        count=min(_WINDOW,total-sample)
        start,end=sample*1000//_RATE,(sample+count)*1000//_RATE
        labels=_window_labels(*(_as_pcm(reader,count) for reader in readers))
        sample+=count
        if end==start:
            continue
        unknown+=(end-start) if None in labels else 0
        overlap+=(end-start) if labels=={"S1","S2"} else 0
        for label in active.keys()-labels:
            commit(label,active.pop(label),start)
        for label in labels-active.keys():
            active[label]=start
    duration=total*1000//_RATE
    for label,start in active.items():
        commit(label,start,duration)
    return ActivityReport(duration,tuple(sorted(segments,key=lambda row:(row.start_ms,row.end_ms,row.speaker or ""))),
                          overlap,unknown)


class ActivityAnalyzer:
    """One run only. Revoke on withdrawal or participant changes; nothing is persisted."""

    def __init__(self, *, clock=monotonic):
        self._gate=EvaluationGate(2,clock=clock)
        self._run_lock=Lock()
        self._used=False
        self._revoked=False

    def revoke(self):
        self._revoked=True
        self._gate.revoke()

    def _not_revoked(self):
        if self._revoked:
            raise ConsentRequired("Activity review was revoked; discard the report.")

    def run(self, manifest, manifest_sha256, *, confirmed=False):
        if confirmed is not True:
            raise ConsentRequired("Confirm each participant's current opt-in before analysis.")
        with self._run_lock:
            self._not_revoked()
            if self._used:
                raise ConsentRequired("Use a fresh confirmed manifest for a new activity review.")
            self._used=True
        try:
            source=Path(os.path.abspath(manifest))
            with ExitStack() as stack:
                pin=stack.enter_context(_open_pinned(source,manifest_sha256,_MAX_MANIFEST,self._not_revoked))
                data=_parse_manifest(pin.reader.read(_MAX_MANIFEST+1))
                permit=self._gate.authorize(enabled=True,decisions=data["consent"])
                rows=_tracks(data)
                def guard():
                    self._not_revoked()
                    self._gate._admit(permit)  # Reuse the same time-bounded private episode permit.
                    pin.check()
                inputs=[stack.enter_context(_open_pinned(source.parent/row["file"],row["sha256"],_MAX_WAV,guard))
                        for row in rows]
                if inputs[0].identity[:2]==inputs[1].identity[:2]:
                    raise ActivityError("Declare two independent WAV files, not copies of the same file reference.")
                try:
                    readers=[stack.enter_context(wave.open(item.reader,"rb")) for item in inputs]
                    total=rows[0]["sample_count"]
                    if any((w.getnchannels(),w.getsampwidth(),w.getframerate(),w.getnframes(),w.getcomptype())
                           !=(1,2,_RATE,total,"NONE") for w in readers):
                        raise ActivityError("Use equal, declared 16 kHz mono PCM16 WAVs.")
                    report=_scan_channels(readers,total,guard)
                except (wave.Error,EOFError):
                    raise ActivityError("Use complete, valid PCM WAVs.") from None
                for item in inputs:
                    item.check()
                guard()
                return report
        finally:
            self.revoke()


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__,formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--manifest",required=True,type=Path)
    parser.add_argument("--manifest-sha256",required=True)
    parser.add_argument("--participants-opted-in",action="store_true")
    args=parser.parse_args(argv)
    try:
        report=ActivityAnalyzer().run(args.manifest,args.manifest_sha256,confirmed=args.participants_opted_in)
        encoded=json.dumps(report.wire(),separators=(",",":"))
    except KeyboardInterrupt:
        print("Discarded; no activity report was released.",file=sys.stderr)
        return 130
    except (ActivityError,ConsentRequired) as exc:
        print(str(exc),file=sys.stderr)
        return 2
    print(encoded)
    return 0


if __name__=="__main__":
    raise SystemExit(main())
