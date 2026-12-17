"""Local PCM WebSocket transport for the existing Pipecat pilot."""
import os, time
from contextlib import asynccontextmanager
from pathlib import Path
from pilot_startup import warm_whisper
ROOT=Path(__file__).resolve().parent
# The initial WebRTC experiment provides the existing local-only environment and pinned models.
import pilot_server as baseline
from fastapi import FastAPI,WebSocket
from fastapi.responses import FileResponse
from pipecat.serializers.base_serializer import FrameSerializer
from pipecat.frames.frames import InputAudioRawFrame,OutputAudioRawFrame,InterruptionFrame
from pipecat.transports.websocket.fastapi import FastAPIWebsocketParams,FastAPIWebsocketTransport
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineTask,PipelineParams
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair,LLMUserAggregatorParams
from pilot_mlx_tts import MLXKokoroTTS, warm_mlx
from voice_agent.services import build_stt,build_llm
from voice_agent.metrics.observer import TurnLatencyObserver

class PCMSerializer(FrameSerializer):
    async def serialize(self,frame):
        if isinstance(frame,InterruptionFrame):return "clear"
        if isinstance(frame,OutputAudioRawFrame):
            if frame.sample_rate!=24000 or frame.num_channels!=1:
                raise RuntimeError("Unexpected output audio format")
            return frame.audio
        return None
    async def deserialize(self,data):
        if isinstance(data,bytes) and 0<len(data)<=64000 and len(data)%2==0:
            return InputAudioRawFrame(audio=data,sample_rate=16000,num_channels=1)
        return None

@asynccontextmanager
async def lifespan(app):
    print("WARMING_LOCAL_MODELS",flush=True)
    warm_whisper(baseline.WHISPER)
    await warm_mlx()
    print("MODELS_WARM",flush=True)
    yield
app=FastAPI(lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)
ORIGINS=["http://127.0.0.1:17860","http://localhost:17860"]
active=False
@app.get("/")
async def index():return FileResponse(ROOT/"pilot_ws_client.html")
@app.get("/health")
async def health():return {"status":"ready","transport":"pcm-websocket","model":"qwen2.5:3b","stt":"local whisper","tts":"local mlx kokoro","cloud":False}
@app.websocket("/voice")
async def voice(ws:WebSocket):
    global active
    if active or ws.headers.get("origin") not in ORIGINS:
        await ws.close(code=1008);return
    active=True
    try:
        # Accept must sit inside the try: a failed handshake still has to
        # clear the active flag or every later connection is refused.
        await ws.accept()
        stt=build_stt("whisper_mlx")
        llm=build_llm()
        tts=MLXKokoroTTS()
        transport=FastAPIWebsocketTransport(websocket=ws,params=FastAPIWebsocketParams(
            audio_in_enabled=True,audio_out_enabled=True,audio_in_sample_rate=16000,audio_out_sample_rate=24000,
            audio_in_channels=1,audio_out_channels=1,serializer=PCMSerializer(),allowed_origins=ORIGINS,add_wav_header=False))
        ctx=LLMContext([{"role":"system","content":os.environ["SYSTEM_PROMPT"]}])
        agg=LLMContextAggregatorPair(ctx,user_params=LLMUserAggregatorParams(vad_analyzer=SileroVADAnalyzer(params=VADParams(stop_secs=.2))))
        pipe=Pipeline([transport.input(),stt,agg.user(),llm,tts,transport.output(),agg.assistant()])
        task=PipelineTask(pipe,params=PipelineParams(audio_in_sample_rate=16000,audio_out_sample_rate=24000,
            enable_metrics=True,enable_usage_metrics=True,allow_interruptions=True),
            observers=[TurnLatencyObserver(ROOT/"logs"/f"mlx-ws-{time.time_ns()}.jsonl",label="bigmac-pcm-pilot",output_latency=lambda:0.0,
                settings={"stt":"whisper_mlx","llm":"qwen2.5:3b","tts":"kokoro-mlx"})])
        @transport.event_handler("on_client_connected")
        async def connected(transport,websocket):
            await websocket.send_text("ready")
        @transport.event_handler("on_client_disconnected")
        async def disconnected(transport,websocket):
            await task.cancel()
        await PipelineRunner(handle_sigint=False).run(task)
    finally:
        active=False
        try:await ws.close()
        except Exception:pass
if __name__=="__main__":
    import uvicorn
    uvicorn.run(app,host="127.0.0.1",port=17860,log_level="info",timeout_graceful_shutdown=3)
