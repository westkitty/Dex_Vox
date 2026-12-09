"""Exact Hugging Face cache assets → transient regular-file APFS model lease.

The resident worker never sees the canonical symlinks and its existing sandbox
and independent model checks remain unchanged.
"""
from dataclasses import dataclass
from hashlib import sha256
import os
from pathlib import Path
import re
import stat
from tempfile import TemporaryDirectory


LIMITS = {"config.json": 64 * 1024, "weights.npz": 1024 ** 3}
_HEX = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})\Z")
_CACHE_LINK = re.compile(r"\.\./\.\./blobs/([a-f0-9]{40}|[a-f0-9]{64})\Z")
_SHARED_LINK = re.compile(r"\.\./\.\./blobs/([a-f0-9]{2})/([a-f0-9]{64})\Z")
_DIGEST = re.compile(r"[a-f0-9]{64}\Z")
_FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
_LOCKED_FLAGS = sum(getattr(stat, flag, 0) for flag in (
    "UF_IMMUTABLE", "SF_IMMUTABLE", "UF_APPEND", "SF_APPEND", "SF_NOUNLINK", "UF_NOUNLINK",
))


class CaptionCacheError(RuntimeError):
    pass


def _bounded_regular(info, maximum):
    return stat.S_ISREG(info.st_mode) and 0 < info.st_size <= maximum


def _stamp(info):
    return (info.st_dev,info.st_ino,info.st_mode,info.st_uid,info.st_nlink,info.st_size,
            info.st_mtime_ns,info.st_ctime_ns,getattr(info,"st_flags",0))


@dataclass(frozen=True)
class ModelAsset:
    path: Path
    shape: str
    terminal: tuple
    links: tuple


def _owner_link(path,info):
    if info.st_uid!=os.getuid() or path.parent.resolve(strict=True)!=path.parent:
        raise CaptionCacheError("Unsupported local caption cache link owner or parent.")
    target=os.readlink(path)
    stamp=_stamp(info)
    if _stamp(path.lstat())!=stamp:
        raise CaptionCacheError("The local caption cache changed.")
    return target,(path,stamp)


def resolve_model_asset(root,name,maximum):
    source=root/name
    info=source.lstat()
    shape="regular"
    links=[]
    if stat.S_ISLNK(info.st_mode):
        shape="snapshot_link"
        target,owner_stamp=_owner_link(source,info)
        links.append(owner_stamp)
        target=_CACHE_LINK.fullmatch(target)
        if root.parent.name!="snapshots" or not _HEX.fullmatch(root.name) or target is None:
            raise CaptionCacheError("Unsupported local caption cache link.")
        object_id=target[1]
        repo=root.parent.parent
        source=repo/"blobs"/object_id
        if source.parent.resolve(strict=True)!=source.parent:
            raise CaptionCacheError("Unsupported local caption cache blob parent.")
        info=source.lstat()
        if stat.S_ISLNK(info.st_mode):
            # The repo and shared stores can assign distinct object IDs.
            # Neither ID is the approved content digest. Pin the two actual
            # links in addition to hashing the independently staged bytes.
            shared,owner_stamp=_owner_link(source,info)
            links.append(owner_stamp)
            target=_SHARED_LINK.fullmatch(shared)
            if (not _DIGEST.fullmatch(object_id) or target is None or target[1]!=target[2][:2]):
                raise CaptionCacheError("Unsupported shared caption cache link.")
            source=repo.parent/"blobs"/target[1]/target[2]
            if source.parent.resolve(strict=True)!=source.parent:
                raise CaptionCacheError("Unsupported shared caption cache parent.")
            info=source.lstat()
            shape="shared_snapshot_link"
        if info.st_uid!=os.getuid():
            raise CaptionCacheError("Unsupported local caption cache blob owner.")
    if not _bounded_regular(info,maximum):
        raise CaptionCacheError("Unsupported local caption model file.")
    return ModelAsset(source,shape,_stamp(info),tuple(links))


def _model_assets(root):
    if (not root.is_absolute() or root.resolve(strict=True)!=root or not root.is_dir()
            or os.path.lexists(root/"weights.safetensors")):
        raise CaptionCacheError("Unsupported local caption model layout.")
    return {name:resolve_model_asset(root,name,maximum) for name,maximum in LIMITS.items()}


def model_sources(root):
    """Passive layout read, sharing the same bounded graph as lease admission."""
    assets=_model_assets(root)
    return {name:asset.path for name,asset in assets.items()},any(asset.links for asset in assets.values())


