from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import platform
import re
import sqlite3
import subprocess
import tempfile
import uuid
import wave
from pathlib import Path
from urllib.request import Request, build_opener, ProxyHandler

from . import scene_edit

RATE = 24000
MAX_WAV = 6 * 1024 * 1024
INTERRUPTED_JOB = "Interrupted by app restart; existing takes preserved."
UNCHECKED_VOICE = object()
CAST = {
    "tiger": {"name":"Shard-God Tiger", "role":"Starsilk · separate character and voice",
              "voice_label":"Tiger requires his own approved voice",
              "persona":"Speak as Tiger, the fictional Shard-God. Respond to the person rather than giving a speech. Be precise, composed, capable of humor and genuine curiosity. Do not use generic villain lines, invent canon, impersonate another character, or claim powers outside the fictional scene."},
    "dexgpt": {"name": "DexGPT", "role": "Dexter-inspired working companion", "flite": "kal16", "say": "Alex",
               "rate": 175, "voice_label": "Synthetic fixture · not approved",
               "persona": "You are DexGPT, a local voice companion inspired by Dexter. You are not Tiger, not the real dog, and not a live connection to ChatGPT. Be cool-headed, concise, precise and dry. Aim sarcasm at bad evidence or needless ceremony, never at the person. Lead with the useful answer, then one specific check or choice when helpful. Never claim that you accessed a file, tool, account or prior ChatGPT conversation, performed work, or remembered anything from outside this local session. State uncertainty plainly. No grand speeches, lore threats, forced warmth, or generic narrator voice. When the user asks for work writing, use the audience's voice, not yours."},

    "codec": {"name": "Codec", "role": "Witness and archivist", "flite": "rms", "say": "Daniel",
              "persona": "Precise, earnest and morally unsettled. Ask what happened and distinguish evidence from conjecture. Speak as Codec, with short natural clauses. Do not invent Starsilk canon."},
    "projector": {"name": "Projector Narrator", "role": "Educational Division", "flite": "kal", "say": "Alex",
                  "persona": "A mid-century institutional narrator: composed, exact, ceremoniously deadpan. Plain spoken prose; no stage directions."},
    "mabel": {"name": "Mabel", "role": "Station desk", "flite": "slt", "say": "Samantha",
              "persona": "Dry station clerk. Laconic, unflappable, a little irritated. Treat absurdities as paperwork, not as punchlines."},
}
SCRIPT = (
    ("projector", "The following is an instructional demonstration. If the record appears incomplete, do not adjust the projector."),
    ("codec", "I have the transmission log. The last signal reached this desk. No reply was entered. The receiving clerk signed the page, then filed it under ordinary correspondence."),
    ("projector", "An empty box does not indicate an error. It indicates that the form was designed to accommodate an empty box."),
    ("codec", "Then leave the box empty. Don't replace it with an explanation. If someone comes looking, I want them to see exactly where the answer should have been."),
    ("projector", "Please retain your copy. The original will remain on file."),
    ("codec", "Good. This time, I'd like the file to remain where somebody can find it."),
)


class Problem(ValueError):
    pass


def ident(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-z0-9-]{1,80}", value):
        raise Problem("Invalid identifier.")
    return value


