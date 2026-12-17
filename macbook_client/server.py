"""Private native client variant of the existing Pipecat PCM pilot."""
import asyncio, hmac, json, os, re, sqlite3, uuid
from contextlib import asynccontextmanager
from pathlib import Path
from pilot_startup import warm_whisper
from fastapi import FastAPI, WebSocket
from fastapi.responses import FileResponse
from loguru import logger
import sys
logger.remove()
logger.add(sys.stderr,level="WARNING")
from pipecat.frames.frames import (InputAudioRawFrame,OutputAudioRawFrame,InterruptionFrame,
    LLMFullResponseStartFrame,LLMFullResponseEndFrame,LLMTextFrame,TranscriptionFrame,LLMContextFrame,
    OutputTransportMessageFrame,TTSAudioRawFrame,ErrorFrame)
from pipecat.processors.frame_processor import FrameProcessor, FrameDirection
from pilot_mlx_server import (baseline,FrameSerializer,FastAPIWebsocketParams,FastAPIWebsocketTransport,
    Pipeline,PipelineTask,PipelineRunner,PipelineParams,SileroVADAnalyzer,VADParams,LLMContext,
    LLMContextAggregatorPair,LLMUserAggregatorParams,build_stt,build_llm,MLXKokoroTTS,warm_mlx)
from pilot_mlx_tts import generate,EXEC
import threading, concurrent.futures
ROOT=Path(__file__).resolve().parents[1]
ORIGINS=["http://127.0.0.1:17860","http://localhost:17860"]
PROTOCOL="tiger-pcm-v2"
TOKEN=os.environ.get("TIGER_NATIVE_TOKEN","")
profile_path = ROOT / ".local" / "character-profile.txt"
PROFILE = profile_path.read_text() if profile_path.is_file() else (ROOT / "character-profile.example.txt").read_text()
state_dir = ROOT / ".local"
state_dir.mkdir(mode=0o700, exist_ok=True)
DB = state_dir / "sessions.sqlite3"
CANON_VERSION = "user-local" if profile_path.is_file() else "diagnostic-example"
def history(sid):
    if not sid:return []
    with sqlite3.connect(DB) as db:
        db.execute("CREATE TABLE IF NOT EXISTS turns (session TEXT, turn TEXT, user TEXT, assistant TEXT, heard INTEGER, canon TEXT, PRIMARY KEY(session,turn))")
        db.execute("CREATE TABLE IF NOT EXISTS interrupted (session TEXT, turn TEXT, PRIMARY KEY(session,turn))")
        rows=db.execute("SELECT user,assistant,heard FROM turns WHERE session=? AND NOT EXISTS (SELECT 1 FROM interrupted WHERE interrupted.session=turns.session AND interrupted.turn=turns.turn) ORDER BY rowid DESC LIMIT 6",(sid,)).fetchall()
    out=[]
    for u,a,h in reversed(rows):
        if u:out.append({"role":"user","content":u[:500]})
        if a and h:out.append({"role":"assistant","content":a[:500]})
    return out

class BoundedKokoro(MLXKokoroTTS):
    async def run_tts(self,text,context_id):
        loop=asyncio.get_running_loop(); q=asyncio.Queue(maxsize=8); stop=threading.Event()
        def emit(kind,value=None):
            if stop.is_set():return False
            future=asyncio.run_coroutine_threadsafe(q.put((kind,value)),loop)
            while not stop.is_set():
                try:future.result(.12);return True
                except concurrent.futures.TimeoutError:pass
            future.cancel();return False
        def work():
            try:
                for audio in generate(text):
                    if not emit("pcm",audio):return
            except Exception:
                emit("failed")
            finally:emit("end")
        loop.run_in_executor(EXEC,work);first=True
        try:
            while True:
                kind,a=await q.get()
                if kind=="end":break
                if kind=="failed":yield ErrorFrame("Local speech synthesis failed");break
                if first:await self.stop_ttfb_metrics();first=False
                yield TTSAudioRawFrame(audio=a,sample_rate=24000,num_channels=1,context_id=context_id)
        finally:stop.set()

