"""Exact Hugging Face cache assets → transient regular-file APFS model lease.

The resident worker never sees the canonical symlinks and its existing sandbox
and independent model checks remain unchanged.
"""
from hashlib import sha256
import os
from pathlib import Path
import re
import stat
from tempfile import TemporaryDirectory


LIMITS = {"config.json": 64 * 1024, "weights.npz": 1024 ** 3}
_HEX = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})\Z")
_CACHE_LINK = re.compile(r"\.\./\.\./blobs/([a-f0-9]{40}|[a-f0-9]{64})\Z")
_DIGEST = re.compile(r"[a-f0-9]{64}\Z")
_FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
_LOCKED_FLAGS = sum(getattr(stat, flag, 0) for flag in (
    "UF_IMMUTABLE", "SF_IMMUTABLE", "UF_APPEND", "SF_APPEND", "SF_NOUNLINK", "UF_NOUNLINK",
))


class CaptionCacheError(RuntimeError):
    pass


def _bounded_regular(info, maximum):
    return stat.S_ISREG(info.st_mode) and 0 < info.st_size <= maximum


def model_sources(root):
    """Passive shape only, accepting no link outside the selected cache repo."""
    if (not root.is_absolute() or root.resolve(strict=True) != root or not root.is_dir()
            or os.path.lexists(root/"weights.safetensors")):
        raise CaptionCacheError("Unsupported local caption model layout.")
    sources={}
    linked=False
    for name, maximum in LIMITS.items():
        source=root/name
        info=source.lstat()
        if stat.S_ISLNK(info.st_mode):
            linked=True
            target=_CACHE_LINK.fullmatch(os.readlink(source))
            if root.parent.name!="snapshots" or not _HEX.fullmatch(root.name) or target is None:
                raise CaptionCacheError("Unsupported local caption cache link.")
            source=root.parent.parent/"blobs"/target[1]
            if source.resolve(strict=True)!=source:
                raise CaptionCacheError("Unsupported local caption cache blob.")
            info=source.lstat()
        if not _bounded_regular(info,maximum):
            raise CaptionCacheError("Unsupported local caption model file.")
        sources[name]=source
    return sources,linked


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
        sources,linked=model_sources(root)
        if not linked:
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
                    with os.fdopen(os.open(sources[name],_FILE_FLAGS),"rb") as source:
                        info=os.fstat(source.fileno())
                        if not _bounded_regular(info,maximum) or getattr(info,"st_flags",0) & _LOCKED_FLAGS:
                            raise CaptionCacheError("The local caption cache changed.")
                        cloner(source.fileno(),directory_fd,name)
                    _hash_clone(directory_fd,name,maximum,pins[name],stop)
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
