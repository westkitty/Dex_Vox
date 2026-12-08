"""Selected-take scene ZIPs. Never extract paths, voices, history, or models."""
import hashlib
import json
import stat
import uuid
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo
import zlib

from .studio import CAST, MAX_WAV, RATE, Problem, audio_info, canonical_wav, dialogue, ident

LIMIT_SAMPLES = 4 * 60 * RATE
LIMIT_SPEAKERS = 6
LIMIT_BYTES = 100 * 1024 * 1024
MAX_MEMBERS = 2 + LIMIT_SPEAKERS + 24


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def track(sources, speaker=None):
    pcm = bytearray()
    for cue, _, samples in sources:
        pcm.extend(samples if speaker is None or cue["speaker"] == speaker else bytes(len(samples)))
        pcm.extend(bytes(2 * cue["pause_samples"]))
    return canonical_wav(pcm)


def _sources(timing, fetch):
    rows = timing["cues"]
    if not isinstance(rows, list) or not 0 < len(rows) <= 24 or timing["complete"] is not True:
        raise Problem("Select a playable take for every line before packaging.")
    if timing["sample_rate"] != RATE:
        raise Problem("Unsupported package sample rate.")
    seen_lines, seen_takes, speakers = set(), set(), set()
    position, result = 0, []
    for i, cue in enumerate(rows, 1):
        line, take = ident(cue["line_id"]), ident(cue["take_id"])
        speaker = ident(cue["speaker"])
        if line in seen_lines or take in seen_takes:
            raise Problem("Package repeats a line or take ID.")
        seen_lines.add(line)
        seen_takes.add(take)
        speakers.add(speaker)
        if len(speakers) > LIMIT_SPEAKERS:
            raise Problem("Production ZIPs support up to six speakers.")
        dialogue(cue["caption"])
        start, end, pause = (cue[k] for k in ("start_sample", "end_sample", "pause_samples"))
        if any(type(n) is not int for n in (start, end, pause)) or start != position or end <= start or not 0 <= pause <= 5000 * (RATE // 1000) or pause % (RATE // 1000):
            raise Problem("Package cue offsets are inconsistent.")
        position = end + pause
        if position > LIMIT_SAMPLES:
            raise Problem("Production ZIPs are limited to four minutes.")
        wav = fetch(i, take)
        n, pcm = audio_info(wav)
        if n != end - start or sha(wav) != cue["sha256"]:
            raise Problem("A selected take does not match its timing or checksum.")
        result.append((cue, wav, pcm))
    if position != timing["total_samples"]:
        raise Problem("Package duration does not match its selected takes.")
    return result, sorted(speakers)


def _timing(timing):
    title = dialogue(timing["title"])
    ident(timing["scene_id"])
    if len(title) > 90 or timing["version"] != 1:
        raise Problem("Unsupported package timeline.")
    data = {k:v for k,v in timing.items() if k != "revision"}
    if sha(json.dumps(data, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()) != timing["revision"]:
        raise Problem("Package timeline checksum mismatch.")


def export_package(studio, sid, revision, output):
    if not revision:
        raise Problem("Refresh the timeline before downloading a production ZIP.")
    timing = studio.versioned_scene(sid, revision)["timing"]
    _timing(timing)
    sources, speakers = _sources(timing, lambda i, take: studio.wav(take))
    with ZipFile(output, "w", compression=ZIP_DEFLATED, compresslevel=3, allowZip64=False) as z:
        digests = {}

        def put(name, raw):
            info = ZipInfo(name)
            info.compress_type = ZIP_DEFLATED
            z.writestr(info, raw, compress_type=ZIP_DEFLATED, compresslevel=3)
            digests[name] = sha(raw)

        for i, (_, wav, _) in enumerate(sources, 1):
            put(f"takes/{i:02d}.wav", wav)
        put("mix.wav", track(sources))
        for speaker in speakers:
            put(f"stems/{speaker}.wav", track(sources, speaker))
        meta = {"format":"dex-vox-production", "version":1, "timing":timing, "sha256":digests}
        put("manifest.json", json.dumps(meta, ensure_ascii=True, sort_keys=True, indent=2).encode() + b"\n")


def read_package(source):
    try:
        source.seek(0, 2)
        if source.tell() > LIMIT_BYTES:
            raise Problem("Production ZIP exceeds the size limit.")
        source.seek(0)
        with ZipFile(source) as z:
            infos = z.infolist()
            names = [x.filename for x in infos]
            if len(infos) > MAX_MEMBERS or len(set(names)) != len(names) or sum(x.file_size for x in infos) > LIMIT_BYTES:
                raise Problem("ZIP has duplicate, excessive or oversized members.")
            if any(x.flag_bits & 1 or x.compress_type not in (ZIP_STORED, ZIP_DEFLATED) or
                   stat.S_IFMT(x.external_attr >> 16) not in (0, stat.S_IFREG) for x in infos):
                raise Problem("Only unencrypted regular ZIP members are supported.")
            if z.getinfo("manifest.json").file_size > 150_000:
                raise Problem("Package manifest exceeds the size limit.")
            meta = json.loads(z.read("manifest.json"))
            if meta["format"] != "dex-vox-production" or meta["version"] != 1:
                raise Problem("Unsupported production ZIP version.")
            timing, digests = meta["timing"], meta["sha256"]
            _timing(timing)
            allowed = {"manifest.json", "mix.wav"}
            for i,cue in enumerate(timing["cues"], 1):
                allowed.update({f"takes/{i:02d}.wav", f"stems/{ident(cue['speaker'])}.wav"})
            if set(names) != allowed or set(digests) != allowed - {"manifest.json"}:
                raise Problem("Package contains missing or unexpected members.")

            def get(name, limit):
                if z.getinfo(name).file_size > limit:
                    raise Problem("Package audio exceeds the size limit.")
                raw = z.read(name)
                if sha(raw) != digests[name]:
                    raise Problem("Package audio checksum mismatch.")
                return raw

            sources, speakers = _sources(timing, lambda i, _take: get(f"takes/{i:02d}.wav", MAX_WAV))
            for name, speaker in [("mix.wav",None), *((f"stems/{s}.wav",s) for s in speakers)]:
                if get(name, 2 * LIMIT_SAMPLES + 44) != track(sources, speaker):
                    raise Problem("A package mix or stem is inconsistent with the selected takes.")
            return {"timing":timing, "sources":sources}
    except Problem:
        raise
    except (BadZipFile, KeyError, TypeError, ValueError, AttributeError, EOFError, OverflowError, RuntimeError, zlib.error) as e:
        raise Problem("Invalid or incomplete Dex Vox production ZIP.") from e


def import_package(studio, source):
    return _import_review(studio, read_package(source))


def _import_review(studio, review):
    title = review["timing"]["title"]
    if any(cue["speaker"] not in CAST for cue, _, _ in review["sources"]):
        raise Problem("Load the original cast cards before importing this package.")
    sid = uuid.uuid4().hex
    with studio.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        c.execute("INSERT INTO scene VALUES(?,?)", (sid,title))
        for index,(cue,wav,pcm) in enumerate(review["sources"]):
            lid = uuid.uuid4().hex
            studio._insert(c, sid, lid, index, cue["speaker"], cue["caption"], cue["pause_samples"] // (RATE // 1000))
            studio._store(c, studio._line(c,lid), uuid.uuid4().hex, cue["caption"],"User-imported WAV",wav,len(pcm)//2,True)
    return studio.scene(sid)


def main():
    import argparse
    from pathlib import Path
    from .studio import Studio

    parser = argparse.ArgumentParser(description="Verify a Dex Vox production ZIP or restore it into a new local data directory.")
    parser.add_argument("package", type=Path)
    parser.add_argument("--restore-to", type=Path, help="Must not exist; original app data is never opened.")
    args = parser.parse_args()
    try:
        with args.package.open("rb") as f:
            review = read_package(f)
        receipt = {"verified":True, "lines":len(review["sources"]), "samples":review["timing"]["total_samples"]}
        if args.restore_to:
            if any(c["speaker"] not in CAST for c,_,_ in review["sources"]):
                raise Problem("Unknown cast card; only built-in cast cards can be restored by this tool.")
            location = args.restore_to.expanduser()
            location.mkdir(mode=0o700, exist_ok=False)
            scene = _import_review(Studio(location), review)
            receipt["new_scene_id"] = scene["id"]
        print(json.dumps(receipt))
    except (Problem, OSError) as e:
        parser.exit(1, f"{e}\n")


if __name__ == "__main__":
    main()
