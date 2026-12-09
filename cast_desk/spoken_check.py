"""Read-only wording review for exact original selected takes, one ASR call at a time.

Read-only script-versus-speech review is inspired by ebook2audiobook's documented
QA workflow (Apache-2.0, upstream 6be186622779015fce11c2fc2132571de331cefd).
No upstream algorithm, code, models or persistence are used here. This is an
alignment of recognized words, not evidence that those words were spoken.
"""
from hashlib import sha256
import json
import re
import unicodedata

from .studio import Problem, RATE, audio_info, ident

MAX_SCRIPT = 700
MAX_SCENE_LINES = 24
MAX_HEARD = 4000
MAX_WORDS = 256
MAX_SECONDS = 20  # Existing local push-to-talk ASR has a 20-second decode cap.
WORD = re.compile(r"[^\W_]+(?:['’ʼ][^\W_]+)*")
# Only the explicit, standalone pause marker is a non-spoken cue.
PAUSE_MARKER = re.compile(r"(?<![\w(\[])(?:\([ \t]*pause[ \t]*\)|\[[ \t]*pause[ \t]*\])(?![\w)\]])", re.ASCII | re.IGNORECASE)
CHECKSUM = re.compile(r"[0-9a-f]{64}")
APOSTROPHES = str.maketrans({"’": "'", "ʼ": "'"})
KINDS = ("omission", "addition", "repeat", "substitution")


def _words(text, max_chars, *, authored=False):
    if not isinstance(text, str) or len(text) > max_chars or "\0" in text:
        raise Problem("Wording review needs a short, valid script and transcript.")
    normalized = unicodedata.normalize("NFKC", text)
    count = 0
    if authored:
        normalized, count = PAUSE_MARKER.subn(" ", normalized)
    display = WORD.findall(normalized)
    if len(display) > MAX_WORDS:
        raise Problem("Wording review is limited to 256 words per input.")
    return display, [word.translate(APOSTROPHES).casefold() for word in display], count


def _alignment(left, right):
    """Levenshtein alignment; equal words are anchored before other operations."""
    n, m = len(left), len(right)
    cost = [[0] * (m + 1) for _ in range(n + 1)]
    for j in range(m + 1):
        cost[n][j] = m - j
    for i in range(n - 1, -1, -1):
        cost[i][m] = n - i
        for j in range(m - 1, -1, -1):
            cost[i][j] = cost[i + 1][j + 1] if left[i] == right[j] else 1 + min(
                cost[i + 1][j + 1], cost[i + 1][j], cost[i][j + 1],
            )
    i = j = 0
    groups = []
    # When edits tie, prefer the path with a nearby exact anchor; this avoids
    # presenting a shifted phrase as a series of unrelated substitutions.
    while i < n or j < m:
        if i < n and j < m and left[i] == right[j]:
            i, j = i + 1, j + 1
            continue
        options = []
        for order, (kind, a, b) in enumerate((
            ("substitution", i + 1, j + 1), ("omission", i + 1, j), ("addition", i, j + 1),
        )):
            if a <= n and b <= m:
                anchor = a < n and b < m and left[a] == right[b]
                options.append((cost[a][b], not anchor, order, kind, a, b))
        _, _, _, kind, a, b = min(options)
        if groups and (groups[-1][0], *groups[-1][3:]) == (kind, i, j):
            groups[-1] = (kind, *groups[-1][1:3], a, b)
        else:
            groups.append((kind, i, j, a, b))
        i, j = a, b
    return groups


def _additions(left, right, i, j, end):
    """Distinguish an immediately repeated script phrase from new wording."""
    while j < end:
        # A doubled phrase can be anchored on either copy by a minimum edit
        # path, so test the script adjacent to each side of this insertion.
        repeats = [size for size in range(1, end - j + 1)
                   if (size <= i and right[j:j + size] == left[i - size:i])
                   or right[j:j + size] == left[i:i + size]]
        if not repeats:
            yield "addition", i, j, i, end
            return
        stop = j + max(repeats)
        yield "repeat", i, j, i, stop
        j = stop


def compare(script, heard):
    left_words, left, pauses = _words(script, MAX_SCRIPT, authored=True)
    right_words, right, _ = _words(heard, MAX_HEARD)
    counts = dict.fromkeys(KINDS, 0)
    if not left:
        raise Problem("The authored line has no words to compare.")
    changes = []
    if right:
        for kind, i, j, a, b in _alignment(left, right):
            edits = _additions(left, right, i, j, b) if kind == "addition" else [(kind, i, j, a, b)]
            for edit, x, y, x_end, y_end in edits:
                counts[edit] += max(x_end - x, y_end - y)
                changes.append({
                    "kind": edit, "script": left_words[x:x_end], "heard": right_words[y:y_end],
                    "script_start": x, "heard_start": y,
                })
    status = "inconclusive" if not right else "review" if changes else "no_differences"
    return {"schema": 1, "status": status, "human_review": True, "script_text": script,
            "heard_text": heard, "counts": counts, "changes": changes, "pause_markers": pauses}


