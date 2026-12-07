import asyncio, threading, time
from concurrent.futures import ThreadPoolExecutor
import numpy as np
from pipecat.services.tts_service import TTSService
from pipecat.services.settings import TTSSettings
from pipecat.transcriptions.language import Language
from pipecat.frames.frames import TTSAudioRawFrame, ErrorFrame
EXEC=ThreadPoolExecutor(max_workers=1,thread_name_prefix="local-mlx-voice")
MODEL=None

def generate(text):
    for result in MODEL.generate(text=text,voice="bm_george",speed=1.1,lang_code="b",stream=True):
        if result.sample_rate!=24000:raise ValueError("Unexpected audio rate")
        a=np.asarray(result.audio,dtype=np.float32).reshape(-1)
        if a.size:yield (np.clip(a,-1,1)*32767).astype("<i2").tobytes()

def _warm():
    global MODEL
    import spacy
    if not spacy.util.is_package("en_core_web_sm"):raise RuntimeError("Missing offline English model")
    def no_download(*a,**k):raise RuntimeError("Runtime download disabled")
    spacy.cli.download=no_download
    from mlx_audio.tts.utils import load_model
    MODEL=load_model("mlx-community/Kokoro-82M-bf16")
    for pcm in generate("Ready."):pass

async def warm_mlx():
    await asyncio.get_running_loop().run_in_executor(EXEC,_warm)

class MLXKokoroTTS(TTSService):
    def __init__(self):
        super().__init__(settings=TTSSettings(model="kokoro-82m-bf16",voice="bm_george",language=Language.EN_GB),sample_rate=24000,push_start_frame=True,push_stop_frames=True)
    def can_generate_metrics(self):return True
    async def run_tts(self,text,context_id):
        loop=asyncio.get_running_loop()
        queue=asyncio.Queue()
        stop=threading.Event()
        def emit(kind,value):
            if not stop.is_set():loop.call_soon_threadsafe(queue.put_nowait,(kind,value))
        def worker():
            try:
                for pcm in generate(text):
                    if stop.is_set():break
                    emit("audio",pcm)
            except Exception as e:emit("error",str(e))
            finally:emit("done",None)
        await self.start_tts_usage_metrics(text)
        loop.run_in_executor(EXEC,worker)
        first=True
        try:
            while True:
                kind,value=await queue.get()
                if kind=="done":break
                if kind=="error":
                    yield ErrorFrame(error=value)
                    break
                if first:
                    await self.stop_ttfb_metrics()
                    first=False
                yield TTSAudioRawFrame(audio=value,sample_rate=24000,num_channels=1,context_id=context_id)
        finally:stop.set()
