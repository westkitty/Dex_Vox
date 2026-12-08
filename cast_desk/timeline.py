"""Sample-domain production timeline and exact-take caption exports."""
import hashlib
from html import escape
import json

def timing(scene):
    rows=[]
    for line in scene["lines"]:
        take=next((t for t in line["takes"] if t["id"]==line["active"] and t["playable"]),None)
        start=line["start_sample"]
        duration=line["samples"]
        rows.append({
            "line_id":line["id"],"speaker":line["speaker"],
            "take_id":take["id"] if take else None,
            "sha256":take["sha"] if take else None,
            "caption":take["text"] if take else None,
            "start_sample":start,"end_sample":start+duration,
            "pause_samples":line["gap"]*(scene["rate"]//1000),
        })
    result={
        "version":1,"scene_id":scene["id"],"title":scene["title"],"sample_rate":scene["rate"],
        "total_samples":scene["samples"],"complete":bool(rows) and all(r["take_id"] for r in rows),
        "cues":rows,
    }
    payload=json.dumps(result,ensure_ascii=True,sort_keys=True,separators=(",",":")).encode()
    result["revision"]=hashlib.sha256(payload).hexdigest()
    return result

def _stamp(ms, delimiter):
    sec,fr=divmod(ms,1000)
    minute,sec=divmod(sec,60)
    hr,minute=divmod(minute,60)
    return f"{hr:02d}:{minute:02d}:{sec:02d}{delimiter}{fr:03d}"

def captions(timing_value,kind):
    from .studio import Problem
    if not timing_value["complete"]:
        raise Problem("Select a playable take for every line before exporting captions.")
    if kind=="json":
        return (json.dumps(timing_value,ensure_ascii=False,indent=2)+"\n").encode("utf-8")
    if kind not in {"srt","vtt"}:
        raise Problem("Choose JSON timing, SRT or WebVTT.")
    vtt=kind=="vtt"
    delim="." if vtt else ","
    lines=["WEBVTT",""] if vtt else []
    rate=timing_value["sample_rate"]
    to_ms=lambda sample:(sample*1000+rate//2)//rate
    for i,r in enumerate(timing_value["cues"],1):
        a,b=map(to_ms,(r["start_sample"],r["end_sample"]))
        if b<=a:
            raise Problem("A take is too short for millisecond captions. Export exact JSON timing instead.")
        start,end=_stamp(a,delim),_stamp(b,delim)
        # Caption text remains literal, including markup-like user text.
        label=escape(" ".join(r["caption"].split()),quote=False)
        lines.extend([str(i),f"{start} --> {end}",label,""])
    return ("\n".join(lines)+"\n").encode("utf-8")
