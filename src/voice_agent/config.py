"""Environment-driven settings.

Local modes must import and run without any cloud credentials: the three
hosted-provider keys are optional at import time, and a provider factory
fails only when a hosted service is actually selected without its key.
"""

import os

try:  # python-dotenv is a declared dependency but must not gate a bare import.
    from dotenv import load_dotenv
except ImportError:
    load_dotenv = None

if load_dotenv is not None:
    load_dotenv()

# Optional hosted-provider keys ("" = unset). Local modes — whisper_mlx STT,
# kokoro TTS and the ollama LLM — never read them.
DEEPGRAM_API_KEY = os.getenv("DEEPGRAM_API_KEY", "")
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "")
CARTESIA_API_KEY = os.getenv("CARTESIA_API_KEY", "")

# Defaults can be overridden from .env without code changes.
GROQ_MODEL = os.getenv("GROQ_MODEL", "qwen/qwen3.8-27b")
GROQ_REASONING_EFFORT = os.getenv("GROQ_REASONING_EFFORT") or None  # gpt-oss models only

# LLM_PROVIDER: "groq" (hosted) or "ollama" (any OpenAI-compatible local server).
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "groq")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen2.5:3b")
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434/v1")

# Local speech models (optional "local" extra): MLX Whisper STT and Kokoro TTS.
WHISPER_MODEL = os.getenv("WHISPER_MODEL", "mlx-community/whisper-small-mlx")
KOKORO_VOICE = os.getenv("KOKORO_VOICE", "af_heart")

CARTESIA_VOICE_ID = os.getenv("CARTESIA_VOICE_ID", "71a7ad14-091c-4e8e-a314-022ece01c121")
DEEPGRAM_TTS_VOICE = os.getenv("DEEPGRAM_TTS_VOICE", "aura-2-helena-en")
GROQ_TTS_VOICE = os.getenv("GROQ_TTS_VOICE", "autumn")

# Deepgram endpointing in ms: silence before it finalizes a segment. Unset uses
# Deepgram's short default, which can split one sentence into several finals.
DEEPGRAM_ENDPOINTING_MS = os.getenv("DEEPGRAM_ENDPOINTING_MS")
DEEPGRAM_ENDPOINTING_MS = int(DEEPGRAM_ENDPOINTING_MS) if DEEPGRAM_ENDPOINTING_MS else None
