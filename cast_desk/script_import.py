"""Versioned script preflight and atomic, idempotent scene creation."""
import hashlib
import hmac
import json
import uuid
from .studio import CAST, RATE, Problem, dialogue, ident

def preview(script):
    if (not isinstance(script,dict) or set(script)!={"version","title","lines"}
            or type(script["version"]) is not int or script["version"]!=1):
        raise Problem("Use a version 1 script with title and lines.")
    title=dialogue(script["title"])
    if len(title)>90:
        raise Problem("Keep the scene title under 91 characters.")
    lines=script["lines"]
    if not isinstance(lines,list) or not 1<=len(lines)<=24:
        raise Problem("Import between 1 and 24 lines per scene.")
    rows=[]
    for number,row in enumerate(lines,1):
        if not isinstance(row,dict) or set(row)!={"speaker","text","gap_ms"}:
            raise Problem(f"Line {number}: supply speaker, text and gap_ms.")
        speaker,gap=row["speaker"],row["gap_ms"]
        if not isinstance(speaker,str) or speaker not in CAST:
            raise Problem(f"Line {number}: unknown cast ID.")
        if type(gap) is not int or not 0<=gap<=5000:
            raise Problem(f"Line {number}: pause must be 0–5000 whole milliseconds.")
        try:
            text=dialogue(row["text"])
        except Problem as error:
            raise Problem(f"Line {number}: {error}") from error
        rows.append({"speaker":speaker,"text":text,"gap_ms":gap})
    canonical={"version":1,"title":title,"lines":rows}
    code=hashlib.sha256(json.dumps(canonical,sort_keys=True,ensure_ascii=True,
                                   separators=(",",":")).encode()).hexdigest()
    return {"script":canonical,"digest":code,
            "pause_samples":sum(r["gap_ms"] for r in rows)*(RATE//1000)}

def create(studio,script,digest,operation):
    operation=ident(operation)
    result=preview(script)
    if not isinstance(digest,str) or len(digest)!=64 or not digest.isascii() or not hmac.compare_digest(digest,result["digest"]):
        raise Problem("Script changed after preview. Preview it again before importing.")
    data=result["script"]
    with studio.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        c.execute("""CREATE TABLE IF NOT EXISTS script_import(
            operation TEXT PRIMARY KEY, digest TEXT NOT NULL, scene TEXT NOT NULL)""")
        existing=c.execute("SELECT digest,scene FROM script_import WHERE operation=?",(operation,)).fetchone()
        if existing:
            if existing["digest"]!=digest:
                raise Problem("That import ID belongs to another script. Preview the new script.")
            return {"id":existing["scene"],"replayed":True}
        sid=uuid.uuid4().hex
        c.execute("INSERT INTO scene VALUES(?,?)",(sid,data["title"]))
        for order,row in enumerate(data["lines"]):
            studio._insert(c,sid,uuid.uuid4().hex,order,row["speaker"],row["text"],row["gap_ms"])
        c.execute("INSERT INTO script_import VALUES(?,?,?)",(operation,digest,sid))
        return {"id":sid,"replayed":False}