class Wire(FrameSerializer):
    def __init__(self,events,sid):
        super().__init__();self.events=events;self.sid=sid;self.turn=0;self.n=0;self.pending={};self.prefix=uuid.uuid4().hex;self.active_reply=False;self.prune=False
    def record(self,key,u="",a="",heard=False):
        if not self.sid:return
        try:
            with sqlite3.connect(DB) as db:
                db.execute("INSERT INTO turns VALUES(?,?,?,?,?,?) ON CONFLICT(session,turn) DO UPDATE SET assistant=CASE WHEN excluded.heard THEN excluded.assistant ELSE turns.assistant END,heard=MAX(turns.heard,excluded.heard)",(self.sid,key,u[:1600],a[:2200],int(heard),CANON_VERSION))
        except sqlite3.Error:logger.warning("Private session store write failed")
    async def serialize(self,frame):
        if isinstance(frame,InterruptionFrame):
            if self.active_reply:
                self.active_reply=False;self.prune=True
                if self.sid:
                    try:
                        with sqlite3.connect(DB) as db:
                            db.execute("INSERT OR IGNORE INTO interrupted VALUES (?,?)",(self.sid,f"{self.prefix}:{self.turn}"))
                    except sqlite3.Error:logger.warning("Could not mark interrupted session turn")
            self.n=0
            return "clear"
        if isinstance(frame,OutputAudioRawFrame):
            if frame.sample_rate!=24000 or frame.num_channels!=1 or len(frame.audio)%2:raise RuntimeError("Invalid outgoing PCM")
            self.n+=len(frame.audio)
            return frame.audio
        if not self.events or not isinstance(frame,OutputTransportMessageFrame):return None
        payload=dict(frame.message);state=payload["state"]
        if state=="thinking":
            self.turn+=1; self.n=0;self.active_reply=True
            self.record(f"{self.prefix}:{self.turn}",payload.get("heard",""))
        if state=="drained":
            self.active_reply=False
            if not self.n:return None
            payload["bytes"]=self.n
            self.pending[self.turn]=(payload.get("heard",""),payload.get("text",""),self.n)
            while len(self.pending)>4:self.pending.pop(next(iter(self.pending)))
        payload["turn"]=self.turn
        return json.dumps(payload,ensure_ascii=False,separators=(",",":"))
    async def deserialize(self,data):
        if isinstance(data,bytes) and 0<len(data)<=64000 and len(data)%2==0:
            return InputAudioRawFrame(audio=data,sample_rate=16000,num_channels=1)
        if self.events and isinstance(data,str) and len(data)<180:
            try:
                m=json.loads(data)
                if not isinstance(m,dict):return None
                if m.get("action")=="interrupt":return InterruptionFrame()
                if m.get("action")=="ack" and type(m.get("turn")) is int and type(m.get("bytes")) is int:
                    item=self.pending.get(m["turn"])
                    if item and item[2]==m["bytes"]:
                        u,a,_=self.pending.pop(m["turn"]);self.record(f"{self.prefix}:{m['turn']}",u,a,True)
            except (ValueError,TypeError):pass
        return None

class Cue(FrameProcessor):
    def __init__(self):super().__init__();self.user="";self.text=[];self.epoch=0
    def update(self,frame):
        if isinstance(frame,InterruptionFrame):self.epoch+=1;self.text=[]
        if isinstance(frame,TranscriptionFrame):self.user=frame.text[:1600]
        if isinstance(frame,LLMFullResponseStartFrame):self.text=[]
        if isinstance(frame,LLMTextFrame) and len(self.text)<400:self.text.append(frame.text)
class CurrentTurn(FrameProcessor):
    def __init__(self,wire):super().__init__();self.wire=wire
    async def process_frame(self,f,d):
        await super().process_frame(f,d)
        if d==FrameDirection.DOWNSTREAM and isinstance(f,LLMContextFrame) and self.wire.prune:
            self.wire.prune=False
            messages=f.context.get_messages()
            user=[i for i,m in enumerate(messages) if isinstance(m,dict) and m.get("role")=="user"]
            if len(user)>1:
                # Forget the unresolved request in this generation, not earlier delivered turns.
                f.context.set_messages([*messages[:user[-2]],*messages[user[-1]:]])
        await self.push_frame(f,d)
class Observe(FrameProcessor):
    def __init__(self,cues,input_side=False):super().__init__();self.cues=cues;self.input_side=input_side
    async def process_frame(self,f,d):
        await super().process_frame(f,d)
        wanted=(TranscriptionFrame,InterruptionFrame) if self.input_side else (LLMFullResponseStartFrame,LLMTextFrame)
        if d==FrameDirection.DOWNSTREAM and isinstance(f,wanted):self.cues.update(f)
        await self.push_frame(f,d)
