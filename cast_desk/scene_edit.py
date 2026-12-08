"""Non-destructive script edits; audio and render rows are never rewritten here."""
import hashlib
import json
import uuid

VISIBLE = "NOT EXISTS (SELECT 1 FROM archived_line a WHERE a.id=line.id)"


def active_lines(c, scene):
    return c.execute(f"SELECT * FROM line WHERE scene=? AND {VISIBLE} ORDER BY ord,id", (scene,)).fetchall()


def snapshot(rows):
    return [(r["id"], r["ord"], r["text"], r["gap"], r["active"]) for r in rows]


def revision(state):
    return hashlib.sha256(json.dumps(state, ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()


def recent(c, sid):
    return c.execute("SELECT after_revision,before_json FROM scene_undo WHERE scene=?", (sid,)).fetchone()


def edit(studio, sid, expected, action, lid, text, gap):
    from .studio import Problem, dialogue, ident

    sid = ident(sid)
    with studio.connect() as c:
        c.execute("BEGIN IMMEDIATE")
        if not c.execute("SELECT 1 FROM scene WHERE id=?", (sid,)).fetchone():
            raise Problem("Scene not found.")
        rows = active_lines(c, sid)
        before = snapshot(rows)
        token = revision(before)
        if expected != token:
            raise Problem("Scene changed. Refresh before editing.")
        if c.execute("""SELECT 1 FROM job j JOIN line l ON l.id=j.line
                        WHERE l.scene=? AND j.status IN ('queued','running') LIMIT 1""", (sid,)).fetchone():
            raise Problem("Wait for the scene render to finish before editing.")
        order = [r["id"] for r in rows]
        if action == "undo":
            undo = recent(c, sid)
            if not undo or undo["after_revision"] != token:
                raise Problem("Nothing to undo after the scene changed.")
            saved = json.loads(undo["before_json"])
            saved_ids = {r[0] for r in saved}
            c.executemany("INSERT INTO archived_line VALUES(?)", [(i,) for i in order if i not in saved_ids])
            c.executemany("DELETE FROM archived_line WHERE id=?", [(i,) for i in saved_ids])
            c.executemany("UPDATE line SET ord=?, text=?, gap=?, active=? WHERE scene=? AND id=?",
                          [(pos, spoken, pause, take, sid, i) for i, pos, spoken, pause, take in saved])
            c.execute("DELETE FROM scene_undo WHERE scene=?", (sid,))
            return
        lid = ident(lid)
        if lid not in order:
            raise Problem("Line not found in this scene.")
        i = order.index(lid)
        row = rows[i]
        if action in ("up", "down"):
            j = i + (-1 if action == "up" else 1)
            if not 0 <= j < len(order):
                raise Problem("That line cannot move further.")
            order[i], order[j] = order[j], order[i]
        elif action == "duplicate":
            if len(order) >= 24:
                raise Problem("This edition supports up to 24 lines per scene.")
            new_id = uuid.uuid4().hex
            studio._insert(c, sid, new_id, i + 1, row["speaker"], row["text"], row["gap"])
            order.insert(i + 1, new_id)
        elif action == "remove":
            c.execute("INSERT INTO archived_line VALUES(?)", (lid,))
            order.pop(i)
        elif action == "revise":
            text = dialogue(text)
            if type(gap) is not int or not 0 <= gap <= 5000:
                raise Problem("Choose a pause from 0–5000 ms.")
            if (text, gap) == (row["text"], row["gap"]):
                raise Problem("Change the dialogue or pause first.")
            c.execute("UPDATE line SET text=?, gap=?, active=? WHERE id=?",
                      (text, gap, row["active"] if text == row["text"] else None, lid))
        else:
            raise Problem("Unknown script edit.")
        c.executemany("UPDATE line SET ord=? WHERE id=?", enumerate(order))
        c.execute("INSERT OR REPLACE INTO scene_undo VALUES(?,?,?)",
                  (sid, revision(snapshot(active_lines(c, sid))), json.dumps(before)))
