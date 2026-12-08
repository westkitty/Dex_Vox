"""Advanced local export: ordered, individually verified production ZIP chapters.

The segmented/resumable production idea comes from ebook2audiobook's documented
chapter workflow (Apache-2.0, 6be186622779015fce11c2fc2132571de331cefd). This
implementation reuses Dex Vox's existing original-take ZIP format; no upstream
implementation, dependency or codec is copied.
"""
from argparse import ArgumentParser
from contextlib import contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
from shutil import disk_usage
import sqlite3
import stat
import tempfile

from .scene_package import LIMIT_BYTES, LIMIT_SAMPLES, export_package, read_package
from .studio import Problem, RATE, Studio, ident

MAX_CHAPTERS = 24
MAX_JSON = 256 * 1024
ZIP_FREE_RESERVE = 1024 ** 3
PLAN = "plan.json"
MANIFEST = "manifest.json"


class ReadOnlyStudio(Studio):
    """Use the existing store without running bootstrap, migrations or recovery."""
    def __init__(self, folder):
        self.root = Path(folder).expanduser().resolve()
        self.db = self.root / "studio.sqlite3"
        self.test_voices = False
        try:
            regular = stat.S_ISREG(self.db.lstat().st_mode)
        except FileNotFoundError as exc:
            raise Problem("Choose the existing Dex Vox data folder.") from exc
        if not regular:
            raise Problem("The Dex Vox database must be a regular file, not a symlink.")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.db.as_uri() + "?mode=ro", uri=True, timeout=3)
        try:
            db.row_factory = sqlite3.Row
            yield db
        finally:
            db.close()


def _serialize(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, indent=2).encode() + b"\n"


def _plan(studio, scenes):
    if not isinstance(scenes, (list, tuple)) or not 1 <= len(scenes) <= MAX_CHAPTERS:
        raise Problem("Choose 1–24 existing scenes in chapter order.")
    scene_ids = [ident(sid) for sid in scenes]
    if len(set(scene_ids)) != len(scene_ids):
        raise Problem("Choose each scene only once.")
    chapters = []
    offset = 0
    for i, sid in enumerate(scene_ids, 1):
        view = studio.scene(sid)["timing"]
        if not view["complete"] or view["sample_rate"] != RATE:
            raise Problem("Each chapter needs a playable selected take on every line.")
        samples = view["total_samples"]
        if not 0 < samples <= LIMIT_SAMPLES:
            raise Problem("Each chapter is limited to four minutes.")
        chapters.append({
            "number": i, "file": f"chapter-{i:03d}.zip", "scene_id": sid,
            "title": view["title"], "revision": view["revision"], "start_sample": offset,
            "end_sample": offset + samples,
        })
        offset += samples
    return {"format": "dex-vox-chapter-plan", "version": 1, "audio": "original-selected-takes",
            "sample_rate": RATE, "total_samples": offset, "chapters": chapters}


@contextmanager
def _read(path, limit):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as fh:
        info = os.fstat(fh.fileno())
        if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= limit:
            raise Problem("Chapter output must be a bounded regular file.")
        yield fh


def _read_json(path):
    with _read(path, MAX_JSON) as fh:
        return json.loads(fh.read(MAX_JSON + 1))


def _exists(path):
    # Include a dangling symlink so a resume never treats it as a new filename.
    return os.path.lexists(path)


def _exclusive_file(temp, destination):
    _outside_git(destination.parent)
    # A complete temporary inode is made visible atomically; link does not
    # replace an unrelated entry, even if it appeared after our prior check.
    os.link(temp, destination, follow_symlinks=False)


def _git_marker(directory):
    marker = directory / ".git"
    try:
        mode = marker.lstat().st_mode
        if not stat.S_ISDIR(mode):
            return True  # Includes linked-worktree files and symlink markers.
        # An empty directory is not a Git repository; isolated executors may
        # mount empty .git placeholders in writable scratch ancestors.
        with os.scandir(marker) as entries:
            return next(entries, None) is not None
    except FileNotFoundError:
        return False
    except PermissionError:
        return True  # Unable to disprove a worktree; refuse the destination.


def _outside_git(output):
    # Resolve aliases before inspecting markers so a symlinked parent cannot
    # disguise an ordinary checkout or a linked worktree's .git pointer file.
    if output.is_symlink():
        raise Problem("The final chapter export folder cannot be a symlink.")
    try:
        physical = output.resolve()
    except RuntimeError as exc:
        raise Problem("Choose a chapter export folder without a symlink loop.") from exc
    if ".git" in physical.parts or any(_git_marker(parent) for parent in (physical, *physical.parents)):
        raise Problem("Keep private chapter exports outside any Git worktree.")
    return physical


