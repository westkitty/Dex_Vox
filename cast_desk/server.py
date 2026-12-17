"""Loopback UI and optional, separately keyed MCP route."""
import argparse
import base64
import binascii
import fcntl
import hmac
import hashlib
import json
import logging
import os
import re
import tempfile
import shutil
import threading
from time import monotonic
from uuid import uuid4
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from .mic import transcribe
from .timeline import captions
from .take_metrics import measure_take
from .spoken_check import check_scene_review_step, check_selected_take, plan_scene_review
from .scene_package import export_package
from .production_groups import ProductionGroups
from .persona_portrait import magistrate
from .signature_performance import SignatureLibrary
from .signature_review import SignatureReview
from .finishing import scene_finish, save_finish
from .script_import import preview as preview_script, create as create_script
from .runtime import RuntimeStatus
from .profiles import ProfileStore
from .shelf import Shelf
from .live import LiveBackend, LiveDesk, MAX_MIC, VoiceNotReady
from .director import DirectorDesk
from .blind_compare import BlindComparison
from .local_model import configured_name
from .studio import Studio, Problem, cast_list, ident, load_cast, MAX_WAV
from .voice_integrity import VoiceIntegrityMonitor
from .text_translation import TRANSLATION_BODY_LIMIT, TextTranslation
from .spoken_translation import SPOKEN_BODY_LIMIT, SpokenTranslation
from .spoken_roundtable_api import ROUND_TABLE_BODY_LIMIT, SpokenRoundtableAPI
from .roundtable_reply import draft_reply as draft_roundtable_reply
from .canon_advisory import CANON_ADVISORY_BODY_LIMIT, advise as canon_advisory

HERE = Path(__file__).resolve().parent
logger = logging.getLogger(__name__)
WIDGET = "ui://widget/dex-vox-cast-v1.html"
BLOCK = 96 * 1024
PACKAGE_SLOT = threading.BoundedSemaphore(1)
MEASURE_SLOT = threading.BoundedSemaphore(1)
MCP_AUDITION_LIMIT = 16
MCP_AUDITION_SECONDS = 180
MCP_SHELF_READ = frozenset({"dex_shelf_library", "dex_shelf_round", "dex_shelf_listen"})
MCP_SHELF_FIXTURE = MCP_SHELF_READ | {"dex_shelf_design", "dex_shelf_audition"}
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
# Exact request-body ceilings per route; anything unlisted stays at the default.
BODY_LIMITS = {
    "/api/import": MAX_WAV * 4 // 3 + 2048,
    "/api/transcribe": 2_668_000,
    "/api/live/utterance": MAX_MIC * 4 // 3 + 2048,
    "/api/script/preview": 110_000,
    "/api/script/create": 110_000,
    "/api/profile/preview-portable-settings": 49_152,
    "/api/profile/apply-portable-settings": 49_152,
    "/api/translate-text": TRANSLATION_BODY_LIMIT,
    "/api/translate-text/cancel": TRANSLATION_BODY_LIMIT,
    "/api/canon/advisory": CANON_ADVISORY_BODY_LIMIT,
    "/api/spoken-translation/asr": SPOKEN_BODY_LIMIT,
    "/api/spoken-roundtable/cue": ROUND_TABLE_BODY_LIMIT,
}
DEFAULT_BODY_LIMIT = 16_000


def tool(name, description, required, read=True):
    props = {key: ({"type": ["string", "null"]} if key == "expected" else {"type": "string"})
             for key in required}
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": props, "required": required, "additionalProperties": False},
            "annotations": {"readOnlyHint": read, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}}


TOOLS = [
    tool("dex_vox_cast", "List local casting options and whether they are stand-ins.", []),
    tool("dex_vox_scene_lines", "List only line IDs, speaker IDs and selected take IDs for an explicitly named scene. No script text or Talk history.", ["scene_id"]),
    tool("dex_vox_render_line", "Render one explicitly requested line using the local cast card. Pass exact spoken words, a unique stable render ID, and the currently selected take ID (null if none). On timeout check this ID; do not create a second job.", ["line_id", "text", "render_id", "expected"], False),
    tool("dex_vox_render_status", "Look up the existing render job by its exact ID, never resubmit it.", ["render_id"]),
    tool("dex_vox_cancel_render", "Cancel the exact pending render without deleting existing takes.", ["render_id"], False),
]

for d in TOOLS[2:4]:
    d["_meta"] = {"ui": {"resourceUri": WIDGET}, "openai/outputTemplate": WIDGET}
TOOLS.append({
    "name": "dex_vox_wav_chunk",
    "description": "App-only: read audio bytes for an exact completed rendering, not scene or conversation history.",
    "inputSchema": {"type": "object", "properties": {"render_id": {"type": "string"}, "index": {"type": "integer", "minimum": 0}},
                    "required": ["render_id", "index"], "additionalProperties": False},
    "annotations": {"readOnlyHint": True, "openWorldHint": False},
    "_meta": {"ui": {"visibility": ["app"]}, "openai/visibility": "private", "openai/widgetAccessible": True},
})
RESOURCE = {"uri": WIDGET, "name": "Dex Vox Take Player", "mimeType": "text/html;profile=mcp-app"}


