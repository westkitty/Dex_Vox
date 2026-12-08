"""Synthetic multi-speaker scene and independent checks for the actual downloaded ZIP."""
import hashlib
import json
from pathlib import Path
import random
import sqlite3
import sys
from http.server import ThreadingHTTPServer
from zipfile import ZipFile

from cast_desk.server import App, Handler
from cast_desk.studio import Studio, canonical_wav

TITLE = "Production ZIP fixture"
SPEAKERS = ("dexgpt", "codec", "projector", "mabel")
RATE = 24_000
N = 12


def lines():
    for i in range(N):
        samples = 17 * RATE + (i + 1) * 996
        gap = 440 + (i % 3) * 180 if i < N - 1 else 0
        yield (SPEAKERS[i % len(SPEAKERS)], f"Selected fixture line {i + 1}.", gap,
               random.Random(400 + i).randbytes(2 * samples))


def seed(root):
    studio = Studio(root)
    sid = studio.add_scene(TITLE)["id"]
    for i, (speaker, caption, gap, pcm) in enumerate(lines()):
        lid = studio.add_line(sid, speaker, caption, gap)["lines"][-1]["id"]
        if i == 0:
            studio.import_take(lid, "Unselected fixture line.", canonical_wav(b"\x04\x00" * 2400))
        studio.import_take(lid, caption, canonical_wav(pcm))
    # Represent private state that must not accompany the production package.
    with studio.connect() as db:
        db.execute("INSERT INTO talk(session,speaker,user,reply) VALUES(?,?,?,?)",
                   ("unrelated-fixture", "tiger", "Private fixture prompt", "Private fixture reply"))
    return studio


def serve(root):
    studio = seed(root)
    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.app = App(studio)
        print(server.server_port, flush=True)
        try:
            server.serve_forever()
        finally:
            server.app.close()


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def verify(source_path, restored_path, package, receipt):
    source = Studio(source_path)
    restored = Studio(restored_path)
    original = next(r for r in source.scenes() if r["title"] == TITLE)
    recovered = next(r for r in restored.scenes() if r["title"] == TITLE)
    assert original["id"] != recovered["id"] == receipt["new_scene_id"]
    before, after = (db.scene(row["id"]) for db, row in ((source, original), (restored, recovered)))
    assert len(after["lines"]) == len(before["lines"]) == receipt["lines"] == N
    source_take_ids = {take["id"] for line in before["lines"] for take in line["takes"]}
    assert sum(len(line["takes"]) for line in before["lines"]) == N + 1
    assert sum(len(line["takes"]) for line in after["lines"]) == N

    position = 0
    expected_mix = bytearray()
    expected_stems = {speaker: bytearray() for speaker in SPEAKERS}
    with ZipFile(package) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["timing"] == before["timing"]
        expected_members = {"manifest.json", "mix.wav", *(f"stems/{s}.wav" for s in SPEAKERS),
                            *(f"takes/{i + 1:02d}.wav" for i in range(N))}
        assert set(archive.namelist()) == expected_members
        assert set(manifest["sha256"]) == expected_members - {"manifest.json"}

        def assert_member(name, expected):
            actual = archive.read(name)
            assert actual == expected, name
            assert digest(actual) == manifest["sha256"][name], name

        for i, (speaker, caption, gap, pcm) in enumerate(lines()):
            prior, line = before["lines"][i], after["lines"][i]
            assert line["id"] != prior["id"]
            assert line["active"] not in source_take_ids
            assert line["speaker"] == speaker and line["text"] == caption and line["gap"] == gap
            assert line["start_sample"] == position and line["samples"] == len(pcm) // 2
            wav = canonical_wav(pcm)
            assert restored.wav(line["active"]) == wav
            assert_member(f"takes/{i + 1:02d}.wav", wav)
            silence = bytes(2 * gap * (RATE // 1000))
            expected_mix.extend(pcm + silence)
            for name, stem in expected_stems.items():
                stem.extend((pcm if name == speaker else bytes(len(pcm))) + silence)
            position += len(pcm) // 2 + len(silence) // 2

        mix = canonical_wav(expected_mix)
        assert receipt["samples"] == position and restored.export(recovered["id"]) == mix
        assert_member("mix.wav", mix)
        for speaker, pcm in expected_stems.items():
            assert_member(f"stems/{speaker}.wav", canonical_wav(pcm))

    # Read both stores independently; nothing private should have moved.
    with sqlite3.connect(source.db) as old, sqlite3.connect(restored.db) as new:
        assert old.execute("SELECT COUNT(*) FROM talk").fetchone() == (1,)
        assert new.execute("SELECT COUNT(*) FROM talk").fetchone() == (0,)
    print(json.dumps({"lines": N, "samples": position, "seconds": position / RATE,
                      "checked_audio_members": len(expected_members) - 1,
                      "size_bytes": Path(package).stat().st_size}), flush=True)


if __name__ == "__main__":
    if sys.argv[1] == "serve":
        serve(Path(sys.argv[2]))
    elif sys.argv[1] == "verify":
        verify(*(Path(p) for p in sys.argv[2:5]), json.loads(sys.argv[5]))
    else:
        raise SystemExit("Expected serve or verify")