def _admit_zip(output):
    if disk_usage(output).free < LIMIT_BYTES + ZIP_FREE_RESERVE:
        raise Problem("Not enough free disk space for another ZIP (100 MiB plus 1 GiB reserve). "
                      "Existing verified chapters were kept.")


@contextmanager
def _temp(output):
    _outside_git(output)
    with tempfile.NamedTemporaryFile(mode="w+b", prefix=".chapter-", dir=output) as f:
        yield f


def _publish_json(path, value):
    with _temp(path.parent) as f:
        f.write(_serialize(value))
        f.flush()
        os.fsync(f.fileno())
        _exclusive_file(f.name, path)


def _fingerprint(fh):
    fh.seek(0)
    digest = sha256()
    size = 0
    while data := fh.read(128 * 1024):
        size += len(data)
        if size > LIMIT_BYTES:
            raise Problem("Chapter exceeds the ZIP size limit.")
        digest.update(data)
    return {"size_bytes": size, "sha256": digest.hexdigest()}


def _verify(fh, chapter):
    receipt = _fingerprint(fh)
    timing = read_package(fh)["timing"]
    if (timing["scene_id"], timing["title"], timing["revision"], timing["sample_rate"],
            timing["total_samples"]) != (
                chapter["scene_id"], chapter["title"], chapter["revision"], RATE,
                chapter["end_sample"] - chapter["start_sample"]):
        raise Problem("Chapter ZIP no longer matches its pinned source revision and timing.")
    return receipt


def _receipt_path(output, chapter):
    return output / (Path(chapter["file"]).stem + ".sha256.json")


def _production_selection(studio, choice):
    if not isinstance(choice, str) or not 1 <= len(choice) <= 90:
        raise Problem("Choose an exact production name or ID.")
    with studio.connect() as db:
        db.execute("BEGIN")
        if db.execute("""SELECT COUNT(*) FROM sqlite_master
                WHERE type='table' AND name IN ('production_group','production_group_scene')""").fetchone()[0] != 2:
            raise Problem("No production library exists yet. Create a production in Recording Desk.")
        fields = "SELECT id,name,revision FROM production_group"
        row = db.execute(fields + " WHERE id=?", (choice,)).fetchone()
        if row is None:
            row = db.execute(fields + " WHERE name=?", (choice,)).fetchone()
        if row is None:
            raise Problem("Production not found. Use its exact name or ID.")
        scene_ids = [r["scene"] for r in db.execute(
            "SELECT scene FROM production_group_scene WHERE production=? ORDER BY position", (row["id"],)
        )]
    if not scene_ids:
        raise Problem("Add at least one scene to this production before exporting.")
    return scene_ids, dict(row)


