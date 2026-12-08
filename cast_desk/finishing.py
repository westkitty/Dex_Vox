"""Nondestructive finishing of selected takes and a separate timed WAV."""
from array import array
import hashlib
import json
import sys

from .studio import Problem, RATE, audio_info, canonical_wav, ident

KEYS = ("trim_start", "trim_end", "fade_in", "fade_out")
PEAK_TARGET = 29203  # conservative -1 dBFS sample peak; not ITU loudness or true peak
MAX_SAMPLES = 4 * 60 * RATE


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def settings(raw, n):
    if raw is None:
        return None
    if not isinstance(raw, dict) or set(raw) != set(KEYS):
        raise Problem("Finishing requires four sample counts.")
    if any(type(raw[k]) is not int or not 0 <= raw[k] < n for k in KEYS):
        raise Problem("Trim and fade counts must fit the selected take.")
    kept = n - raw["trim_start"] - raw["trim_end"]
    if kept < 1 or raw["fade_in"] + raw["fade_out"] >= kept:
        raise Problem("Keep at least one unfaded sample.")
    return {k:raw[k] for k in KEYS} if any(raw.values()) else None


def record(c, tid):
    row = c.execute("SELECT settings FROM take_finish WHERE take=?", (tid,)).fetchone()
    return json.loads(row["settings"]) if row else None


def metadata(c, scene):
    edits = {}
    for cue in scene["timing"]["cues"]:
        if cue["take_id"]:
            spec = record(c, cue["take_id"])
            if spec:
                edits[cue["line_id"]] = spec
    value = {"source_revision":scene["timing"]["revision"], "settings":edits}
    return {**value, "revision":digest(value)}


def save_finish(studio, line_id, take_id, expected, changes):
    take_id = ident(take_id)
    with studio.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        line = studio._line(c, line_id)
        if line["active"] != take_id or record(c, take_id) != expected:
            raise Problem("Take or finishing changed. Refresh before saving.")
        take = c.execute("SELECT n,source FROM take WHERE id=? AND line=?", (take_id,line["id"])).fetchone()
        if not take or not studio.playable(take["source"]):
            raise Problem("Finishing requires a playable selected take.")
        proposal = settings(changes, take["n"])
        if proposal is None:
            c.execute("DELETE FROM take_finish WHERE take=?", (take_id,))
        else:
            c.execute("INSERT OR REPLACE INTO take_finish VALUES(?,?)",(take_id,json.dumps(proposal)))
    return studio.scene(line["scene"])


def scaled(value, numerator, denominator):
    unit = (abs(value) * numerator + denominator // 2) // denominator
    return unit if value >= 0 else -unit


def apply(pcm, spec):
    values = array("h")
    values.frombytes(pcm)
    if sys.byteorder != "little":
        values.byteswap()
    edit = settings(spec,len(values))
    if edit is None:
        return values
    start, end, fi, fo = (edit[k] for k in KEYS)
    if end:
        del values[-end:]
    if start:
        del values[:start]
    for i in range(fi):
        values[i] = scaled(values[i], i, fi)
    for i in range(fo):
        j = len(values)-1-i
        values[j] = scaled(values[j], i, fo)
    return values


def scene_finish(studio, sid, revision, normalize):
    view = studio.scene(sid)
    metadata = view["finishing"]
    if not revision or metadata["revision"] != revision:
        raise Problem("Finishing or selected takes changed. Refresh before exporting.")
    timing = view["timing"]
    if not timing["complete"]:
        raise Problem("Select every take before exporting a finished scene.")
    if timing["total_samples"] > MAX_SAMPLES:
        raise Problem("Finished scenes are limited to four minutes.")
    pos, cues = 0, []
    mix = array("h")
    for cue in timing["cues"]:
        wav = studio.wav(cue["take_id"])
        n, pcm = audio_info(wav)
        if hashlib.sha256(wav).hexdigest() != cue["sha256"] or n != cue["end_sample"]-cue["start_sample"]:
            raise Problem("A take no longer matches the timeline.")
        spec = metadata["settings"].get(cue["line_id"])
        values = apply(pcm,spec)
        end = pos+len(values)
        cues.append({**cue, "start_sample":pos, "end_sample":end, "source_samples":n, "finish":spec})
        mix.extend(values)
        mix.frombytes(bytes(cue["pause_samples"]*2))
        pos = end + cue["pause_samples"]
    peak = max((abs(i) for i in mix),default=0)
    gain_n, gain_d = (min(PEAK_TARGET,8*peak),peak) if normalize and peak else (1,1)
    if (gain_n,gain_d)!=(1,1):
        mix = array("h",(scaled(i,gain_n,gain_d) for i in mix))
    sample_peak = max((abs(i) for i in mix),default=0)
    if sys.byteorder != "little":
        mix.byteswap()
    rendered = canonical_wav(mix.tobytes())
    proof={**timing,"source_revision":timing["revision"],"cues":cues,
           "total_samples":pos,"finish_metadata_revision":revision,"sample_peak":sample_peak,
           "normalize":normalize,"gain_numerator":gain_n,"gain_denominator":gain_d,
           "wav_sha256":hashlib.sha256(rendered).hexdigest()}
    del proof["revision"]
    proof["revision"]=digest(proof)
    return proof,rendered
