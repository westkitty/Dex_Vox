"""Internal local engine seams; no plugin loading, network options or fallbacks."""
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from threading import Event
from typing import Protocol

from .model_stream import stream_chat
from .studio import Studio


class LocalRecognition(Protocol):
    def __call__(self, pcm: bytes, model_path: Path | str, /) -> str: ...


class HintedRecognition(Protocol):
    def __call__(self, pcm: bytes, model_path: Path | str, spelling: tuple[str, ...], /) -> str: ...


class LocalLanguageStream(Protocol):
    def __call__(self, payload: dict, stop: Event, /) -> Iterator[str]: ...


class ExactVoiceRender(Protocol):
    def __call__(self, speaker: str, spoken: str, approved_binding: dict, stop: Event, /) -> bytes: ...


class ObservedVoiceRender(Protocol):
    def __call__(self, speaker: str, spoken: str, approved_binding: dict, stop: Event,
                 on_phase: Callable[[str], None], /) -> bytes: ...


@dataclass(frozen=True, slots=True)
class LiveEnginePorts:
    """Callables selected by the host or its isolated tests, never by clients.

    The live backend, not a port, owns user/session policy, concurrency and
    approval+pinned-voice checks. A port takes already-admitted input; the
    language and render ports also honor the original stop event.
    """
    recognize: LocalRecognition
    stream: LocalLanguageStream
    render_exact: ExactVoiceRender
    recognize_hinted: HintedRecognition | None = None
    render_observed: ObservedVoiceRender | None = None


def _recognize_mlx(pcm, model_path, spelling=()):
    # Preserve lazy imports: a conversation with text alone needs neither here.
    import numpy as np
    import mlx_whisper

    audio = np.frombuffer(pcm, dtype="<i2").astype("float32") / 32768
    hints = {"initial_prompt": ", ".join(spelling)} if spelling else {}
    result = mlx_whisper.transcribe(audio, path_or_hf_repo=str(model_path),
                                    language="en", condition_on_previous_text=False, verbose=None, **hints)
    return str(result.get("text", "")).strip()


def local_engine_ports(studio: Studio) -> LiveEnginePorts:
    def loopback_model(payload, stop):
        return stream_chat(payload, stop)

    def exact_shelf_voice(speaker, spoken, approved_binding, stop):
        # Shelf still validates the original profile/fingerprint/engine and
        # its render receipt; the adapter neither substitutes nor retries.
        return studio.shelf.render(speaker, spoken, approved_binding, stop=stop)

    def observed_shelf_voice(speaker, spoken, approved_binding, stop, on_phase):
        return studio.shelf.render(speaker, spoken, approved_binding, stop=stop, on_phase=on_phase)

    return LiveEnginePorts(_recognize_mlx, loopback_model, exact_shelf_voice,
                           recognize_hinted=_recognize_mlx, render_observed=observed_shelf_voice)