class Completion(FrameProcessor):
    def __init__(self,cues):super().__init__();self.cues=cues;self.epoch=-1;self.user=""
    async def process_frame(self,f,d):
        await super().process_frame(f,d)
        if d==FrameDirection.DOWNSTREAM:
            if isinstance(f,LLMFullResponseStartFrame):
                self.epoch=self.cues.epoch;self.user=self.cues.user
                await self.push_frame(OutputTransportMessageFrame(message={"state":"thinking","heard":self.user}),d)
            elif isinstance(f,LLMFullResponseEndFrame) and self.epoch==self.cues.epoch:
                await self.push_frame(OutputTransportMessageFrame(message={"state":"drained","heard":self.user,"text":"".join(self.cues.text)[:2200]}),d)
        await self.push_frame(f,d)

@asynccontextmanager
async def warm(app):
    warm_whisper(baseline.WHISPER)
    await warm_mlx()
    yield
app=FastAPI(lifespan=warm,docs_url=None,redoc_url=None,openapi_url=None)
active=False
@app.get("/")
async def index():return FileResponse(ROOT/"pilot_ws_client.html")
@app.get("/health")
async def health():return {"status":"ready","protocol":PROTOCOL,"voice":"Kokoro bm_george — diagnostic, not approved Tiger","model":"qwen2.5:3b","cloud":False}
@app.websocket("/voice")
async def voice(ws:WebSocket):
    global active
    native=ws.headers.get("x-tiger-native")
    sid=ws.headers.get("x-tiger-session","") if native else ""
    if active or ws.headers.get("origin") not in ORIGINS or (
        TOKEN and ws.query_params.get("events")=="1" and (not native or not hmac.compare_digest(native,TOKEN))) or (
        native and (not TOKEN or not hmac.compare_digest(native,TOKEN) or not re.fullmatch(r"[0-9a-f-]{36}",sid))):
        await ws.close(code=1008);return
    active=True
    try:
        # Accept must sit inside the try: a failed handshake still has to
        # clear the active flag or every later connection is refused.
        await ws.accept()
        try:past=history(sid)
        except sqlite3.Error:past=[]
        wire=Wire(ws.query_params.get("events")=="1",sid)
        t=FastAPIWebsocketTransport(websocket=ws,params=FastAPIWebsocketParams(
            audio_in_enabled=True,audio_out_enabled=True,audio_in_sample_rate=16000,audio_out_sample_rate=24000,
            audio_in_channels=1,audio_out_channels=1,serializer=wire,allowed_origins=ORIGINS,add_wav_header=False))
        if ws.query_params.get("fixture")=="1" and not TOKEN:
            prompt="Answer directly and truthfully in a spoken sentence. For this regression, use the exact words requested or answer a factual question briefly."
        else:prompt="Fictional voice conversation, not real powers. No markdown or spoken stage directions. Prioritize this source-grounded contract:"+PROFILE
        ctx=LLMContext([{"role":"system","content":prompt},*past])
        agg=LLMContextAggregatorPair(ctx,user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer(params=VADParams(stop_secs=.2))))
        cues=Cue()
        pipe=Pipeline([t.input(),build_stt("whisper_mlx"),Observe(cues,True),agg.user(),CurrentTurn(wire),build_llm(),Observe(cues),BoundedKokoro(),Completion(cues),t.output(),agg.assistant()])
        # Distinct observers share state; only the input observer should reset the epoch.
        task=PipelineTask(pipe,params=PipelineParams(audio_in_sample_rate=16000,audio_out_sample_rate=24000,
            enable_metrics=False,enable_usage_metrics=False,allow_interruptions=True))
        @t.event_handler("on_client_connected")
        async def connected(transport,websocket):await websocket.send_text("ready")
        @t.event_handler("on_client_disconnected")
        async def disconnected(transport,websocket):await task.cancel()
        await PipelineRunner(handle_sigint=False).run(task)
    finally:
        active=False
        try:await ws.close()
        except Exception:pass

if __name__=="__main__":
    import uvicorn
    uvicorn.run(app,host="127.0.0.1",port=17860,log_level="warning",timeout_graceful_shutdown=3)
