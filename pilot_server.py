"""Isolated, local-only Pipecat voice pilot. No cloud providers."""
import os
from pathlib import Path
from contextlib import asynccontextmanager
ROOT = Path(__file__).resolve().parent
WHISPER = ROOT / "models/huggingface/hub/models--mlx-community--whisper-small-mlx/snapshots/45f3915923c7a79a5a5b5a7d909d39aeb0e5630e"
KOKORO = ROOT / "models/kokoro"
for p in (WHISPER / "weights.npz", KOKORO / "kokoro-v1.0.onnx", KOKORO / "voices-v1.0.bin"):
    if not p.is_file(): raise SystemExit(f"Missing local model: {p}")
os.environ.update(
    HF_HOME=str(ROOT/"models/huggingface"), HF_HUB_OFFLINE="1",
    HF_HUB_DISABLE_TELEMETRY="1", HF_HUB_DISABLE_IMPLICIT_TOKEN="1",
    TRANSFORMERS_OFFLINE="1", DO_NOT_TRACK="1",
    DEEPGRAM_API_KEY="disabled", GROQ_API_KEY="disabled", CARTESIA_API_KEY="disabled",
    LLM_PROVIDER="ollama", OLLAMA_MODEL="qwen2.5:3b",
    OLLAMA_URL="http://127.0.0.1:11439/v1", STT_MODE="whisper_mlx",
    TTS_PROVIDER="kokoro", WHISPER_MODEL=str(WHISPER),
    KOKORO_VOICE="bm_george", LOG_DIR=str(ROOT/"logs"),
    EXPERIMENT="bigmac-local-pilot",
    SYSTEM_PROMPT="You are a dry, thoughtful conversational companion. Reply naturally in one or two short spoken sentences. No markdown, stage directions, or emoji. Answer the actual question."
)
import time
from fastapi import FastAPI, BackgroundTasks, Request, HTTPException
from fastapi.responses import FileResponse
from pipecat.transports.smallwebrtc.request_handler import SmallWebRTCRequestHandler, SmallWebRTCRequest, ConnectionMode
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport
from pipecat.transports.base_transport import TransportParams
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineTask, PipelineParams
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.processors.aggregators.llm_context import LLMContext
from pipecat.processors.aggregators.llm_response_universal import LLMContextAggregatorPair, LLMUserAggregatorParams
from pipecat.services.kokoro.tts import KokoroTTSService
from pipecat.transcriptions.language import Language
from voice_agent.services import build_stt, build_llm
from voice_agent.metrics.observer import TurnLatencyObserver
import pipecat.services.kokoro.tts as kokoro_module

def deny_download(*args, **kwargs):
    raise RuntimeError("Runtime model download prohibited in offline pilot")
kokoro_module._download_file=deny_download

handler = SmallWebRTCRequestHandler(ice_servers=[],connection_mode=ConnectionMode.SINGLE)
@asynccontextmanager
async def lifespan(app):
    yield
    await handler.close()
app=FastAPI(lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)
@app.get("/")
async def index():
    return FileResponse(ROOT/"pilot_client.html")
@app.get("/health")
async def health():
    return {"status":"ready","model":"qwen2.5:3b","stt":"local whisper","tts":"local kokoro","ice_servers":[]}

async def run_session(connection):
    transport=SmallWebRTCTransport(webrtc_connection=connection,params=TransportParams(audio_in_enabled=True,audio_out_enabled=True))
    stt=build_stt("whisper_mlx")
    llm=build_llm()
    tts=KokoroTTSService(model_path=str(KOKORO/"kokoro-v1.0.onnx"),voices_path=str(KOKORO/"voices-v1.0.bin"),
        settings=KokoroTTSService.Settings(voice="bm_george",language=Language.EN_GB,speed=1.1))
    ctx=LLMContext([{"role":"system","content":os.environ["SYSTEM_PROMPT"]}])
    agg=LLMContextAggregatorPair(ctx,user_params=LLMUserAggregatorParams(
        vad_analyzer=SileroVADAnalyzer(params=VADParams(stop_secs=0.2))))
    pipe=Pipeline([transport.input(),stt,agg.user(),llm,tts,transport.output(),agg.assistant()])
    task=PipelineTask(pipe,params=PipelineParams(enable_metrics=True,enable_usage_metrics=True,allow_interruptions=True),
      observers=[TurnLatencyObserver(ROOT/"logs"/f"pilot-{time.time_ns()}.jsonl",label="bigmac-local-pilot",output_latency=lambda:0.0,
        settings={"stt":"whisper_mlx","llm":"qwen2.5:3b","tts":"kokoro-onnx"})])
    @transport.event_handler("on_client_disconnected")
    async def disconnected(transport,client):
        await task.cancel()
    await PipelineRunner(handle_sigint=False).run(task)

@app.post("/api/offer")
async def offer(request: SmallWebRTCRequest, incoming: Request, background_tasks: BackgroundTasks):
    origin=incoming.headers.get("origin")
    if origin and origin not in {"http://127.0.0.1:17860","http://localhost:17860"}:
        raise HTTPException(status_code=403,detail="Local browser origin required")
    async def callback(connection):
        background_tasks.add_task(run_session,connection)
    return await handler.handle_web_request(request=request,webrtc_connection_callback=callback)

if __name__=="__main__":
    import uvicorn
    uvicorn.run(app,host="127.0.0.1",port=17860,log_level="info")
