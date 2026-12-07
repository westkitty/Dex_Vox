"""Environment-driven settings."""

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

DEEPGRAM_API_KEY = os.environ["DEEPGRAM_API_KEY"]
GROQ_API_KEY = os.environ["GROQ_API_KEY"]
CARTESIA_API_KEY = os.environ["CARTESIA_API_KEY"]

# Defaults can be overridden from .env without code changes.
GROQ_MODEL = os.getenv("GROQ_MODEL", "qwen/qwen3.8-27b")
GROQ_REASONING_EFFORT = os.getenv("GROQ_REASONING_EFFORT") or None  # gpt-oss models only

# LLM_PROVIDER: "groq" (hosted) or "ollama" (any OpenAI-compatible local server).
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "groq")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:3b")
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434/v1")
LLM_NAME = OLLAMA_MODEL if LLM_PROVIDER == "ollama" else GROQ_MODEL

# Local speech models (optional "local" extra): MLX Whisper STT and Kokoro TTS.
WHISPER_MODEL = os.getenv("WHISPER_MODEL", "mlx-community/whisper-small-mlx")
KOKORO_VOICE = os.getenv("KOKORO_VOICE", "af_heart")

# TTS_PROVIDER: "cartesia", "deepgram", "groq" or "kokoro" (local), each with its own voice.
TTS_PROVIDER = os.getenv("TTS_PROVIDER", "cartesia")
CARTESIA_VOICE_ID = os.getenv("CARTESIA_VOICE_ID", "71a7ad14-091c-4e8e-a314-022ece01c121")
DEEPGRAM_TTS_VOICE = os.getenv("DEEPGRAM_TTS_VOICE", "aura-2-helena-en")
GROQ_TTS_VOICE = os.getenv("GROQ_TTS_VOICE", "autumn")

LOG_DIR = Path(os.getenv("LOG_DIR", "logs"))


def _optional_int(name: str) -> int | None:
    value = os.getenv(name)
    return int(value) if value else None


# PortAudio device indices (see scripts/audio_devices.py); None = system default.
INPUT_DEVICE_INDEX = _optional_int("INPUT_DEVICE_INDEX")
OUTPUT_DEVICE_INDEX = _optional_int("OUTPUT_DEVICE_INDEX")

# STT_MODE: "nova" (Deepgram streaming STT with local VAD + turn detection), "flux" (Deepgram
# Flux, which detects turns itself), "cartesia" (Cartesia's turn-based STT, also server-side
# turn detection), or the "_eager" variants that start the LLM on an early end-of-turn guess.
# Every mode except "nova" ignores TURN_STOP.
STT_MODE = os.getenv("STT_MODE", "nova")

# Deepgram endpointing in ms: silence before it finalizes a segment. Unset uses Deepgram's
# short default, which can split one sentence into several finals.
DEEPGRAM_ENDPOINTING_MS = _optional_int("DEEPGRAM_ENDPOINTING_MS")

# Turn-taking. TURN_STOP is "smart_turn" (model-based end-of-turn) or "speech_timeout"
# (fixed wait after VAD stop). EXPERIMENT labels this run's records for comparison.
VAD_STOP_SECS = float(os.getenv("VAD_STOP_SECS", "0.2"))
TURN_STOP = os.getenv("TURN_STOP", "smart_turn")
USER_SPEECH_TIMEOUT = float(os.getenv("USER_SPEECH_TIMEOUT", "0.6"))
EXPERIMENT = os.getenv("EXPERIMENT", "")

SYSTEM_PROMPT = os.getenv(
    "SYSTEM_PROMPT",
    "You are a voice assistant in a spoken conversation. Reply in one or two short "
    "sentences, in plain spoken language: no markdown, lists, or emoji.",
)
