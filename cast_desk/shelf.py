"""Opt-in DexDiffusion connection, on the same Mac and only via loopback."""
import hashlib
import json
import re
import time
from urllib.error import HTTPError
from urllib.request import Request, ProxyHandler, HTTPRedirectHandler, build_opener
from .profiles import pronunciations_for
from .studio import Problem, dialogue, audio_info, CAST

AUDITED = "a1a865ef9273823116fef3ab6a8037a9f634e4af"
OLD = "6c89afb5cee30a27c68e6847db934284c8a37296"
SAFE = re.compile(r"[A-Za-z0-9_-]{1,100}\Z")
SHA = re.compile(r"[a-f0-9]{64}\Z")
KEYS = set("age gender_presentation accent linguistic_style register timbre resonance texture breathiness personality language".split())
REHEARSAL_WAV_LIMIT = 4 * 1024 * 1024


def key(value):
    if not isinstance(value, str) or not SAFE.fullmatch(value):
        raise Problem("Invalid DexDiffusion identifier.")
    return value


class VoiceServiceUnavailable(Problem):
    """The configured voice service did not return a usable response."""


class VoiceBindingStale(Problem):
    """Audited shelf responded, but the assigned voice no longer matches readiness."""


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class Shelf:
    def __init__(self, studio, port, revisions=(AUDITED, OLD), request=None):
        if not 1 <= port <= 65535:
            raise Problem("Invalid DexDiffusion port.")
        self.base, self.s, self.revisions = f"http://127.0.0.1:{port}", studio, revisions
        self.api = request or self.request
        with self.s.connect() as c:
            c.executescript("""CREATE TABLE IF NOT EXISTS shelf_binding(speaker TEXT PRIMARY KEY, profile TEXT, fingerprint TEXT, engine TEXT);
                CREATE TABLE IF NOT EXISTS shelf_ops(id TEXT PRIMARY KEY, body TEXT, state TEXT, receipt TEXT);
                CREATE TABLE IF NOT EXISTS shelf_audio(id TEXT PRIMARY KEY, wav BLOB);""")
            if "reviewed" not in {r["name"] for r in c.execute("PRAGMA table_info(shelf_binding)")}:
                c.execute("ALTER TABLE shelf_binding ADD COLUMN reviewed INTEGER NOT NULL DEFAULT 0")

    def request(self, path, body=None, *, binary=False):
        cap = 6_291_456 if binary else 4_194_304
        req = Request(self.base+path, data=None if body is None else json.dumps(body).encode(),
                      headers={"Content-Type": "application/json"} if body is not None else {})
        try:
            with build_opener(ProxyHandler({}), NoRedirect()).open(req, timeout=12) as r:
                b = r.read(cap + 1)
            if len(b) > cap:
                raise Problem("DexDiffusion response exceeded the local size limit.")
            return b if binary else json.loads(b)
        except HTTPError as e:
            raise Problem("DexDiffusion rejected the request (HTTP "+str(e.code)+").") from e
        except (OSError, ValueError) as e:
            raise VoiceServiceUnavailable("DexDiffusion is unavailable on this computer.") from e

    def verify(self):
        v = self.api("/api/version")
        h = v.get("gitHead","")
        if (v.get("name") != "Image_Gen Operator Console" or not str(v.get("cwd","")).endswith("/operator-console")
                or not re.fullmatch(r"[a-f0-9]{7,40}",h) or sum(r.startswith(h) for r in self.revisions) != 1):
            raise Problem("DexDiffusion revision is not audited; no voice operation attempted.")

    def brief(self, p):
        if not isinstance(p,dict):
            raise Problem("Voice profile not found.")
        pid = key(p.get("id"))
        e = p.get("preferred_engine")
        fingerprint = p.get("fingerprint")
        playable = (isinstance(e, str) and SAFE.fullmatch(e) and isinstance(fingerprint,str)
                    and re.fullmatch(r"[a-f0-9]{16}",fingerprint)
                    and p.get("validation",{}).get("engines",{}).get(e,{}).get("ok") is True)
        return {"id":pid,"name":str(p.get("name",""))[:80],"type":p.get("type"),"engine":e,
                "approval":p.get("approval",{}).get("state","not reviewed"),"locked":p.get("locked") is True,
                "ready":bool(playable and p.get("readiness",{}).get("ready") is True),
                "fingerprint":fingerprint if playable else None}

    def library(self):
        self.verify()
        p = self.api("/api/voice/profiles").get("profiles")
        if not isinstance(p,list) or len(p)>1000:
            raise Problem("Unexpected DexDiffusion profile listing.")
        return [self.brief(r) for r in p]

    def binding(self, speaker):
        with self.s.connect() as c:
            r = c.execute("SELECT profile,fingerprint,engine,reviewed FROM shelf_binding WHERE speaker=?", (speaker,)).fetchone()
            return dict(r) if r else None

    def bindings(self):
        return {c:b for c in CAST if (b:=self.binding(c)) and (b["reviewed"] or self.s.test_voices)}

    def bind(self, speaker, pid, fingerprint, reviewed=False):
        if reviewed is not True and not self.s.test_voices:
            raise Problem("A person must confirm this exact voice by ear in the Voice Shelf.")
        if not isinstance(speaker,str) or speaker not in CAST or speaker=="tiger":
            raise Problem("Choose a Recording Desk cast member. Tiger is protected.")
        return self._bind(speaker,pid,fingerprint,reviewed)

    def bind_tiger(self,pid,fingerprint,reviewed):
        if reviewed is not True:
            raise Problem("Listen to the exact voice and check the listening approval before assigning it to Tiger.")
        return self._bind("tiger",pid,fingerprint,True,exclusive=True)

    def _bind(self,speaker,pid,fingerprint,reviewed,exclusive=False):
        self.verify()
        p=self.brief(self.api("/api/voice/profiles/"+key(pid)).get("profile"))
        if not p["ready"] or p["id"]!=pid or p["fingerprint"]!=fingerprint:
            raise Problem("Voice is not ready or its fingerprint changed. Refresh the shelf.")
        if exclusive and p["approval"]!="approved":
            raise Problem("Tiger needs the exact voice approved in DexDiffusion, not a ready draft.")
        with self.s.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            if c.execute("SELECT 1 FROM shelf_binding WHERE profile=? AND speaker<>? AND (speaker='tiger' OR ?)",(pid,speaker,exclusive)).fetchone():
                raise Problem("Tiger's voice must remain separate from other cast slots.")
            c.execute("INSERT OR REPLACE INTO shelf_binding VALUES (?,?,?,?,?)",(speaker,pid,fingerprint,p["engine"],int(reviewed is True)))
        return p

    def operation(self, op, payload, producer):
        op=key(op)
        fingerprint=hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()
        with self.s.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row=c.execute("SELECT * FROM shelf_ops WHERE id=?",(op,)).fetchone()
            if row:
                if row["body"] != fingerprint:
                    raise Problem("This request ID belongs to a different operation.")
                if row["state"]=="complete":
                    return json.loads(row["receipt"])
                raise Problem("Submission already started or uncertain. Check DexDiffusion before attempting again.")
            c.execute("INSERT INTO shelf_ops VALUES(?,?,'started',NULL)",(op,fingerprint))
        v=producer()
        with self.s.connect() as c:
            c.execute("UPDATE shelf_ops SET state='complete',receipt=? WHERE id=?",(json.dumps(v),op))
        return v

    def draft(self, op, name, identity):
        name=dialogue(name)
        if len(name)>80 or not isinstance(identity,dict) or not 1<=len(identity)<=len(KEYS) or set(identity)-KEYS:
            raise Problem("Supply an original voice name and valid identity traits.")
        identity={k:dialogue(v) for k,v in identity.items()}
        if any(len(v)>150 for v in identity.values()):
            raise Problem("Keep each trait to 150 characters.")
        self.verify()
        profiles=self.library()
        pid="dexcast-"+hashlib.sha256(key(op).encode()).hexdigest()[:24]
        body={"id":pid,"name":name,"type":"designed","design":{"identity":identity}}
        if any(p["name"].casefold()==name.casefold() for p in profiles):
            # The operation journal still handles replays after a known success.
            with self.s.connect() as c:
                if not c.execute("SELECT 1 FROM shelf_ops WHERE id=?",(op,)).fetchone():
                    raise Problem("That profile name already exists. Choose a new one.")
        def create():
            p=self.brief(self.api("/api/voice/profiles",body).get("profile"))
            if p["id"]!=pid or p["name"]!=name or p["type"]!="designed" or p["approval"]!="draft":
                raise Problem("Draft receipt did not match. Check the shelf; no retry was started.")
            return p
        return self.operation(op,body,create)

    def audition(self, op, pid, text):
        text=dialogue(text)
        if len(text)>360:
            raise Problem("Keep the audition under 361 characters.")
        self.verify()
        p=self.brief(self.api("/api/voice/profiles/"+key(pid)).get("profile"))
        if p["id"]!=pid or p["type"]!="designed" or p["approval"]!="draft" or p["locked"]:
            raise Problem("Audition only an unlocked designed draft here.")
        caps=self.api("/api/voice/designer/capabilities").get("engines",[])
        if not any(e.get("id")==p["engine"] and e.get("controls",{}).get("voice_description",{}).get("enabled") is True for e in caps):
            raise Problem("DexDiffusion did not advertise voice design for this engine.")
        path=f"/api/voice/profiles/{pid}/auditions"
        body={"text":text,"count":2,"keep_text":False,"source":"custom"}
        return self.operation(op,[path,body],lambda:{"profile_id":pid,"round_id":key(self.api(path,body).get("round",{}).get("id"))})

    def round(self,pid,rid):
        self.verify()
        a=self.api(f"/api/voice/profiles/{key(pid)}/auditions/{key(rid)}").get("round",{})
        if a.get("id")!=rid:
            raise Problem("Unexpected audition receipt.")
        clips=[]
        for cand in a.get("candidates",[])[:2]:
            for x in cand.get("clips",[])[:1]:
                aid=x.get("artifact_id","")
                digest=x.get("sha256","")
                if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}\.wav",aid) or not SHA.fullmatch(digest):
                    raise Problem("Audition clip has no verified identity.")
                clips.append({"id":aid,"sha":digest,"candidate":key(cand.get("id"))})
        return {"status":a.get("status"),"clips":clips}

    def candidate(self,pid,rid,aid):
        x=next((z for z in self.round(pid,rid)["clips"] if z["id"]==aid),None)
        if not x:
            raise Problem("Clip is not in this exact audition round.")
        voice=self.read_audio(x["id"],x["sha"])
        k=hashlib.sha256(voice).hexdigest()
        with self.s.connect() as c:
            c.execute("INSERT OR IGNORE INTO shelf_audio VALUES(?,?)",(k,voice))
        return {"status":"complete","id":k,"take":{"sha":k}}

    def approve(self,op,pid,rid,cid):
        self.verify()
        p=self.brief(self.api("/api/voice/profiles/"+key(pid)).get("profile"))
        if p["id"]!=pid or p["type"]!="designed" or p["locked"]:
            raise Problem("This action cannot change an existing locked voice or clone.")
        found=[v for v in self.round(pid,rid)["clips"] if v["candidate"]==cid]
        if len(found)!=1:
            raise Problem("Choose a complete candidate from this audition.")
        sha=found[0]["sha"]
        if self.audio(sha) is None:
            raise Problem("Load and listen to this candidate before approving.")
        path=f"/api/voice/profiles/{pid}/auditions/{key(rid)}/candidates/{key(cid)}/approve"
        body={"note":"Owner selected this audition in Dex Vox."}
        def apply():
            if p["approval"]!="draft":
                raise Problem("This profile is no longer a draft. No change made.")
            v=self.brief(self.api(path,body).get("profile"))
            if v["id"]!=pid or v["approval"]!="approved":
                raise Problem("Approval could not be verified. Check the existing profile before retrying.")
            return v
        return self.operation(op,[path,body],apply)

    def read_audio(self,f,sha):
        if not isinstance(f,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}\.wav",f) or not isinstance(sha,str) or not SHA.fullmatch(sha):
            raise Problem("Invalid DexDiffusion artifact.")
        b=self.api("/api/media/"+f+"/download",binary=True)
        if hashlib.sha256(b).hexdigest()!=sha:
            raise Problem("DexDiffusion audio checksum mismatch.")
        audio_info(b)
        return b

    def matches_binding(self, bound, profile):
        return bool(profile and (self.s.test_voices or bound.get("reviewed") == 1)
                    and profile["ready"] and profile["id"] == bound["profile"]
                    and profile["engine"] == bound["engine"]
                    and profile["fingerprint"] == bound["fingerprint"])

    def validate_binding(self,bound):
        if not self.s.test_voices and not bound.get("reviewed"):
            raise Problem("No human-approved voice is assigned.")
        self.verify()
        pid=bound["profile"]
        p=self.brief(self.api("/api/voice/profiles/"+key(pid)).get("profile"))
        if not self.matches_binding(bound, p):
            raise VoiceBindingStale("Pinned DexDiffusion voice changed or is not ready. No substitute was used.")
        return p

    def preview_saved_voice(self, pid, fingerprint, engine):
        """Render a disposable sample without creating or approving a cast binding."""
        path = "/api/voice/profiles/" + key(pid)
        self.verify()
        expected = (pid, fingerprint, engine)

        def selected_profile():
            profile = self.brief(self.api(path).get("profile"))
            if (profile["id"], profile["fingerprint"], profile["engine"]) != expected:
                raise Problem("The saved voice changed. Refresh saved voices before trying again.")
            if not profile["ready"] or profile["approval"] != "approved":
                raise Problem("Listen to this voice in DexDiffusion before assigning it.")
            return profile

        profile = selected_profile()
        wav = self._render_exact("This is a Dex Vox voice preview.", profile)
        selected_profile()
        if len(wav) > REHEARSAL_WAV_LIMIT:
            raise Problem("The preview is too large. Listen in DexDiffusion.")
        return {"id": pid, "fingerprint": fingerprint, "engine": engine, "wav": wav}

    def rehearse_pronunciation(self, speaker, text, entries):
        """Play one disposable preview with the exact reviewed, approved cast voice."""
        if not isinstance(speaker, str) or speaker not in CAST:
            raise Problem("Choose a character from the cast.")
        line = dialogue(text)
        try:
            line.encode("utf-8")
        except UnicodeError as exc:
            raise Problem("Enter valid rehearsal text.") from exc
        if len(text) > 240 or any(ord(c) < 32 or ord(c) == 127 for c in text):
            raise Problem("Enter one rehearsal line of up to 240 characters.")
        spoken = pronunciations_for(line, entries)
        if len(spoken) > 360:
            raise Problem("The spoken rehearsal exceeds 360 characters. Shorten the example.")
        bound = self.binding(speaker)
        if not bound or bound.get("reviewed") != 1:
            raise Problem("Assign the exact voice you approved by ear in Voice Shelf before rehearsing.")
        profile = self.validate_binding(bound)
        if profile["approval"] != "approved":
            raise Problem("Pronunciation rehearsal requires an approved DexDiffusion voice. No substitute was used.")
        wav = self._render_exact(spoken, profile)
        if len(wav) > REHEARSAL_WAV_LIMIT:
            raise Problem("The rehearsal audio exceeds 4 MiB. Shorten the example.")
        if self.binding(speaker) != bound:
            raise Problem("The assigned voice changed during rehearsal. No audio was returned.")
        return {"written": text, "spoken": spoken, "voice": profile["name"], "wav": wav}

    def render(self,speaker,text,bound,stop=None,*,on_phase=None):
        return self._render_exact(text, self.validate_binding(bound), stop, on_phase=on_phase)

    def _render_exact(self, text, p, stop=None, *, on_phase=None):
        pid=p["id"]
        if stop is not None and stop.is_set():
            return b""
        try:
            r=self.api("/api/voice/render",{"profile_id":pid,"engine":p["engine"],"text":text,"save_prompts":False})
            job=key(r.get("job_id"))
            if r.get("engine")!=p["engine"]:
                raise Problem("Wrong engine.")
        except Problem as e:
            raise Problem("Render submission not confirmed. Check DexDiffusion Job Center; it was not retried.") from e
        deadline=time.monotonic()+120
        interval=.18
        phase_rank=0
        while time.monotonic()<deadline:
            if stop is not None and stop.is_set():
                return b""
            d=self.api("/api/voice/render/"+job)
            if d.get("job_id")!=job:
                break
            if d.get("status")=="COMPLETE":
                a=d.get("artifact") or {};m=a.get("meta") or {}
                if (m.get("profile_id"),m.get("profile_fingerprint"),m.get("engine"))!=(pid,p["fingerprint"],p["engine"]):
                    raise Problem("Audio receipt does not match the selected voice.")
                return b"" if stop is not None and stop.is_set() else self.read_audio(a.get("artifact_id"),a.get("sha256"))
            status=d.get("status")
            if status not in {"QUEUED","RUNNING","TRANSFERRING"}:
                break
            if on_phase is not None and (stop is None or not stop.is_set()):
                progress=d.get("progress")
                phase=progress.get("phase") if isinstance(progress,dict) else None
                stage=("transferring" if status=="TRANSFERRING" else phase if status=="RUNNING" and phase in ("loading-model","generating") else None)
                phases=("loading-model","generating","transferring")
                if stage in phases:
                    rank=phases.index(stage)+1
                    if rank>phase_rank:
                        phase_rank=rank
                        on_phase(stage)
            if stop is not None:
                if stop.wait(interval):
                    return b""
            else:
                time.sleep(interval)
            interval=min(2,interval*1.45)
        raise Problem("DexDiffusion did not produce a verified take. Check Job Center; no fallback was used.")

    def audio(self, aid):
        if not isinstance(aid,str) or not SHA.fullmatch(aid):
            return None
        with self.s.connect() as c:
            row=c.execute("SELECT wav FROM shelf_audio WHERE id=?",(aid,)).fetchone()
            return row[0] if row else None