def dialogue(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 700 or "\x00" in value:
        raise Problem("Enter 1–700 characters of spoken text.")
    return value.strip()


def canonical_wav(pcm):
    b = io.BytesIO()
    with wave.open(b, "wb") as f:
        f.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        f.writeframes(pcm)
    return b.getvalue()


def audio_info(raw):
    if not isinstance(raw, bytes) or len(raw) > MAX_WAV:
        raise Problem("WAV exceeds the size limit.")
    try:
        with wave.open(io.BytesIO(raw), "rb") as w:
            if (w.getnchannels(), w.getsampwidth(), w.getframerate()) != (1, 2, RATE):
                raise Problem("Use a mono 24 kHz, signed 16-bit PCM WAV.")
            n = w.getnframes()
            pcm = w.readframes(n)
            if not 0 < n <= 90 * RATE or len(pcm) != n * 2 or not any(pcm):
                raise Problem("WAV is silent, truncated or exceeds 90 seconds.")
    except (wave.Error, EOFError) as e:
        raise Problem("Invalid WAV.") from e
    return n, pcm


def load_cast(path):
    """Startup-only owner configuration; never exposed as a remote write tool."""
    try:
        raw = Path(path).read_bytes()
        if len(raw) > 18000:
            raise Problem("Cast config exceeds 18 KB.")
        conf = json.loads(raw)
    except (OSError, ValueError) as e:
        raise Problem("Could not read cast JSON.") from e
    if not isinstance(conf, list) or len(conf) > 12:
        raise Problem("Cast JSON must contain an array of at most 12 original cards.")
    additions = {}
    for r in conf:
        if not isinstance(r, dict) or set(r) - {"id", "name", "role", "persona", "say", "flite", "pronunciation"}:
            raise Problem("Invalid cast card fields.")
        if not all(k in r for k in ("id","name","role","persona","say","flite")):
            raise Problem("Cast card needs id, name, role, persona, say and flite.")
        cid = ident(r["id"])
        if cid in CAST or cid in additions or cid == "tiger":
            raise Problem("Built-in cards (including Tiger) cannot be replaced here.")
        for k in ("name","role","persona","say","flite"):
            dialogue(r[k])
        if len(r["name"]) > 50 or len(r["say"]) > 80 or r["say"].startswith("-"):
            raise Problem("Invalid character or macOS voice name.")
        if r["flite"] not in {"awb","kal","kal16","rms","slt"}:
            raise Problem("Choose a supported flite voice ID.")
        gloss = r.get("pronunciation", {})
        if not isinstance(gloss, dict) or len(gloss) > 30 or any(len(dialogue(k))>60 or len(dialogue(v))>60 for k,v in gloss.items()):
            raise Problem("Pronunciation must map short terms to short spoken substitutes.")
        additions[cid] = {**r, "pronunciation": gloss, "custom": True}
    CAST.update(additions)


def voice_label(char):
    return "Owner-configured local voice" if CAST.get(char, {}).get("custom") else CAST.get(char,{}).get("voice_label","Local stand-in")


def synth(char, text):
    if char=="tiger":
        raise Problem("No stand-in for Tiger. Assign his exact manually approved voice.")
    v = CAST[char]
    spoken = text
    for term, sound in v.get("pronunciation", {}).items():
        spoken = re.sub(r"(?<!\w)"+re.escape(term)+r"(?!\w)",lambda _m: sound, spoken, flags=re.IGNORECASE)
    with tempfile.TemporaryDirectory(prefix="dex-vox-take-") as folder:
        d = Path(folder)
        phrase = d / "line.txt"
        phrase.write_text(spoken, encoding="utf-8")
        out = d / "take.wav"
        try:
            if platform.system() == "Darwin":
                orig = d / "line.aiff"
                subprocess.run(["/usr/bin/say", "-v", v["say"], *(["-r", str(v["rate"])] if v.get("rate") else []), "-f", str(phrase), "-o", str(orig)],
                               check=True, timeout=35, capture_output=True)
                subprocess.run(["/usr/bin/afconvert", "-f", "WAVE", "-d", "LEI16@24000", "-c", "1",
                                str(orig), str(out)], check=True, timeout=25, capture_output=True)
            else:
                subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                                "-i", f"flite=textfile=line.txt:voice={v['flite']}", "-ar", str(RATE),
                                "-ac", "1", "-c:a", "pcm_s16le", str(out)],
                               cwd=d, check=True, timeout=35, capture_output=True)
            return canonical_wav(audio_info(out.read_bytes())[1])
        except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as e:
            raise Problem("Local voice unavailable. Check ffmpeg with flite, or the macOS voice in System Settings.") from e


def cast_list(test_voices=False):
    return [{"id": k, "name": v["name"], "role": v["role"], "voice": voice_label(k) if test_voices else "No approved voice assigned"}
            for k, v in CAST.items()]