def check_selected_take(studio, scene_id, line_id, take_id, expected_sha, script_revision, transcribe,
                        *, expected_samples=None):
    """Read one pinned selected take, transcribe its full WAV, and never mutate it.

    The transcribe callback receives audio only, never a script or expected words.
    Scene edits made while the local ASR runs invalidate the report.
    """
    scene_id, line_id, take_id = map(ident, (scene_id, line_id, take_id))

    def current_script():
        scene = studio.scene(scene_id)
        if scene["edit_revision"] != script_revision:
            raise Problem("The script or selected take changed. Refresh the scene.")
        line = next((row for row in scene["lines"] if row["id"] == line_id), None)
        if not line or line["active"] != take_id:
            raise Problem("Select a current take and refresh the scene.")
        take = next((row for row in line["takes"] if row["id"] == take_id), None)
        if not take or not take["playable"] or take["sha"] != expected_sha:
            raise Problem("The selected take cannot be confirmed. Refresh the scene.")
        return line["text"]

    if not isinstance(expected_sha, str) or not CHECKSUM.fullmatch(expected_sha):
        raise Problem("Refresh the scene before checking a take.")
    script = current_script()
    raw = studio.wav(take_id)
    if sha256(raw).hexdigest() != expected_sha:
        raise Problem("The selected audio changed. Refresh the scene.")
    n, _ = audio_info(raw)
    if expected_samples is not None and n != expected_samples:
        raise Problem("The selected audio timing no longer matches this plan. Refresh the scene.")
    if not RATE // 10 <= n <= RATE * MAX_SECONDS:
        raise Problem("Check a take from 0.1 to 20 seconds. Longer takes are not truncated.")
    heard = transcribe(raw)
    # Compare only while the same authored script and selected take remain current.
    if current_script() != script:
        raise Problem("The authored words changed. Refresh the scene.")
    if sha256(studio.wav(take_id)).hexdigest() != expected_sha:
        raise Problem("The selected audio changed. Refresh the scene.")
    return {**compare(script, heard), "take_id": take_id, "sha256": expected_sha}



def plan_scene_review(studio, scene_id, script_revision):
    """Project a bounded, read-only review queue without opening any WAVs."""
    scene_id = ident(scene_id)
    scene = studio.scene(scene_id)
    if scene["edit_revision"] != script_revision:
        raise Problem("The script or selected take changed. Refresh the scene.")
    if len(scene["lines"]) > MAX_SCENE_LINES:
        raise Problem("Scene wording review supports up to 24 lines.")
    rows = []
    for index, line in enumerate(scene["lines"]):
        selected = line["active"]
        take = next((row for row in line["takes"] if row["id"] == selected), None)
        status, checksum, samples = "ready", None, None
        if selected is None:
            status = "no_selection"
        elif take is None or not take["playable"]:
            status = "not_playable"
        else:
            checksum, samples = take["sha"], take["n"]
            if not isinstance(checksum, str) or not CHECKSUM.fullmatch(checksum) or type(samples) is not int:
                status, checksum, samples = "not_playable", None, None
            elif not RATE // 10 <= samples <= RATE * MAX_SECONDS:
                status = "outside_duration"
            else:
                try:
                    words, _, _ = _words(line["text"], MAX_SCRIPT, authored=True)
                    if not words:
                        status = "no_words"
                except Problem:
                    status = "no_words"
        rows.append({"index": index, "line_id": line["id"], "take_id": selected, "sha256": checksum,
                     "samples": samples, "status": status})
    plan = {"schema": 1, "scene_id": scene_id, "revision": script_revision, "human_review": True, "lines": rows}
    token = sha256(json.dumps(plan, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()
    return {**plan, "plan_revision": token}


def check_scene_review_step(studio, scene_id, script_revision, plan_revision, index, transcribe):
    """Review one eligible take without starting work on later lines.

    The client controls continuation and can stop without cancelling an entire
    scene job. The original local ASR call is bounded, and its result cannot be
    emitted on changed scene metadata or a changed selected take.
    """
    plan = plan_scene_review(studio, scene_id, script_revision)
    if plan["plan_revision"] != plan_revision:
        raise Problem("The selected-take review plan changed. Refresh the scene.")
    if type(index) is not int or not 0 <= index < len(plan["lines"]):
        raise Problem("Choose a line from the current scene review plan.")
    row = plan["lines"][index]
    if row["status"] != "ready":
        raise Problem("This line is not eligible for wording review. Listen to its take or choose another.")
    report = check_selected_take(studio, scene_id, row["line_id"], row["take_id"], row["sha256"],
                                 script_revision, transcribe, expected_samples=row["samples"])
    if plan_scene_review(studio, scene_id, script_revision)["plan_revision"] != plan_revision:
        raise Problem("The selected-take review plan changed. Refresh the scene.")
    return {**report, "scene_id": scene_id, "revision": script_revision, "plan_revision": plan_revision,
            "index": index, "line_id": row["line_id"]}