def export_chapters(studio, scene_ids, output, *, resume=False, max_new=None, production=None):
    """Package explicitly ordered scenes, or resume the exact unchanged plan.

    Stops after at most max_new newly published chapters (optional). Every
    existing output is rechecked before any new output or receipt is written.
    """
    if max_new is not None and (type(max_new) is not int or not 0 <= max_new <= MAX_CHAPTERS):
        raise Problem("Set a chapter batch size from 0 to 24.")
    if production is not None and scene_ids is not None:
        raise Problem("Choose a production or explicit scenes, not both.")

    def current_plan():
        if production is None:
            return _plan(studio, scene_ids)
        ordered, group = _production_selection(studio, production)
        return {**_plan(studio, ordered), "production": group}

    output = _outside_git(Path(output).expanduser().absolute())
    expected = current_plan()
    if not resume:
        output.mkdir(mode=0o700)
    fd = os.open(output, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        directory = os.fstat(fd)
        if directory.st_uid != os.geteuid() or stat.S_IMODE(directory.st_mode) & 0o077:
            raise Problem("The chapter export folder must be owned by you and private (mode 700).")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Problem("Another chapter export is using this folder.") from exc
        if resume:
            if not _exists(output / PLAN) or _read_json(output / PLAN) != expected:
                raise Problem("Chapter order or source revisions changed, or no matching plan exists. Use a new folder.")
        else:
            _publish_json(output / PLAN, expected)

        chapters = expected["chapters"]
        plan_sha = sha256(_serialize(expected)).hexdigest()
        accepted, orphans = {}, []
        for chapter in chapters:
            name = chapter["file"]
            path = output / name
            saved = _receipt_path(output, chapter)
            if not _exists(path):
                if _exists(saved):
                    raise Problem("A previously verified chapter ZIP is missing. Restore it or use a new folder.")
                continue
            with _read(path, LIMIT_BYTES) as fh:
                receipt = {"file": name, "plan_sha256": plan_sha, **_verify(fh, chapter)}
            if _exists(saved):
                if _read_json(saved) != receipt:
                    raise Problem("An existing chapter checksum changed. It was not replaced.")
            else:
                # Crash recovery between ZIP and receipt: independently
                # recreate the candidate and compare the complete file bytes.
                _admit_zip(output)
                with _temp(output) as tmp:
                    export_package(studio, chapter["scene_id"], chapter["revision"], tmp)
                    if _fingerprint(tmp) != {key: receipt[key] for key in ("size_bytes", "sha256")}:
                        raise Problem("An unreceipted ZIP changed or was not created by this exporter.")
                orphans.append((saved, receipt))
            accepted[name] = receipt

        def final_manifest():
            return {**expected, "format": "dex-vox-chapters", "plan_sha256": plan_sha,
                    "chapters": [{**chapter, **accepted[chapter["file"]]} for chapter in chapters]}

        if _exists(output / MANIFEST):
            if len(accepted) != len(chapters) or _read_json(output / MANIFEST) != final_manifest():
                raise Problem("The existing final manifest does not match all verified chapter outputs.")
        for saved, receipt in orphans:
            _publish_json(saved, receipt)

        written = 0
        for chapter in chapters:
            name = chapter["file"]
            if name in accepted:
                continue
            if max_new is not None and written >= max_new:
                break
            _admit_zip(output)
            with _temp(output) as f:
                export_package(studio, chapter["scene_id"], chapter["revision"], f)
                f.flush()
                os.fsync(f.fileno())
                receipt = {"file": name, "plan_sha256": plan_sha, **_verify(f, chapter)}
                _exclusive_file(f.name, output / name)
            _publish_json(_receipt_path(output, chapter), receipt)
            accepted[name] = receipt
            written += 1

        complete = len(accepted) == len(chapters)
        if complete:
            if current_plan() != expected:
                raise Problem("The production or a chapter source changed while exporting. Use a new folder.")
            if not _exists(output / MANIFEST):
                _publish_json(output / MANIFEST, final_manifest())
        return {"complete": complete, "chapters": len(chapters), "verified": len(accepted),
                "written": written, "plan_sha256": plan_sha}
    finally:
        os.close(fd)


def _scene_choices(studio, selected):
    rows = studio.scenes()
    ids = {row["id"] for row in rows}
    result = []
    for choice in selected:
        if choice in ids:
            result.append(choice)
        else:
            matches = [row["id"] for row in rows if row["title"] == choice]
            if len(matches) != 1:
                raise Problem("Choose an exact scene title or ID. If a title repeats, use --list-scenes and its ID.")
            result.append(matches[0])
    return result


def main():
    parser = ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data", required=True, type=Path, help="Existing private Dex Vox data folder")
    choice = parser.add_mutually_exclusive_group()
    choice.add_argument("--list-scenes", action="store_true", help="List exact scene titles and IDs locally")
    choice.add_argument("--production", help="Export a saved Recording Desk production by exact name or ID")
    parser.add_argument("--output", type=Path, help="New private export folder, or the exact folder with --resume")
    parser.add_argument("--resume", action="store_true", help="Review outputs and resume only the same pinned plan")
    parser.add_argument("--max-new", type=int, help="Stop after this many additional ZIPs")
    parser.add_argument("scenes", nargs="*", help="Exact scene titles (quote spaces) or IDs, in intended order")
    args = parser.parse_args()
    if args.list_scenes and (args.output or args.scenes or args.resume or args.max_new is not None):
        parser.error("--list-scenes is a read-only action; use it by itself with --data.")
    if args.production is not None and args.scenes:
        parser.error("Use --production or explicit scenes, not both.")
    if not args.list_scenes and (not args.output or (not args.scenes and args.production is None)):
        parser.error("Provide --output and chapter scenes or --production, or use --list-scenes.")
    try:
        source = ReadOnlyStudio(args.data)
        if args.list_scenes:
            result = source.scenes()
        else:
            scenes = None if args.production is not None else _scene_choices(source, args.scenes)
            result = export_chapters(source, scenes, args.output, resume=args.resume, max_new=args.max_new,
                                     production=args.production)
    except (OSError, sqlite3.Error, ValueError) as exc:
        parser.exit(1, f"{exc}\n")
    print(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    main()