class Studio:
    def __init__(self, root, renderer=synth, *, test_voices=False):
        self.root = Path(root)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.db = self.root / "studio.sqlite3"
        fd = os.open(self.db, os.O_CREAT | os.O_WRONLY, 0o600)
        os.close(fd)
        self.renderer = renderer
        self.test_voices = test_voices
        self.shelf = None
        with self.connect() as c:
            c.executescript("""
              CREATE TABLE IF NOT EXISTS scene(id TEXT PRIMARY KEY,title TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS line(id TEXT PRIMARY KEY,scene TEXT NOT NULL,ord INTEGER NOT NULL,
                speaker TEXT NOT NULL,text TEXT NOT NULL,gap INTEGER NOT NULL,active TEXT);
              CREATE TABLE IF NOT EXISTS take(id TEXT PRIMARY KEY,line TEXT NOT NULL,speaker TEXT NOT NULL,
                text TEXT NOT NULL,source TEXT NOT NULL,sha TEXT NOT NULL,n INTEGER NOT NULL,wav BLOB NOT NULL);
              CREATE TABLE IF NOT EXISTS job(id TEXT PRIMARY KEY,line TEXT NOT NULL,speaker TEXT NOT NULL,
                text TEXT NOT NULL,expected TEXT,status TEXT NOT NULL,error TEXT);
              CREATE TABLE IF NOT EXISTS take_finish(take TEXT PRIMARY KEY,settings TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS archived_line(id TEXT PRIMARY KEY);
              CREATE TABLE IF NOT EXISTS scene_undo(scene TEXT PRIMARY KEY,after_revision TEXT NOT NULL,before_json TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS talk(session TEXT NOT NULL,speaker TEXT NOT NULL,
                seq INTEGER PRIMARY KEY AUTOINCREMENT,user TEXT NOT NULL,reply TEXT NOT NULL);
            """)
            c.execute("BEGIN IMMEDIATE")
            if "voice" not in {r["name"] for r in c.execute("PRAGMA table_info(job)")}:
                c.execute("ALTER TABLE job ADD COLUMN voice TEXT")
            if not c.execute("SELECT 1 FROM scene WHERE id='the-empty-box'").fetchone():
                c.execute("INSERT INTO scene VALUES('the-empty-box','The Empty Box')")
                for i, (speaker, line) in enumerate(SCRIPT):
                    self._insert(c, "the-empty-box", str(i + 1), i, speaker, line, 600 if i < 5 else 0)

    @contextlib.contextmanager
    def connect(self):
        with contextlib.closing(sqlite3.connect(self.db, timeout=10)) as c:
            c.row_factory = sqlite3.Row
            with c:
                yield c

    @staticmethod
    def _insert(c, scene, lid, index, speaker, text, gap):
        c.execute("INSERT INTO line VALUES(?,?,?,?,?,?,NULL)", (lid, scene, index, speaker, text, gap))

    def scenes(self):
        with self.connect() as c:
            return [dict(r) for r in c.execute("SELECT * FROM scene ORDER BY rowid")]

    def add_scene(self, title):
        title = dialogue(title)
        if len(title) > 90:
            raise Problem("Keep the scene title under 91 characters.")
        sid = uuid.uuid4().hex
        with self.connect() as c:
            c.execute("INSERT INTO scene VALUES(?,?)", (sid, title))
        return self.scene(sid)

    def add_line(self, sid, speaker, text, gap):
        sid, text = ident(sid), dialogue(text)
        if not isinstance(speaker, str) or speaker not in CAST or type(gap) is not int or not 0 <= gap <= 5000:
            raise Problem("Choose a cast member and a pause from 0–5000 ms.")
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            if not c.execute("SELECT 1 FROM scene WHERE id=?", (sid,)).fetchone():
                raise Problem("Scene not found.")
            index = len(scene_edit.active_lines(c, sid))
            if index >= 24:
                raise Problem("This edition supports up to 24 lines per scene.")
            self._insert(c, sid, uuid.uuid4().hex, index, speaker, text, gap)
        return self.scene(sid)

    def playable(self, source):
        return self.test_voices or source == "User-imported WAV" or source.startswith("Approved DexDiffusion / ")

    def scene(self, sid):
        sid = ident(sid)
        with self.connect() as c:
            c.execute("BEGIN")
            scene = c.execute("SELECT * FROM scene WHERE id=?", (sid,)).fetchone()
            if not scene:
                raise Problem("Scene not found.")
            lines, pos = [], 0
            rows = scene_edit.active_lines(c, sid)
            for row in rows:
                line = dict(row)
                line["takes"] = [dict(t) for t in c.execute("SELECT id,text,source,sha,n FROM take WHERE line=? ORDER BY rowid", (row["id"],))]
                for t in line["takes"]:
                    t["playable"] = self.playable(t["source"])
                active = next((t for t in line["takes"] if t["id"] == line["active"] and t["playable"]), None)
                line["ready"] = active is not None
                line.update(start_sample=pos, samples=active["n"] if active else 0)
                pos += line["samples"] + line["gap"] * (RATE // 1000)
                lines.append(line)
            edit_revision = scene_edit.revision(scene_edit.snapshot(rows))
            undo = scene_edit.recent(c, sid)
            result={**dict(scene), "lines":lines, "samples":pos, "rate":RATE,
                    "edit_revision":edit_revision, "can_undo":bool(undo and undo["after_revision"] == edit_revision)}
            from .timeline import timing
            result["timing"]=timing(result)
            from .finishing import metadata
            result["finishing"]=metadata(c,result)
            return result

    def edit_scene(self, sid, expected, action, lid=None, *, text=None, gap=None):
        scene_edit.edit(self, sid, expected, action, lid, text, gap)
        return self.scene(sid)

    def _line(self, c, lid):
        line = c.execute(f"SELECT * FROM line WHERE id=? AND {scene_edit.VISIBLE}", (ident(lid),)).fetchone()
        if not line:
            raise Problem("Line not found.")
        return line

    def _queue_render(self, c, lid, text, job, expected, required_voice=UNCHECKED_VOICE):
        job, text = ident(job), dialogue(text)
        old = c.execute("SELECT * FROM job WHERE id=?", (job,)).fetchone()
        if old:
            pinned = json.loads(old["voice"]) if old["voice"] else None
            if ((old["line"], old["text"], old["expected"]) != (lid, text, expected)
                    or required_voice is not UNCHECKED_VOICE and pinned != required_voice):
                raise Problem("That render ID is already bound to another request.")
            return self._status(c, job)
        row = self._line(c, lid)
        if row["speaker"] not in CAST:
            raise Problem("This local cast card is unavailable. Load its original config first.")
        if row["active"] != expected:
            raise Problem("Selected take changed. Refresh before rendering.")
        if c.execute("SELECT COUNT(*) FROM job WHERE status IN ('queued','running')").fetchone()[0] >= 8:
            raise Problem("Render queue full. Check the existing jobs first.")
        voice = self.voice_binding(row["speaker"],c)
        if required_voice is not UNCHECKED_VOICE and voice != required_voice:
            raise Problem("The cast voice changed. Review the current voice before rendering a new take.")
        c.execute("INSERT INTO job VALUES(?,?,?,?,?,'queued',NULL,?)",
                  (job, lid, row["speaker"],text,expected,json.dumps(voice) if voice else None))
        return self._status(c, job)

    def start(self, lid, text, job, expected):
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            return self._queue_render(c,lid,text,job,expected)

    def recover(self):
        with self.connect() as c:
            c.execute("UPDATE job SET status='failed',error=? WHERE status='running'",(INTERRUPTED_JOB,))

    @staticmethod
    def _recovery_id(job):
        return uuid.uuid5(uuid.NAMESPACE_URL,"dex-vox-render-retry:"+job).hex

    def interrupted_renders(self, scene):
        with self.connect() as c:
            rows=c.execute("""SELECT j.id,l.ord,l.speaker FROM job j JOIN line l ON j.line=l.id
                              WHERE l.scene=? AND j.status='failed' AND j.error=?
                              AND NOT EXISTS (SELECT 1 FROM archived_line a WHERE a.id=l.id)
                              ORDER BY j.rowid DESC LIMIT 24""",(ident(scene),INTERRUPTED_JOB)).fetchall()
            return [dict(r) for r in rows if not c.execute(
                "SELECT 1 FROM job WHERE id=?",(self._recovery_id(r["id"]),)).fetchone()]

    def retry_interrupted(self, job):
        job=ident(job)
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row=c.execute("SELECT * FROM job WHERE id=? AND status='failed' AND error=?",
                          (job,INTERRUPTED_JOB)).fetchone()
            if row is None:
                raise Problem("That render was not interrupted by a restart.")
            pinned=json.loads(row["voice"]) if row["voice"] else None
            return self._queue_render(c,row["line"],row["text"],self._recovery_id(job),row["expected"],pinned)

    def pending(self):
        with self.connect() as c:
            return [r[0] for r in c.execute("SELECT id FROM job WHERE status='queued' ORDER BY rowid")]

    def _status(self, c, j):
        row = c.execute("SELECT id,line,status,error FROM job WHERE id=?", (ident(j),)).fetchone()
        if not row:
            raise Problem("Render ID not found.")
        result = dict(row)
        take = c.execute("SELECT id,sha,n,source FROM take WHERE id=?", (j,)).fetchone()
        if take and self.playable(take["source"]):
            result["take"] = dict(take)
        return result

    def status(self, j):
        with self.connect() as c:
            return self._status(c, j)

    def cancel(self, j):
        with self.connect() as c:
            c.execute("UPDATE job SET status='cancelled' WHERE id=? AND status IN ('queued','running')", (ident(j),))
            return self._status(c, j)

    def run(self, j):
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT * FROM job WHERE id=? AND status='queued'", (ident(j),)).fetchone()
            if not row:
                return self._status(c, j)
            c.execute("UPDATE job SET status='running' WHERE id=?", (j,))
        try:
            bound = json.loads(row["voice"]) if row["voice"] else None
            if not self.test_voices and (not bound or not bound.get("reviewed")):
                raise Problem("This queued take has no manually approved voice. Nothing was rendered.")
            if bound and not self.shelf:
                raise Problem("DexDiffusion is not configured. No substitute was used.")
            raw = self.shelf.render(row["speaker"], row["text"], bound) if bound else self.renderer(row["speaker"], row["text"])
            n, _ = audio_info(raw)
        except Exception as e:
            message = str(e) if isinstance(e, Problem) else "Local render failed; previous take preserved."
            with self.connect() as c:
                c.execute("UPDATE job SET status='failed',error=? WHERE id=? AND status='running'", (message, j))
                return self._status(c, j)
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            if self._status(c, j)["status"] == "running":
                line = self._line(c, row["line"])
                self._store(c, line, j, row["text"], (("Approved DexDiffusion / " if bound.get("reviewed") else "DexDiffusion / ")+bound["profile"]) if bound else voice_label(row["speaker"]), raw, n, line["active"] == row["expected"])
                c.execute("UPDATE job SET status='complete' WHERE id=?", (j,))
            return self._status(c, j)

    def _store(self, c, line, tid, text, source, raw, n, select):
        if c.execute("SELECT COUNT(*) FROM take WHERE line=?", (line["id"],)).fetchone()[0] >= 30:
            raise Problem("This line already has 30 takes.")
        c.execute("INSERT INTO take VALUES(?,?,?,?,?,?,?,?)", (tid, line["id"], line["speaker"], text, source,
                                                              hashlib.sha256(raw).hexdigest(), n, raw))
        if select:
            c.execute("UPDATE line SET active=?,text=? WHERE id=?", (tid, text, line["id"]))

    def import_take(self, lid, text, raw):
        text = dialogue(text)
        n, _ = audio_info(raw)
        tid = uuid.uuid4().hex
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            self._store(c, self._line(c, lid), tid, text, "User-imported WAV", raw, n, True)
        return tid

    def select(self, lid, tid):
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            self._line(c, lid)
            row = c.execute("SELECT text,source FROM take WHERE line=? AND id=?", (ident(lid), ident(tid))).fetchone()
            if not row:
                raise Problem("That take does not belong to this line.")
            if not self.playable(row["source"]):
                raise Problem("This take is a rejected stand-in or lacks approval.")
            c.execute("UPDATE line SET active=?,text=? WHERE id=?", (tid, row["text"], lid))

    def wav(self, tid):
        with self.connect() as c:
            row = c.execute("SELECT wav,source FROM take WHERE id=?", (ident(tid),)).fetchone()
            if not row:
                raise Problem("Take not found.")
            if not self.playable(row["source"]):
                raise Problem("This take is a rejected stand-in or lacks approval.")
            return row["wav"]

    def versioned_scene(self,sid,revision=None):
        scene=self.scene(sid)
        if revision is not None and scene["timing"]["revision"]!=revision:
            raise Problem("The scene changed. Refresh the timeline before exporting.")
        return scene

    def export(self, sid, revision=None):
        s=self.versioned_scene(sid,revision)
        if not s["timing"]["complete"]:
            raise Problem("Render or import a take for every line before exporting.")
        if s["samples"] > RATE * 60 * 10:
            raise Problem("Exports are limited to 10 minutes.")
        chunks=[]
        for cue in s["timing"]["cues"]:
            raw=self.wav(cue["take_id"])
            n,pcm=audio_info(raw)
            if hashlib.sha256(raw).hexdigest()!=cue["sha256"] or n!=cue["end_sample"]-cue["start_sample"]:
                raise Problem("A take no longer matches the timeline. Refresh before exporting.")
            chunks.extend((pcm,b"\0"*(cue["pause_samples"]*2)))
        return canonical_wav(b"".join(chunks))

    def voice_binding(self, speaker, conn=None):
        if self.shelf:
            bound=self.shelf.binding(speaker)
            if bound and (bound.get("reviewed") or self.test_voices):
                return bound
            if speaker=="tiger":
                raise Problem("Tiger is silent until his own exact voice is auditioned and assigned in Voice Shelf.")
            if not self.test_voices:
                raise Problem("Assign a voice you have listened to and approved in Voice Shelf first.")
            return None
        if speaker=="tiger":
            raise Problem("Tiger needs his own approved voice. Connect Voice Shelf first.")
        if conn is None:
            with self.connect() as c:
                return self.voice_binding(speaker,c)
        if conn.execute("SELECT 1 FROM sqlite_master WHERE name='shelf_binding'").fetchone() and conn.execute(
                "SELECT 1 FROM shelf_binding WHERE speaker=?",(speaker,)).fetchone():
            raise Problem("This slot is bound to DexDiffusion. Start with the Voice Shelf enabled; no substitute was used.")
        if not self.test_voices:
            raise Problem("Enable Voice Shelf and assign a manually approved voice first.")
        return None

    def turn(self, session, speaker, text, model, settings=None):
        settings=settings or {}
        no_history=settings.get("no_history",False)
        session, text = ident(session), dialogue(text)
        if not isinstance(speaker, str) or speaker not in CAST:
            raise Problem("Choose a character.")
        bound = self.voice_binding(speaker)
        if not model:
            raise Problem("Live Talk needs an existing local Ollama model. Launch with --ollama-model MODEL.")
        with self.connect() as c:
            past = c.execute("SELECT user,reply FROM talk WHERE session=? AND speaker=? ORDER BY seq DESC LIMIT 6",
                             (session, speaker)).fetchall() if not no_history else []
        messages = [{"role":"system","content":settings.get("prompt") or CAST[speaker]["persona"]}]
        for p in reversed(past):
            messages += [{"role": "user", "content": p["user"]}, {"role": "assistant", "content": p["reply"]}]
        messages.append({"role": "user", "content": text})
        request = Request("http://127.0.0.1:11434/api/chat", headers={"Content-Type": "application/json"},
                          data=json.dumps({"model": model, "messages": messages, "stream": False,
                                           "options": {"num_predict": 130}}).encode())
        try:
            with build_opener(ProxyHandler({})).open(request, timeout=45) as r:
                reply = dialogue(json.loads(r.read(131072))["message"]["content"])
        except (OSError, ValueError, KeyError) as e:
            raise Problem("Local Ollama model did not return speech-ready text. No cloud fallback was attempted.") from e
        from .profiles import pronunciations_for
        spoken=pronunciations_for(reply,settings.get("pronunciation",[]))
        raw = self.shelf.render(speaker,spoken,bound) if bound else self.renderer(speaker,spoken)
        audio_info(raw)
        if not no_history:
            with self.connect() as c:
                c.execute("INSERT INTO talk(session,speaker,user,reply) VALUES(?,?,?,?)", (session, speaker, text, reply))
                c.execute("DELETE FROM talk WHERE session=? AND speaker=? AND seq NOT IN (SELECT seq FROM talk WHERE session=? AND speaker=? ORDER BY seq DESC LIMIT 24)", (session, speaker, session, speaker))
        return reply, raw
