"""Provider factories: one place that maps configuration to pipecat services."""

from pipecat.services.cartesia.tts import CartesiaTTSService
from pipecat.services.cartesia.turns.stt import CartesiaTurnsSTTService
from pipecat.services.deepgram.flux.stt import DeepgramFluxSTTService
from pipecat.services.deepgram.stt import DeepgramSTTService
from pipecat.services.deepgram.tts import DeepgramTTSService
from pipecat.services.groq.llm import GroqLLMService
from pipecat.services.groq.tts import GroqTTSService
from pipecat.services.llm_service import LLMService
from pipecat.services.stt_service import STTService
from pipecat.services.tts_service import TTSService

from voice_agent import config

STT_MODES = ("nova", "flux", "flux_eager", "cartesia", "cartesia_eager", "whisper_mlx")
LLM_PROVIDERS = ("groq", "ollama")
TTS_PROVIDERS = ("cartesia", "deepgram", "groq", "kokoro")


def build_stt(mode: str) -> STTService:
    key = config.DEEPGRAM_API_KEY
    if mode == "nova":
        settings = DeepgramSTTService.Settings()
        if config.DEEPGRAM_ENDPOINTING_MS is not None:
            settings.endpointing = config.DEEPGRAM_ENDPOINTING_MS
        return DeepgramSTTService(api_key=key, settings=settings)
    if mode in ("flux", "flux_eager"):
        return DeepgramFluxSTTService(api_key=key, enable_eager_end_of_turn=mode == "flux_eager")
    if mode in ("cartesia", "cartesia_eager"):
        return CartesiaTurnsSTTService(
            api_key=config.CARTESIA_API_KEY, enable_eager_end_of_turn=mode == "cartesia_eager"
        )
    if mode == "whisper_mlx":
        from pipecat.services.whisper.stt import WhisperSTTServiceMLX  # needs the "local" extra

        return WhisperSTTServiceMLX(
            settings=WhisperSTTServiceMLX.Settings(model=config.WHISPER_MODEL)
        )
    raise ValueError(f"STT_MODE must be one of {STT_MODES}, got {mode!r}")


def build_llm() -> LLMService:
    if config.LLM_PROVIDER == "ollama":
        from pipecat.services.ollama.llm import OLLamaLLMService

        return OLLamaLLMService(
            base_url=config.OLLAMA_URL, settings=OLLamaLLMService.Settings(model=config.OLLAMA_MODEL)
        )
    if config.LLM_PROVIDER != "groq":
        raise ValueError(f"LLM_PROVIDER must be one of {LLM_PROVIDERS}, got {config.LLM_PROVIDER!r}")
    return GroqLLMService(
        api_key=config.GROQ_API_KEY,
        settings=GroqLLMService.Settings(
            model=config.GROQ_MODEL, reasoning_effort=config.GROQ_REASONING_EFFORT
        ),
    )


def build_tts(provider: str) -> TTSService:
    if provider == "cartesia":
        return CartesiaTTSService(
            api_key=config.CARTESIA_API_KEY,
            settings=CartesiaTTSService.Settings(voice=config.CARTESIA_VOICE_ID),
        )
    if provider == "deepgram":
        return DeepgramTTSService(
            api_key=config.DEEPGRAM_API_KEY,
            settings=DeepgramTTSService.Settings(voice=config.DEEPGRAM_TTS_VOICE),
        )
    if provider == "groq":
        return GroqTTSService(
            api_key=config.GROQ_API_KEY,
            settings=GroqTTSService.Settings(voice=config.GROQ_TTS_VOICE),
        )
    if provider == "kokoro":
        from pipecat.services.kokoro.tts import KokoroTTSService  # needs the "local" extra

        return KokoroTTSService(settings=KokoroTTSService.Settings(voice=config.KOKORO_VOICE))
    raise ValueError(f"TTS_PROVIDER must be one of {TTS_PROVIDERS}, got {provider!r}")
