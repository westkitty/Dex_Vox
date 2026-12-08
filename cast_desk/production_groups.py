"""Owner-local named assemblies of existing scenes, without copying any audio."""
import unicodedata
from uuid import uuid4

from .studio import Problem, ident

MAX_PRODUCTIONS = 40
MAX_SCENES = 24
MAX_NAME = 90


def _name(value):
    if not isinstance(value, str):
        raise Problem("Give the production a name.")
    name = value.strip()
    if (not 1 <= len(name) <= MAX_NAME or len(name.splitlines()) != 1
            or any(unicodedata.category(x) == "Cc" for x in name)):
        raise Problem("Use a one-line production name from 1 to 90 characters.")
    return name, unicodedata.normalize("NFKC", name).casefold()


def _scene_ids(values):
    if not isinstance(values, (list, tuple)) or len(values) > MAX_SCENES:
        raise Problem("Choose up to 24 scenes in production order.")
    selected = [ident(sid) for sid in values]
    if len(set(selected)) != len(selected):
        raise Problem("A production can't include the same scene twice.")
    return selected


class ProductionGroups:
    """A private, additive migration with read-only summaries and explicit edits."""
    def __init__(self, studio):
        self.studio = studio
        with studio.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS production_group(
                id TEXT PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE, revision TEXT NOT NULL
            )""")
            # Scene references are deliberately non-owning. A group has no
            # authority to alter or delete any scene, line, take or file.
            db.execute("""CREATE TABLE IF NOT EXISTS production_group_scene(
                production TEXT NOT NULL REFERENCES production_group(id), position INTEGER NOT NULL,
                scene TEXT NOT NULL, PRIMARY KEY(production, position), UNIQUE(production, scene),
                CHECK(position >= 0 AND position < 24)
            )""")

    def _catalog(self, db, selected=None):
        """Summaries use the same active-playable rule as Studio, no scripts or WAVs."""
        args = selected or []
        if selected is not None and not args:
            return {}
        where = " WHERE s.id IN (" + ",".join("?" for _ in args) + ")" if selected is not None else ""
        rows = db.execute("""SELECT s.id,s.title,l.id AS line_id,t.source
            FROM scene s
            LEFT JOIN line l ON l.scene=s.id AND NOT EXISTS (
                SELECT 1 FROM archived_line a WHERE a.id=l.id
            )
            LEFT JOIN take t ON t.line=l.id AND t.id=l.active
            """ + where + " ORDER BY s.rowid,l.ord", args)
        scenes = {}
        for row in rows:
            view = scenes.setdefault(row["id"], {"id": row["id"], "title": row["title"],
                                                 "line_count": 0, "ready_count": 0})
            if row["line_id"] is not None:
                view["line_count"] += 1
                if row["source"] is not None and self.studio.playable(row["source"]):
                    view["ready_count"] += 1
        for view in scenes.values():
            view["state"] = "ready" if 0 < view["line_count"] == view["ready_count"] else "incomplete"
        return scenes

    @staticmethod
    def _summary(row, members, catalog):
        def scene(sid):
            return catalog.get(sid) or {"id": sid, "title": "Missing scene", "state": "missing",
                                        "line_count": 0, "ready_count": 0}
        return {"id": row["id"], "name": row["name"], "revision": row["revision"],
                "scenes": [scene(sid) for sid in members]}

    def list(self):
        with self.studio.connect() as db:
            db.execute("BEGIN")
            catalog = self._catalog(db)
            members = {}
            for row in db.execute("SELECT production,scene FROM production_group_scene ORDER BY production,position"):
                members.setdefault(row["production"], []).append(row["scene"])
            groups = [self._summary(row, members.get(row["id"], []), catalog) for row in
                      db.execute("SELECT id,name,revision FROM production_group ORDER BY rowid")]
            return {"productions": groups, "scenes": list(catalog.values())}

    @staticmethod
    def _current(db, pid, revision):
        row = db.execute("SELECT id,name,revision FROM production_group WHERE id=?", (pid,)).fetchone()
        if row is None:
            raise Problem("Production not found. Refresh the list.")
        if not isinstance(revision, str) or row["revision"] != revision:
            raise Problem("This production changed. Refresh before saving or deleting.")
        return row

    @staticmethod
    def _unique_name(db, key, pid):
        if db.execute("SELECT 1 FROM production_group WHERE name_key=? AND id<>?", (key, pid)).fetchone():
            raise Problem("That production name is already in use.")

    @staticmethod
    def _associate(db, pid, ids):
        db.executemany("INSERT INTO production_group_scene VALUES(?,?,?)",
                       ((pid, i, sid) for i, sid in enumerate(ids)))

    def _validated_catalog(self, db, ids):
        catalog = self._catalog(db, ids)
        if set(catalog) != set(ids):
            raise Problem("Choose scenes that still exist. Refresh the list.")
        return catalog

    def create(self, name, scene_ids=()):
        name, key = _name(name)
        ids = _scene_ids(scene_ids)
        pid, revision = uuid4().hex, uuid4().hex
        with self.studio.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT COUNT(*) FROM production_group").fetchone()[0] >= MAX_PRODUCTIONS:
                raise Problem(f"Keep at most {MAX_PRODUCTIONS} productions in this library.")
            self._unique_name(db, key, pid)
            catalog = self._validated_catalog(db, ids)
            db.execute("INSERT INTO production_group VALUES(?,?,?,?)", (pid, name, key, revision))
            self._associate(db, pid, ids)
            return self._summary({"id": pid, "name": name, "revision": revision}, ids, catalog)

    def update(self, production_id, revision, name, scene_ids):
        pid = ident(production_id)
        name, key = _name(name)
        ids = _scene_ids(scene_ids)
        with self.studio.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self._current(db, pid, revision)
            self._unique_name(db, key, pid)
            catalog = self._validated_catalog(db, ids)
            before = [r["scene"] for r in db.execute(
                "SELECT scene FROM production_group_scene WHERE production=? ORDER BY position", (pid,))]
            if name == row["name"] and ids == before:
                return self._summary(row, ids, catalog)
            revision = uuid4().hex  # Unique even if the owner later reverts to the old order.
            db.execute("UPDATE production_group SET name=?,name_key=?,revision=? WHERE id=?", (name, key, revision, pid))
            db.execute("DELETE FROM production_group_scene WHERE production=?", (pid,))
            self._associate(db, pid, ids)
            return self._summary({"id": pid, "name": name, "revision": revision}, ids, catalog)

    def delete(self, production_id, revision):
        pid = ident(production_id)
        with self.studio.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._current(db, pid, revision)
            db.execute("DELETE FROM production_group_scene WHERE production=?", (pid,))
            db.execute("DELETE FROM production_group WHERE id=?", (pid,))
            return {"deleted": True, "id": pid}
