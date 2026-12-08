"""Private local backup and verified restore preview; never writes into live state."""
import argparse
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import tempfile

DB = "studio.sqlite3"
PROFILES = "character-profiles"
MAX_DATA = 256 * 1024**2
OWNER_FILE = re.compile(r"[A-Za-z0-9_-]{1,70}\.json")

def private(path, *, directory=False):
    st=path.lstat()
    pred=stat.S_ISDIR if directory else stat.S_ISREG
    if not pred(st.st_mode) or st.st_uid!=os.getuid() or st.st_mode & 0o077:
        raise ValueError(f"Not an owner-only {'directory' if directory else 'file'}.")
    return st

def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()

def database(path):
    return sqlite3.connect(path.as_uri()+"?mode=ro",uri=True,timeout=3)

def check_database(path):
    with closing(database(path)) as db:
        if db.execute("PRAGMA quick_check").fetchall()!=[("ok",)]:
            raise ValueError("SQLite integrity check failed.")
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='scene'").fetchone():
            raise ValueError("This is not a Dex Vox database.")

def contained(root,name):
    p=Path(name)
    if name==DB or len(p.parts)==2 and p.parts[0]==PROFILES and OWNER_FILE.fullmatch(p.name):
        return root/p
    raise ValueError("Unexpected backup member.")

def verify(root):
    private(root,directory=True)
    inventory=root/"manifest.json"
    if private(inventory).st_size > 64*1024:
        raise ValueError("Manifest too large.")
    value=json.loads(inventory.read_text())
    rows=value.get("members")
    if value.get("version")!=1 or not isinstance(rows,dict) or DB not in rows or len(rows)>100:
        raise ValueError("Unexpected backup manifest.")
    if (root/PROFILES).exists():
        private(root/PROFILES,directory=True)
    total=0
    for name, receipt in rows.items():
        p=contained(root,name)
        st=private(p)
        total+=st.st_size
        if total>MAX_DATA or st.st_size!=receipt["bytes"] or sha(p)!=receipt["sha256"]:
            raise ValueError("Backup checksum or size mismatch.")
    check_database(root/DB)
    return rows

def backup(src, dst):
    src=src.absolute(); dst=dst.absolute()
    private(src,directory=True); private(dst.parent,directory=True)
    if dst.exists() or dst.is_symlink() or dst.parent.resolve().is_relative_to(src.resolve()):
        raise ValueError("Use a new private path outside the active data directory.")
    st=private(src/DB); profiles=[]
    if (src/PROFILES).exists():
        private(src/PROFILES,directory=True)
        profiles=[p for p in (src/PROFILES).iterdir() if OWNER_FILE.fullmatch(p.name)]
    if len(profiles)>99 or st.st_size+sum(private(p).st_size for p in profiles)>MAX_DATA:
        raise ValueError("Backup requires a separate storage plan for data over 256 MiB.")
    if shutil.disk_usage(dst.parent).free-st.st_size<5*1024**3:
        raise ValueError("Backup would cross the free-space floor.")
    with tempfile.TemporaryDirectory(dir=dst.parent,prefix=".dex-vault-") as scratch:
        ready=Path(scratch)/"verified"
        ready.mkdir(mode=0o700)
        (ready/DB).touch(mode=0o600)
        with closing(database(src/DB)) as source, closing(sqlite3.connect(ready/DB)) as target:
            source.backup(target,pages=64,sleep=.05)
        if profiles:
            (ready/PROFILES).mkdir(mode=0o700)
        for p in profiles:
            out=ready/PROFILES/p.name
            with p.open("rb") as i, out.open("xb") as o:
                os.fchmod(o.fileno(),0o600)
                shutil.copyfileobj(i,o,256*1024)
        paths=[ready/DB]+[ready/PROFILES/p.name for p in profiles]
        rows={str(p.relative_to(ready)):{"bytes":p.stat().st_size,"sha256":sha(p)} for p in paths}
        with (ready/"manifest.json").open("x") as f:
            os.fchmod(f.fileno(),0o600)
            json.dump({"version":1,"members":rows},f)
        verify(ready)
        if dst.exists() or dst.is_symlink():
            raise ValueError("Destination is no longer free.")
        ready.rename(dst)
    return rows

def restore_preview(src, dst):
    """Materialize a verified snapshot into a new isolated directory only."""
    src=src.absolute(); dst=dst.absolute()
    rows=verify(src)
    private(dst.parent,directory=True)
    if dst.exists() or dst.is_symlink() or dst.parent.resolve().is_relative_to(src.resolve()):
        raise ValueError("Choose a new isolated restore preview directory.")
    if shutil.disk_usage(dst.parent).free-sum(v["bytes"] for v in rows.values())<5*1024**3:
        raise ValueError("Restore preview would cross the free-space floor.")
    with tempfile.TemporaryDirectory(dir=dst.parent,prefix=".dex-restore-") as scratch:
        ready=Path(scratch)/"verified"
        ready.mkdir(mode=0o700)
        for name in ["manifest.json",*rows]:
            out=ready/name
            out.parent.mkdir(mode=0o700,exist_ok=True)
            with (src/name).open("rb") as i, out.open("xb") as o:
                os.fchmod(o.fileno(),0o600)
                shutil.copyfileobj(i,o,256*1024)
        verify(ready)
        if dst.exists() or dst.is_symlink():
            raise ValueError("Destination is no longer free.")
        ready.rename(dst)
    return rows

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest="command",required=True)
    b=sub.add_parser("backup");b.add_argument("source",type=Path);b.add_argument("destination",type=Path)
    q=sub.add_parser("verify");q.add_argument("backup",type=Path)
    r=sub.add_parser("restore-preview");r.add_argument("backup",type=Path);r.add_argument("destination",type=Path)
    a=parser.parse_args()
    try:
        if a.command=="backup": rows=backup(a.source,a.destination)
        elif a.command=="restore-preview": rows=restore_preview(a.backup,a.destination)
        else: rows=verify(a.backup.absolute())
    except (OSError,ValueError,sqlite3.Error,KeyError,TypeError) as error:
        # No filesystem paths or SQLite row data in automation receipts.
        parser.exit(1,f"Vault {a.command} failed ({type(error).__name__}).\n")
    print(json.dumps({"verified":True,"members":len(rows),"bytes":sum(v["bytes"] for v in rows.values())}))

if __name__=="__main__":
    main()
