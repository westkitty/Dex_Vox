"""Offline, recording-free startup check shared by the PCM voice pilots."""
from pathlib import Path


def warm_whisper(model_path, *, transcribe=None):
    """Exercise the pinned local MLX model with one second of 16 kHz silence.

    This startup check never opens a mic, creates a WAV, or uses a repository
    name as a model locator. A transcript is not needed to prove initialization.
    """
    model = Path(model_path).expanduser()
    for filename in ("config.json", "weights.npz"):
        asset = model / filename
        if not asset.is_file() or asset.stat().st_size == 0:
            raise RuntimeError(f"Missing or empty local Whisper asset: {asset}")
    if transcribe is None:
        try:
            from mlx_whisper import transcribe
        except ImportError as error:
            raise RuntimeError("Install MLX Whisper in the pilot's local Python environment.") from error
    import numpy as np

    try:
        transcribe(np.zeros(16_000, dtype=np.float32), path_or_hf_repo=str(model.resolve()),
                   language="en", condition_on_previous_text=False, verbose=None)
    except Exception as error:
        raise RuntimeError("Local Whisper failed its offline startup check.") from error