SHELF_TOOLS=[
    tool("dex_shelf_library","Browse the owner's saved voice profiles. Lists names and readiness, not samples or private history.",[]),
    tool("dex_shelf_design","Create one NEW unapproved original synthetic voice draft only when asked. Do not overwrite existing voices. Pass a stable request ID.",["request_id","name","identity"],False),
    tool("dex_shelf_audition","Start two takes of one explicitly requested line for an unlocked designed draft. Reuse the same request ID; never blindly retry.",["request_id","profile_id","text"],False),
    tool("dex_shelf_round","Check a known audition round; never resubmit it.",["profile_id","round_id"]),
    tool("dex_shelf_listen","Prepare one verified audition clip for local playback. Does not approve or promote a voice.",["profile_id","round_id","artifact_id"]),
]
for d in SHELF_TOOLS:
    if d["name"]=="dex_shelf_design":
        d["inputSchema"]["properties"]["identity"]={"type":"object","additionalProperties":{"type":"string","maxLength":150}}
    if d["name"]=="dex_shelf_listen":
        d["_meta"]={"ui":{"resourceUri":WIDGET},"openai/outputTemplate":WIDGET}


class App:
    def __init__(self, studio, key="", model=None, whisper=None):
        self.studio, self.key, self.model, self.whisper = studio, key, model, whisper
        self.profiles=ProfileStore(studio.root)
        self.voice_integrity=VoiceIntegrityMonitor(studio)
        self.productions=ProductionGroups(studio)
        self.signatures=SignatureReview(SignatureLibrary(studio.root, self.profiles))
        self.mcp_audition_lock = threading.Lock()
        self.mcp_auditions = {}
        self.live=LiveDesk(LiveBackend(studio,model,whisper),self.profiles,synthetic=studio.test_voices)
        self.director = DirectorDesk(self.live)
        self.comparison = BlindComparison(self.live)
        self.wake = threading.Event()
        self.stop = threading.Event()
        self.talking = threading.Lock()
        self.translation=TextTranslation(self.live,self.talking,
                                         lambda: self.director.busy() or self.comparison.busy())
        self.spoken_translation=SpokenTranslation(self.live,self.translation)
        self.render_admission=threading.Lock()
        self.spoken_roundtable=SpokenRoundtableAPI(
            studio, admission=self._spoken_roundtable_slot,
            recognize=lambda pcm, stop: self.live.backend.hear(pcm, stop),
            draft_reply=lambda speaker, cue, stop: draft_roundtable_reply(
                self.live.backend, self.profiles, speaker, cue, stop),
        )
        studio.recover()
        self.worker_thread=threading.Thread(target=self.worker,daemon=True)
        self.runtime = RuntimeStatus(self, HERE.parent)
        self.worker_thread.start()
        self.wake.set()

    def close(self):
        self.stop.set()
        self.wake.set()
        self.spoken_roundtable.shutdown()
        self.spoken_translation.close()
        self.translation.close()
        self.director.shutdown()
        self.comparison.shutdown()
        self.live.shutdown()
        self.runtime.close()
        self.worker_thread.join(timeout=2)

    @property
    def spoken_roundtable_available(self):
        return bool(not self.studio.test_voices and self.studio.shelf and self.whisper
                    and Path(self.whisper).is_dir() and isinstance(self.live.backend, LiveBackend))

    @contextmanager
    def _spoken_roundtable_slot(self):
        if not self.spoken_roundtable_available:
            raise Problem("Spoken rounds need Voice Shelf and the configured local microphone recognizer.")
        if not self.talking.acquire(blocking=False):
            raise Problem("Finish the current voice activity before setting up a spoken round.")
        try:
            if not self.render_admission.acquire(blocking=False):
                raise Problem("Wait until the current scene take finishes.")
            try:
                with self.live.pronunciation_slot(kind="spoken roundtable"):
                    if self.director.busy() or self.comparison.busy() or self.spoken_translation.busy():
                        raise Problem("End the current Director, comparison, or translation turn first.")
                    yield
            finally:
                self.render_admission.release()
        finally:
            self.talking.release()

    def foreground_busy(self):
        return (self.talking.locked() or self.director.busy() or self.comparison.busy()
                or self.spoken_translation.busy() or self.spoken_roundtable.busy()
                or any(self.live.release_occupancy().values()))

    def render_status(self, job):
        row=self.studio.status(job)
        if row.get("status")=="queued" and self.foreground_busy():
            return {**row,"waiting_for_foreground":True}
        return row

    def worker(self):
        while not self.stop.is_set():
            self.wake.wait(0.5)
            self.wake.clear()
            if self.stop.is_set():return
            try:
                self._worker_step()
            except Exception:
                # This thread is the only render queue and session reaper.
                # A transient database or engine error must never kill it:
                # log the failure and serve again on the next pass.
                logger.exception("Background Desk worker step failed; continuing.")

    def _worker_step(self):
        self.live.reap()
        self.director.reap()
        self.comparison.reap()
        try:
            self.spoken_roundtable.reap()
        except Problem:
            # The spoken service retains its unsafe-cleanup blocker.
            # Keep serving state; never attempt a substitute render.
            pass
        for job in self.studio.pending():
            if self.stop.is_set():
                return
            # Foreground work takes the next engine slot. Do not cancel an
            # already-started render or change the queued take's voice.
            if not self.render_admission.acquire(blocking=False):
                break
            try:
                if self.foreground_busy():
                    break
                try:
                    self.studio.run(job)
                except Problem as e:
                    with self.studio.connect() as c:
                        c.execute("UPDATE job SET status='failed',error=? WHERE id=? AND status='running'", (str(e), job))
            finally:
                self.render_admission.release()

    def start(self, line_id, text, render_id, expected):
        value = self.studio.start(line_id, text, render_id, expected)
        self.wake.set()
        return value

    def shelf_call(self, name, a):
        shelf=self.studio.shelf
        if not shelf:
            raise Problem("Connect the Desk on Big Mac with --dexdiffusion-port first.")
        if name=="library":
            profiles=shelf.library()
            bindings=shelf.bindings()
            by_id={p["id"]:p for p in profiles}
            readiness={}
            for speaker,bound in bindings.items():
                profile=by_id.get(bound["profile"])
                readiness[speaker]=({"state":"ready","name":profile["name"]}
                                    if shelf.matches_binding(bound,profile)
                                    else {"state":"unavailable"})
            return {"profiles":profiles,"bindings":bindings,"readiness":readiness}
        if name=="preview":
            with self.live.pronunciation_slot(kind="voice preview"):
                preview=shelf.preview_saved_voice(a["profile_id"],a["fingerprint"],a["engine"])
            return {**preview,"wav":base64.b64encode(preview["wav"]).decode("ascii")}
        if name=="design":
            return shelf.draft(a["request_id"],a["name"],a["identity"])
        if name=="audition":
            return shelf.audition(a["request_id"],a["profile_id"],a["text"])
        if name=="round":
            return shelf.round(a["profile_id"],a["round_id"])
        if name=="listen":
            return shelf.candidate(a["profile_id"],a["round_id"],a["artifact_id"])
        if name=="approve":
            return shelf.approve(a["request_id"],a["profile_id"],a["round_id"],a["candidate_id"])
        if name=="bind":
            return shelf.bind(a["speaker"],a["profile_id"],a["fingerprint"],a.get("reviewed") is True)
        raise Problem("Unknown Voice Shelf action.")

    def _transcribe(self, raw):
        backend=self.live.backend
        if not self.live.caption_preview_available:
            return transcribe(raw,self.whisper)
        # When admitted, all ordinary recognition and optional prefixes share the slot.
        if not backend.asr_lock.acquire(blocking=False):
            raise Problem("Speech recognition is busy. Try again in a moment.")
        try:
            return transcribe(raw,self.whisper)
        finally:
            backend.asr_lock.release()

    def routes(self, path, a):
        s = self.studio
        if path.startswith("/api/spoken-roundtable/"):
            action = path.removeprefix("/api/spoken-roundtable/")
            return self.spoken_roundtable.routes(action, a)
        if path.startswith("/api/spoken-translation/"):
            operation=path.removeprefix("/api/spoken-translation/")
            if operation=="prepare":return self.spoken_translation.prepare(a)
            if operation=="cancel":return self.spoken_translation.cancel(a)
            if operation in ("asr","translate","render"):return self.spoken_translation.step(operation,a)
            raise Problem("Unknown spoken translation action.")
        if path == "/api/canon/advisory":
            return canon_advisory(self.live, self.talking, lambda: self.director.busy() or
                                  self.comparison.busy() or self.spoken_translation.busy(), a)
        if path == "/api/translate-text":
            return self.translation.translate(a)
        if path == "/api/translate-text/cancel":
            return self.translation.cancel(a)
        if path == "/api/release-occupancy":
            occupancy = self.live.release_occupancy()
            # Director/comparison can be between one-shot LiveDesk sessions.
            # Preserve the release protocol's exact keys but never report idle
            # during admission, cancellation drain, or a legacy spoken turn.
            if (self.talking.locked() or self.director.busy() or self.comparison.busy()
                    or self.spoken_translation.busy() or self.spoken_roundtable.busy()):
                occupancy["open_sessions"] = max(1, occupancy["open_sessions"])
            return occupancy
        if path.startswith("/api/comparison/"):
            action = path.rsplit("/", 1)[-1]
            if action == "start" and (self.talking.locked() or self.director.busy()):
                raise Problem("End the current foreground session before comparing replies.")
            return self.comparison.routes(action, a)
        if path.startswith("/api/director/"):
            action=path.rsplit("/",1)[-1]
            if action in ("start","turn") and (self.talking.locked() or self.comparison.busy()):
                raise Problem("End the current comparison, voice turn, or wording check before directing a turn.")
            return self.director.routes(action,a)
        if path.startswith("/api/live/"):
            action=path.rsplit("/",1)[-1]
            if action=="voice-readiness":
                if not isinstance(self.live.backend,LiveBackend):
                    return {"state":"unassigned"}
                return self.live.backend.voice_readiness(a["speaker"])
            if action=="start":
                if self.spoken_roundtable.busy():
                    raise Problem("End the spoken round before starting Live Talk.")
                if self.director.busy() or self.comparison.busy():raise Problem("Wait for the Director reply or comparison to stop first.")
                if not isinstance(a["speaker"],str):raise Problem("Choose a cast member.")
                return self.live.start(a["speaker"],model=a.get("model"),recap_id=a.get("recap_id"),
                                       no_history=a.get("no_history") is True,text_only=a.get("text_only") is True,
                                       warm=a.get("warm") is True,
                                       inference_preset=a.get("inference_preset","standard"),
                                       asr_vocabulary=a.get("asr_vocabulary",False),
                                       session_mode=a.get("session_mode","neutral"),
                                       caption_preview=a.get("caption_preview",False))
            if action=="models":
                backend=self.live.backend
                if not isinstance(backend,LiveBackend) or not backend.model:
                    return {"installed":[],"default":None}
                names=backend.models()
                return {"installed":names,"default":backend.model if configured_name(backend.model,names) else None}
            if action=="prepare-model":
                if self.talking.locked() or self.director.busy() or self.comparison.busy():
                    raise Problem("Wait for the current foreground reply to stop before loading a model.")
                return self.live.prepare_model(a.get("model"),inference_preset=a.get("inference_preset","standard"))
            if action=="close":return self.live.close(a["session"])
            session=self.live.get(a["session"])
            if action=="bookmark":return session.save_bookmark(self.profiles,a["name"],a["turn"])
            if action=="interrupt":return session.interrupt()
            if action=="hold":return session.hold()
            if action=="resume":return session.resume()
            if action=="caption-begin":return session.caption_begin(a["turn"])
            if action=="caption-append":return session.caption_append(a["turn"],a["capture"],a["offset"],base64.b64decode(a["pcm"],validate=True))
            if action=="caption-read":return session.caption_read(a["turn"],a["capture"])
            if action=="caption-cancel":return session.caption_cancel(a["turn"],a["capture"])
            if action=="utterance":
                return session.submit(base64.b64decode(a["pcm"],validate=True),review=a.get("review") is True,
                                      capture=a.get("capture"),capture_turn=a.get("turn"))
            if action=="confirm-review":return session.confirm_review(a["turn"],a["text"])
            if action=="text":return session.submit_text(a["text"])
            if action=="text-alternate":return session.request_text_alternate(a["turn"])
            if action=="text-alternate-choice":return session.choose_text_alternate(a["turn"],a["keep"])
            if action=="text-alternate-cancel":return session.cancel_text_alternate(a["turn"])
            if action=="transcript-mode":return session.transcript_mode()
            if action=="diagnostics":
                result={**session.diagnostics(),"runtime":self.runtime.identity()}
                try:
                    result["loaded"]=session.backend.loaded(session.model) if session.model else None
                except Problem:
                    result["loaded"]=None
                return result
            if action=="measurement":return session.measure(a["turn"],a["ms"],a.get("stages"))
            if action=="poll":return session.poll(int(a["cursor"]))
            if action=="heard":
                return session.ack(int(a["turn"]),int(a["samples"]),a.get("ms"),a.get("stages"),
                                   display_dialogue=a.get("display_dialogue") is True)
            raise Problem("Unknown Live Talk action.")
        if path.startswith("/api/profile/"):
            op=path.rsplit("/",1)[-1]
            speaker=a["speaker"]
            if op=="read":
                settings=self.profiles.settings(speaker)
                return {"settings":settings,"recaps":self.profiles.recaps(speaker)}
            if op=="pronunciation-rehearsal":
                if not s.shelf:
                    raise Problem("Connect Voice Shelf before rehearsing.")
                entries=self.profiles.settings(speaker)["pronunciation"]
                with self.live.pronunciation_slot():
                    take=s.shelf.rehearse_pronunciation(speaker,a["text"],entries)
                return {**take,"wav":base64.b64encode(take["wav"]).decode("ascii")}
            if op in ("bookmarks","remove-bookmark") and a.get("session") is not None:
                current_session=self.live.get(a["session"])
                if current_session.character!=speaker or current_session.no_history:
                    raise Problem("Bookmarks are unavailable in this conversation.")
            if op=="bookmarks":
                return {"bookmarks":self.profiles.bookmarks(speaker)}
            if op=="remove-bookmark":
                return {"removed":self.profiles.remove_bookmark(speaker,a["bookmark_id"])}
            if op=="character-revisions":
                return {"revisions":self.profiles.character_revisions(speaker)}
            if op=="preview-character-revision":
                return self.profiles.preview_character_revision(speaker,a["revision_id"])
            if op=="restore-character-revision":
                return self.profiles.restore_character_revision(speaker,a["revision_id"],a["expected_current"])
            if op=="export-portable-settings":
                return self.profiles.export_portable_settings(speaker,
                    include_instructions=a.get("include_instructions",False),
                    include_pronunciation=a.get("include_pronunciation",False))
            if op=="preview-portable-settings":
                return self.profiles.preview_portable_settings(speaker,a["document"])
            if op=="apply-portable-settings":
                return self.profiles.apply_portable_settings(speaker,a["document"],a["expected_current"])
            if op=="response-policy":
                return self.profiles.update_settings(speaker,{"response_policy":a["response_policy"]})
            if op=="update":
                result=self.profiles.update_settings(speaker,a["settings"])
                if result["no_history"]:
                    self.live.close_character(speaker)
                return result
            if op=="save-recap":
                return self.profiles.save_recap(speaker,a["name"],a["text"],a.get("recap_id"))
            if op=="restore-recap":
                return self.profiles.restore_recap(speaker,a["recap_id"],a["revision_id"])
            if op=="remove-recap":
                return {"removed":self.profiles.remove_recap(speaker,a["recap_id"])}
            if op=="export":
                result=self.profiles.export(speaker)
                with s.connect() as c:
                    result["legacy_text_talk"]=[dict(row) for row in c.execute(
                        "SELECT session, user, reply FROM talk WHERE speaker=? ORDER BY seq",(speaker,))]
                return result
            if op=="delete":
                self.live.close_character(speaker)
                with self.talking:
                    with s.connect() as c:
                        c.execute("PRAGMA secure_delete=ON")
                        count=c.execute("DELETE FROM talk WHERE speaker=?",(speaker,)).rowcount
                return {"deleted":self.profiles.delete(speaker),"deleted_legacy_text_turns":count}
            raise Problem("Unknown character data action.")
        if path=="/api/shelf/integrity-history":
            return self.voice_integrity.history(a["speaker"])
        if path=="/api/shelf/integrity-check":
            return self.voice_integrity.check(a["speaker"])
        if path=="/api/shelf/tiger-bind":
            if s.shelf is None:
                raise Problem("Connect Voice Shelf before assigning Tiger.")
            return s.shelf.bind_tiger(a["profile_id"],a["fingerprint"],a.get("reviewed"))
        if path.startswith("/api/shelf/"):
            return self.shelf_call(path.split("/")[-1],a)
        if path == "/api/start":
            return self.start(a["line_id"], a["text"], a["render_id"], a.get("expected"))
        if path == "/api/cancel":
            return s.cancel(a["render_id"])
        if path == "/api/recovery/list":
            return {"jobs":s.interrupted_renders(a["scene_id"])}
        if path == "/api/recovery/retry":
            result=s.retry_interrupted(a["job_id"])
            self.wake.set()
            return result
        if path == "/api/script/preview":
            return preview_script(a["script"])
        if path == "/api/script/create":
            return create_script(s,a["script"],a["digest"],a["operation"])
        if path.startswith("/api/signature/"):
            return self.signatures.routes(path.rsplit("/", 1)[-1], a)
        if path == "/api/productions/list":
            return self.productions.list()
        if path == "/api/productions/create":
            return self.productions.create(a["name"],a["scene_ids"])
        if path == "/api/productions/update":
            return self.productions.update(a["production_id"],a["revision"],a["name"],a["scene_ids"])
        if path == "/api/productions/delete":
            return self.productions.delete(a["production_id"],a["revision"])
        if path == "/api/scene":
            return s.add_scene(a["title"])
        if path == "/api/line":
            return s.add_line(a["scene_id"], a["speaker"], a["text"], a["gap"])
        if path == "/api/scene/edit":
            return s.edit_scene(a["scene_id"], a["revision"], a["action"], a.get("line_id"),
                                text=a.get("text"), gap=a.get("gap"))
        if path == "/api/scene/check-wording" and "index" not in a:
            plan = plan_scene_review(s, a["scene_id"], a["revision"])
            return {**plan, "available": self.whisper is not None}
        if path in ("/api/take/check-wording", "/api/scene/check-wording"):
            if self.whisper is None:
                raise Problem("Word checks need the existing local Whisper model on the host.")
            with self.live.pronunciation_slot(kind="script check"):
                if not self.talking.acquire(blocking=False):
                    raise Problem("Wait for the current conversation reply to finish.")
                try:
                    recognize = self._transcribe
                    if path == "/api/scene/check-wording":
                        return check_scene_review_step(s, a["scene_id"], a["revision"], a["plan_revision"],
                                                       a["index"], recognize)
                    return check_selected_take(s, a["scene_id"], a["line_id"], a["take_id"], a["sha256"],
                                               a["revision"], recognize)
                finally:
                    self.talking.release()
        if path == "/api/take/measure":
            if not MEASURE_SLOT.acquire(blocking=False):
                raise Problem("Another take is being inspected. Try again in a moment.")
            try:
                return measure_take(s.wav(a["take_id"]),a["sha256"])
            finally:
                MEASURE_SLOT.release()
        if path == "/api/finish":
            return save_finish(s,a["line_id"],a["take_id"],a["expected"],a["settings"])
        if path == "/api/select":
            s.select(a["line_id"], a["take_id"])
            return {"ok": True}
        if path == "/api/import":
            return {"take_id": s.import_take(a["line_id"], a["text"], base64.b64decode(a["wav"], validate=True))}
        if path == "/api/transcribe":
            if self.spoken_roundtable.busy():
                raise Problem("End the spoken round before dictating in another view.")
            return {"text": self._transcribe(base64.b64decode(a["audio"], validate=True))}
        if path == "/api/talk":
            if self.director.busy() or self.comparison.busy():raise Problem("Wait for the Director reply or comparison to stop first.")
            if not self.talking.acquire(blocking=False):
                raise Problem("A Talk turn is still running.")
            try:
                backend=self.live.backend
                if not self.model or not isinstance(backend,LiveBackend):
                    raise Problem("Choose a verified local model before starting typed speech.")
                selected,digest=backend.model_identity(self.model)
                backend.verify_model_details(selected)
                settings=self.profiles.settings(a["speaker"])
                backend.check_model_pin(selected,digest)
                reply, wav = s.turn(a["session"],a["speaker"],a["text"],selected,settings=settings)
                return {"text": reply, "wav": base64.b64encode(wav).decode("ascii")}
            finally:
                self.talking.release()
        raise Problem("Unknown action.")

    def rpc_tools(self):
        if not self.studio.shelf:
            return TOOLS
        allow = MCP_SHELF_FIXTURE if self.studio.test_voices else MCP_SHELF_READ
        return TOOLS + [tool for tool in SHELF_TOOLS if tool["name"] in allow]

    def _prune_mcp_auditions_locked(self, now):
        for token, (_, expiry) in list(self.mcp_auditions.items()):
            if expiry <= now:
                del self.mcp_auditions[token]

    def _mcp_audition_grant(self, receipt):
        checksum = receipt["take"]["sha"]
        if not isinstance(checksum, str) or not re.fullmatch(r"[a-f0-9]{64}", checksum) or checksum != receipt["id"]:
            raise Problem("The exact audition could not be confirmed.")
        with self.mcp_audition_lock:
            now = monotonic()
            self._prune_mcp_auditions_locked(now)
            for token, (known, _) in self.mcp_auditions.items():
                if known == checksum:
                    break
            else:
                if len(self.mcp_auditions) >= MCP_AUDITION_LIMIT:
                    del self.mcp_auditions[next(iter(self.mcp_auditions))]
                token = uuid4().hex
                self.mcp_auditions[token] = (checksum, now + MCP_AUDITION_SECONDS)
        return {"id": token, "status": "complete", "take": {"sha": checksum}}

    @staticmethod
    def _mcp_render_receipt(status):
        value = {key: status[key] for key in ("id", "line", "status")}
        if status.get("take"):
            value["take"] = {key: status["take"][key] for key in ("id", "sha", "n")}
        if status.get("error"):
            value["error"] = "See the exact render in Recording Desk for details."
        return value

    def _mcp_audio(self, render_id):
        render_id = ident(render_id)
        with self.mcp_audition_lock:
            self._prune_mcp_auditions_locked(monotonic())
            grant = self.mcp_auditions.get(render_id)
        if grant is not None:
            checksum = grant[0]
            raw = self.studio.shelf.audio(checksum) if self.studio.shelf else None
        else:
            status = self.studio.status(render_id)
            if status["status"] != "complete" or not status.get("take"):
                raise Problem("Render not complete.")
            checksum, raw = status["take"]["sha"], self.studio.wav(render_id)
        if not isinstance(raw, bytes) or len(raw) > MAX_WAV or hashlib.sha256(raw).hexdigest() != checksum:
            raise Problem("The exact audio could not be confirmed.")
        return raw, checksum

    def rpc(self, request):
        if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request."}}
        m, p = request.get("method"), request.get("params", {})
        if isinstance(m, str) and m.startswith("notifications/") and "id" not in request:
            return None
        envelope = {"jsonrpc": "2.0", "id": request.get("id")}
        try:
            if not isinstance(p, dict):
                raise Problem("Invalid parameters.")
            if m == "initialize":
                want = p.get("protocolVersion")
                value = {"protocolVersion": want if want in VERSIONS else VERSIONS[0],
                         "capabilities": {"tools": {}, "resources": {}}, "serverInfo": {"name": "dex-vox-cast", "version": "0.1.0"}}
            elif m == "ping":
                value = {}
            elif m == "tools/list":
                value = {"tools": self.rpc_tools()}
            elif m == "resources/list":
                value = {"resources": [RESOURCE]}
            elif m == "resources/read":
                if p.get("uri") != WIDGET:
                    raise Problem("Unknown resource.")
                value = {"contents": [{**RESOURCE, "text": (HERE / "widget.html").read_text(encoding="utf-8")}]}
            elif m == "tools/call":
                name, a = p.get("name"), p.get("arguments", {})
                d = next((d for d in self.rpc_tools() if d["name"] == name), None)
                if not d or not isinstance(a, dict) or set(a) != set(d["inputSchema"]["required"]):
                    raise Problem("Unknown tool or invalid arguments.")
                if any(not isinstance(v, str) and not (k == "expected" and v is None) and not (k == "index" and type(v) is int) and not (k == "identity" and isinstance(v,dict)) for k, v in a.items()):
                    raise Problem("Invalid arguments.")
                try:
                    if name.startswith("dex_shelf_"):
                        v=self.shelf_call(name.removeprefix("dex_shelf_"),a)
                        if name == "dex_shelf_library":
                            v = {"profiles": [{key: profile[key] for key in ("id", "name", "ready")}
                                              for profile in v["profiles"]], "readiness": v["readiness"]}
                        elif name == "dex_shelf_listen":
                            v = self._mcp_audition_grant(v)
                    elif name == "dex_vox_cast":
                        v = {"cast": cast_list(self.studio.test_voices)}
                    elif name == "dex_vox_scene_lines":
                        s = self.studio.scene(a["scene_id"])
                        v = {"scene_id": s["id"], "lines": [{"line_id": l["id"], "speaker": l["speaker"],
                                                               "selected": l["active"]} for l in s["lines"]]}
                    elif name == "dex_vox_render_line":
                        v = self._mcp_render_receipt(self.start(**a))
                    elif name == "dex_vox_render_status":
                        v = self._mcp_render_receipt(self.studio.status(a["render_id"]))
                    elif name == "dex_vox_wav_chunk":
                        index = a["index"]
                        if type(index) is not int or not 0 <= index < (MAX_WAV + BLOCK - 1) // BLOCK:
                            raise Problem("Invalid audio chunk.")
                        raw, checksum = self._mcp_audio(a["render_id"])
                        if index >= (len(raw) + BLOCK - 1) // BLOCK:
                            raise Problem("Invalid audio chunk.")
                        begin = index * BLOCK
                        return {**envelope, "result": {"content": [{"type": "text", "text": "Audio segment."}],
                            "_meta": {"chunk": {"index": index, "bytes": len(raw),
                            "sha": checksum, "b64": base64.b64encode(raw[begin:begin+BLOCK]).decode("ascii")}}}}
                    elif name == "dex_vox_cancel_render":
                        v = self._mcp_render_receipt(self.studio.cancel(a["render_id"]))
                    else:
                        raise Problem("This connector action is unavailable.")
                    value = {"content": [{"type": "text", "text": json.dumps(v)}], "structuredContent": v}
                except Problem as e:
                    value = {"isError": True, "content": [{"type": "text", "text": str(e)}]}
            else:
                return {**envelope, "error": {"code": -32601, "message": "Unknown method."}}
            return {**envelope, "result": value}
        except (Problem, TypeError):
            return {**envelope, "error": {"code": -32602, "message": "Invalid parameters."}}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def start_payload(self, code, length, mime, headers=()):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; media-src 'self' blob:; img-src 'self'; font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        for h, v in headers:
            self.send_header(h, v)
        self.end_headers()

    def payload(self, code, body=b"", mime="application/json", headers=()):
        self.start_payload(code, len(body), mime, headers)
        if body:
            self.wfile.write(body)

    def json(self, code, value):
        self.payload(code, json.dumps(value, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def allowed(self, mcp=False):
        host = "127.0.0.1:" + str(self.server.server_port)
        origin = self.headers.get("Origin")
        return self.headers.get("Host") == host and (origin is None if mcp else origin in (None, "http://" + host))

    def do_GET(self):
        if not self.allowed():
            return self.json(403, {"error": "Only the local app origin is allowed."})
        path = urlsplit(self.path).path
        app = self.server.app
        static = {"/": ("index.html", "text/html"), "/desk.js": ("desk.js", "text/javascript"), "/stable-select.js": ("stable-select.js", "text/javascript"), "/translation.js": ("translation.js", "text/javascript"), "/live-caption-preview.js": ("live-caption-preview.js", "text/javascript"), "/spoken-translation.js": ("spoken-translation.js", "text/javascript"), "/translation-send-route.js": ("translation-send-route.js", "text/javascript"), "/director.js": ("director.js", "text/javascript"), "/spoken-roundtable.js": ("spoken-roundtable.js", "text/javascript"), "/blind-compare.js": ("blind-compare.js", "text/javascript"), "/signature-ui.js": ("signature-ui.js", "text/javascript"), "/canon-review.js": ("canon-review.js", "text/javascript"), "/live.js":("live.js","text/javascript"), "/live-settings.js":("live-settings.js","text/javascript"), "/capture.js":("capture.js","text/javascript"), "/desk.css": ("desk.css", "text/css"), "/chamber.woff":("assets/ChamberSerif.woff","font/woff"), "/favicon.svg":("favicon.svg","image/svg+xml")}
        try:
            if path in ("/translation.js", "/live-caption-preview.js", "/spoken-translation.js") and not (HERE / static[path][0]).is_file():
                return self.json(404, {"error": "Not found."})
            if path in static:
                f, mime = static[path]
                return self.payload(200, (HERE / f).read_bytes(), mime + ("; charset=utf-8" if mime.startswith("text/") else ""))
            if path == "/persona/dexgpt-magistrate.png":
                if self.headers.get("Sec-Fetch-Site") not in (None, "none", "same-origin"):
                    return self.json(403, {"error":"Open this portrait in Dex Vox."})
                image = magistrate(app.studio.root)
                if image is None:
                    # No portrait is a normal state, not an error: answer 204 so the page logs nothing and keeps the line art.
                    return self.payload(204, b"", "image/png")
                return self.payload(200, image, "image/png", [("Cross-Origin-Resource-Policy", "same-origin")])
            if path == "/api/health":
                return self.json(200, app.runtime.identity())
            if path == "/api/readiness":
                return self.json(200, app.runtime.readiness())
            if path == "/api/cast":
                return self.json(200, {"cast": cast_list(app.studio.test_voices), "test_voices":app.studio.test_voices, "talk_enabled": bool(app.model), "text_translation_enabled": app.translation.enabled, "mic_enabled": bool(app.whisper), "live_enabled": app.live.backend.enabled, "caption_preview_available": app.live.caption_preview_available, "spoken_roundtable_available": app.spoken_roundtable_available, "spoken_roundtable_replies_available": bool(app.spoken_roundtable_available and app.live.backend.model), "live_requirements":{"model_configured":bool(app.model),"whisper_configured":bool(app.whisper)}, "shelf_enabled": bool(app.studio.shelf), "shelf_url": app.studio.shelf.base if app.studio.shelf else None, "bound":app.studio.shelf.bindings() if app.studio.shelf else {}})
            if path == "/api/scenes":
                counts = app.studio.scene_line_counts()
                return self.json(200, [{**r, "line_count": counts.get(r["id"], 0)} for r in app.studio.scenes()])
            if path.startswith("/api/scene/"):
                return self.json(200, app.studio.scene(path.split("/")[-1]))
            if path.startswith("/api/status/"):
                return self.json(200, app.render_status(path.split("/")[-1]))
            if path.startswith("/shelf-audio/") and app.studio.shelf:
                b=app.studio.shelf.audio(path.split("/")[-1])
                return self.payload(200,b,"audio/wav") if b else self.json(404,{"error":"Clip not found."})
            if path.startswith("/audio/"):
                return self.payload(200, app.studio.wav(path.split("/")[-1]), "audio/wav")
            revision=parse_qs(urlsplit(self.path).query).get("rev",[None])[0]
            if path.startswith("/mix/"):
                return self.payload(200, app.studio.export(path.split("/")[-1],revision), "audio/wav")
            if path.startswith("/export/"):
                sid = path.split("/")[-1]
                return self.payload(200, app.studio.export(sid,revision), "audio/wav",
                                    [("Content-Disposition", 'attachment; filename="dex-vox-scene.wav"')])
            if path.startswith("/finished/"):
                parts = path.strip("/").split("/")
                if len(parts) != 3 or parts[2] not in ("wav","json","srt","vtt"):
                    raise Problem("Choose finished WAV or timing.")
                if self.headers.get("Sec-Fetch-Site") not in (None,"none","same-origin"):
                    return self.json(403, {"error":"Open the Recording Desk to export finishing."})
                if not PACKAGE_SLOT.acquire(blocking=False):
                    return self.json(409, {"error":"Another export is being prepared."})
                try:
                    normalize = parse_qs(urlsplit(self.path).query).get("norm",["0"])[0]
                    if normalize not in ("0","1"):
                        raise Problem("Choose whether to normalize the sample peak.")
                    kind=parts[2]
                    proof,wav=scene_finish(app.studio,parts[1],revision,normalize=="1")
                    mime={"wav":"audio/wav","json":"application/json","srt":"application/x-subrip","vtt":"text/vtt"}[kind]
                    return self.payload(200,wav if kind=="wav" else captions(proof,kind),mime,
                                        [("Content-Disposition", f'attachment; filename="dex-vox-finished.{kind}"')])
                finally:
                    PACKAGE_SLOT.release()
            if path.startswith("/production/"):
                if self.headers.get("Sec-Fetch-Site") not in (None, "none", "same-origin"):
                    return self.json(403, {"error":"Open the Recording Desk to download a production ZIP."})
                if not PACKAGE_SLOT.acquire(blocking=False):
                    return self.json(409, {"error":"Another production ZIP is being prepared."})
                try:
                    with tempfile.TemporaryFile() as package:
                        export_package(app.studio, path.split("/")[-1], revision, package)
                        size = package.tell()
                        package.seek(0)
                        self.start_payload(200,size,"application/zip",
                                           [("Content-Disposition",'attachment; filename="dex-vox-production.zip"')])
                        try:
                            shutil.copyfileobj(package,self.wfile,BLOCK)
                        except (BrokenPipeError, ConnectionResetError):
                            pass
                        return
                finally:
                    PACKAGE_SLOT.release()
            if path.startswith("/captions/"):
                parts=path.strip("/").split("/")
                kinds={"json":"application/json","srt":"application/x-subrip","vtt":"text/vtt"}
                if len(parts)!=3 or parts[2] not in kinds:
                    raise Problem("Choose JSON timing, SRT or WebVTT.")
                _,sid,kind=parts
                scene=app.studio.versioned_scene(sid,revision)
                payload=captions(scene["timing"],kind)
                return self.payload(200,payload,kinds[kind]+"; charset=utf-8",
                                    [("Content-Disposition", f'attachment; filename="dex-vox-scene.{kind}"')])
            return self.json(404, {"error": "Not found."})
        except Problem as e:
            return self.json(400, {"error": str(e)})

    def do_POST(self):
        path = urlsplit(self.path).path
        is_mcp = path == "/mcp"
        if not self.allowed(is_mcp):
            return self.json(403, {"error": "Local origin required."})
        a = self.server.app
        if is_mcp:
            authorization = self.headers.get_all("Authorization", [])
            if (not a.key or len(authorization) != 1
                    or not hmac.compare_digest(authorization[0].encode(), ("Bearer " + a.key).encode())):
                return self.payload(401, headers=[("WWW-Authenticate", "Bearer")])
        if not is_mcp and (self.headers.get("X-Dex-Vox") != "desk" or not path.startswith("/api/")):
            return self.json(403, {"error": "Use the Recording Desk interface."})
        if self.headers.get_content_type() != "application/json":
            return self.json(415, {"error": "JSON required."})
        try:
            n = int(self.headers.get("Content-Length", "0"))
            limit = BODY_LIMITS.get(path, DEFAULT_BODY_LIMIT)
            if not 0 < n <= limit:
                return self.json(413, {"error": "Request too large or empty."})
            request = json.loads(self.rfile.read(n))
            if is_mcp:
                result = a.rpc(request)
                return self.payload(202) if result is None else self.json(200, result)
            if not isinstance(request, dict):
                raise Problem("JSON object required.")
            return self.json(200, a.routes(path, request))
        except (BrokenPipeError, ConnectionResetError):
            return  # A local client may stop after its already-running check returns.
        except VoiceNotReady as e:
            return self.json(409, {"error":str(e),"code":"voice_not_ready"})
        except (Problem, KeyError, TypeError, ValueError, binascii.Error) as e:
            return self.json(400, {"error": str(e) if isinstance(e, Problem) else "Invalid request."})


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--host-port", type=int, default=4298)
    p.add_argument("--dexdiffusion-port", type=int, help="Opt in to the verified DexDiffusion console on this Mac.")
    p.add_argument("--data", type=Path, default=Path.home() / ".dex-vox-cast")
    p.add_argument("--ollama-model", default=None)
    p.add_argument("--cast-config", type=Path, default=None, help="Optional owner-written local character cards.")
    p.add_argument("--whisper-model-dir", type=Path, default=None, help="An existing local MLX Whisper model folder; never downloaded.")
    ns = p.parse_args()
    if ns.whisper_model_dir is not None:
        ns.whisper_model_dir = ns.whisper_model_dir.expanduser().resolve()
        if not (ns.whisper_model_dir / "config.json").is_file():
            p.error("--whisper-model-dir must point to an existing model directory with config.json.")
    if ns.cast_config:
        try: load_cast(ns.cast_config)
        except Problem as e: p.error(str(e))
    key = os.environ.get("DEX_VOX_MCP_KEY", "")
    if key and (len(key) < 32 or not key.isascii() or any(ch.isspace() for ch in key)):
        p.error("DEX_VOX_MCP_KEY needs at least 32 printable non-space ASCII characters.")
    ns.data.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(ns.data / "server.lock", os.O_CREAT | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            p.error("This data directory is already in use by another Desk.")
        with ThreadingHTTPServer(("127.0.0.1", ns.host_port), Handler) as server:
            studio=Studio(ns.data)
            if ns.dexdiffusion_port is not None:
                studio.shelf=Shelf(studio,ns.dexdiffusion_port)
            server.app = App(studio, key, ns.ollama_model, ns.whisper_model_dir)
            print(f"Dex Vox Cast: http://127.0.0.1:{server.server_port}/", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                server.app.close()


if __name__ == "__main__":
    main()
