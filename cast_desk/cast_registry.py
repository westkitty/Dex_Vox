"""Load the public built-in cast metadata, never local voice authority or private profiles."""

import json
from pathlib import Path


REGISTRY_PATH = Path(__file__).with_name("builtin-cast.json")
MAX_REGISTRY_BYTES = 18 * 1024
BUILTIN_CAST_IDS = ("tiger", "dexgpt", "codec", "projector", "mabel")
_TEXT_LIMITS = {"name": 50, "role": 120, "persona": 2400}


class CastRegistryError(ValueError):
    """The checked-in registry is missing or invalid; do not guess a fallback."""


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise CastRegistryError("Built-in cast registry repeats a field.")
        result[key] = value
    return result


def _text(value, limit):
    if (not isinstance(value, str) or not 0 < len(value) <= limit or value != value.strip()
            or any(ord(c) < 32 or ord(c) == 127 for c in value)):
        raise CastRegistryError("Built-in cast registry has invalid text.")
    try:
        value.encode("utf-8")
    except UnicodeError as exc:
        raise CastRegistryError("Built-in cast registry has invalid text.") from exc
    return value


def load_builtin_cast(path=REGISTRY_PATH):
    """Return fresh metadata in stable order from the versioned startup file."""
    try:
        with Path(path).open("rb") as source:
            raw = source.read(MAX_REGISTRY_BYTES + 1)
    except OSError as exc:
        raise CastRegistryError("Could not read the built-in cast registry.") from exc
    if len(raw) > MAX_REGISTRY_BYTES:
        raise CastRegistryError("Built-in cast registry exceeds the size limit.")
    try:
        document = json.loads(raw.decode("utf-8"), object_pairs_hook=_object)
    except CastRegistryError:
        raise
    except (ValueError, RecursionError) as exc:
        raise CastRegistryError("Built-in cast registry must be valid UTF-8 JSON.") from exc
    if (not isinstance(document, dict) or set(document) != {"version", "characters"}
            or type(document["version"]) is not int or document["version"] != 1):
        raise CastRegistryError("Built-in cast registry requires the version 1 schema.")
    cards = document["characters"]
    if not isinstance(cards, list) or len(cards) != len(BUILTIN_CAST_IDS):
        raise CastRegistryError("Built-in cast registry must contain the expected characters.")
    cast = {}
    for expected, row in zip(BUILTIN_CAST_IDS, cards, strict=True):
        if not isinstance(row, dict) or set(row) != {"id", *_TEXT_LIMITS} or row["id"] != expected:
            raise CastRegistryError("Built-in cast registry changed a stable ID, order or metadata field.")
        cast[expected] = {key: _text(row[key], limit) for key, limit in _TEXT_LIMITS.items()}
    return cast