def _clone_apfs(source_fd, directory_fd, name):
    # fclonefileat clones from the verified descriptor. There is intentionally
    # no copy or hard-link fallback, even when the temp volume is unsuitable.
    import ctypes
    clone=ctypes.CDLL("/usr/lib/libSystem.B.dylib",use_errno=True).fclonefileat
    clone.argtypes=(ctypes.c_int,ctypes.c_int,ctypes.c_char_p,ctypes.c_int)
    clone.restype=ctypes.c_int
    if clone(source_fd,directory_fd,os.fsencode(name),0)!=0:
        raise CaptionCacheError("Private APFS model staging is unavailable.")


def _check_stop(stop):
    if stop.is_set():
        raise CaptionCacheError("Private caption model staging stopped.")


def _hash_clone(directory_fd,name,maximum,digest,stop):
    with os.fdopen(os.open(name,_FILE_FLAGS,dir_fd=directory_fd),"rb") as candidate:
        before=os.fstat(candidate.fileno())
        if not _bounded_regular(before,maximum) or before.st_nlink!=1:
            raise CaptionCacheError("Unexpected private caption model clone.")
        os.fchmod(candidate.fileno(),0o400)
        before=os.fstat(candidate.fileno())
        hasher=sha256()
        remaining=before.st_size
        while remaining:
            _check_stop(stop)
            block=candidate.read(min(1024*1024,remaining))
            if not block:
                raise CaptionCacheError("Private caption model clone changed.")
            hasher.update(block)
            remaining-=len(block)
        after=os.fstat(candidate.fileno())
        if (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(
                after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns):
            raise CaptionCacheError("Private caption model clone changed.")
        if hasher.hexdigest()!=digest:
            raise CaptionCacheError("Private caption model checksum rejected.")


class CacheModelLease:
    def __init__(self,root,pins,stop,*,cloner=_clone_apfs,temp_root=None):
        self._temp=None
        if set(pins)!=set(LIMITS) or not all(_DIGEST.fullmatch(pin) for pin in pins.values()):
            raise CaptionCacheError("Both local caption model digests are required.")
        _check_stop(stop)
        assets=_model_assets(root)
        if not any(asset.links for asset in assets.values()):
            raise CaptionCacheError("Temporary staging is only for verified cache links.")
        # Pass an explicit directory so tempfile does not probe candidates by
        # creating files outside the directory being leased.
        parent=Path(temp_root or os.environ.get("TMPDIR") or "/private/tmp")
        if not parent.is_absolute():
            raise CaptionCacheError("Private caption scratch requires an absolute host temp directory.")
        scratch=TemporaryDirectory(prefix="dexvox-caption-",dir=parent.resolve(strict=True))
        try:
            self.path=Path(scratch.name).resolve(strict=True)
            directory_fd=os.open(self.path,os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                info=os.fstat(directory_fd)
                if info.st_uid!=os.getuid() or stat.S_IMODE(info.st_mode)!=0o700:
                    raise CaptionCacheError("Private caption scratch is not owner-only.")
                for name,maximum in LIMITS.items():
                    _check_stop(stop)
                    asset=assets[name]
                    with os.fdopen(os.open(asset.path,_FILE_FLAGS),"rb") as source:
                        info=os.fstat(source.fileno())
                        if (not _bounded_regular(info,maximum) or _stamp(info)!=asset.terminal
                                or getattr(info,"st_flags",0) & _LOCKED_FLAGS):
                            raise CaptionCacheError("The local caption cache changed.")
                        cloner(source.fileno(),directory_fd,name)
                        if _stamp(os.fstat(source.fileno()))!=asset.terminal:
                            raise CaptionCacheError("The local caption cache changed.")
                    _hash_clone(directory_fd,name,maximum,pins[name],stop)
                if _model_assets(root)!=assets:
                    raise CaptionCacheError("The local caption cache changed.")
                _check_stop(stop)
            finally:
                os.close(directory_fd)
        except BaseException:
            scratch.cleanup()
            raise
        self._temp=scratch

    def close(self):
        if self._temp is not None:
            self._temp.cleanup()
            self._temp=None


class CacheModelWorker:
    """Keep the private regular assets until the exact worker has closed."""
    def __init__(self,worker,lease):
        self._worker,self._model_lease=worker,lease

    def __getattr__(self,name):
        return getattr(self._worker,name)

    def close(self):
        try:
            self._worker.close()
        finally:
            self._model_lease.close()
