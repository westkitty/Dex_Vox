"""Optional push-to-talk using an existing local MLX Whisper directory."""
import io
import subprocess
import sys
import tempfile
import wave
from pathlib import Path
from .studio import Problem, dialogue


def transcribe(raw, model_dir):
    if model_dir is None:
        raise Problem("Push-to-talk is not configured.")
    if not raw or len(raw) > 2_000_000:
        raise Problem("Record a short utterance, at most 20 seconds.")
    # Decode out of process, with bounded duration, bytes, and wall time.
    try:
        p = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
                           "-protocol_whitelist", "pipe", "-i", "pipe:0", "-t", "20", "-ar",
                           "16000", "-ac", "1", "-f", "s16le", "pipe:1"], input=raw,
                           capture_output=True, timeout=12, check=True)
        if len(p.stdout) < 3200 or len(p.stdout) > 640000 or len(p.stdout) % 2:
            raise Problem("No usable microphone audio was recorded.")
        with tempfile.TemporaryDirectory(prefix="dex-vox-mic-") as t:
            target = Path(t) / "mic.wav"
            with wave.open(str(target), "wb") as w:
                w.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                w.writeframes(p.stdout)
            p = subprocess.run([sys.executable, "-c",
                                "import mlx_whisper,sys; print(mlx_whisper.transcribe(sys.argv[1], path_or_hf_repo=sys.argv[2], language='en', condition_on_previous_text=False)['text'])",
                                str(target), str(model_dir)], capture_output=True, timeout=45, check=True)
            return dialogue(p.stdout.decode("utf-8").splitlines()[-1])
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired, IndexError, UnicodeError) as e:
        raise Problem("Local transcription did not complete. You can still type the turn.") from e
