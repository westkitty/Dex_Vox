"""Owner-only local setting for the optional native caption lane. No HTTP controls."""
from contextlib import contextmanager
from functools import lru_cache
import errno
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys


MARKER = "native-captions.v1.json"
_KEYS = {"version", "model", "config_sha256", "weights_sha256"}
_MAX_SIZE = 4096
_PIN = re.compile(r"[a-f0-9]{64}\Z")
_READ = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK


class CaptionPreferenceError(ValueError):
    """Redacted local preference failure."""


def _stamp(info):
    return (info.st_dev,info.st_ino,info.st_uid,info.st_mode,info.st_nlink,info.st_size,
            info.st_mtime_ns,info.st_ctime_ns)


@lru_cache(maxsize=1)
def _darwin_acl():
    import ctypes
    lib=ctypes.CDLL("/usr/lib/libSystem.B.dylib",use_errno=True)
    pointer=ctypes.c_void_p
    signatures={"acl_get_fd_np":((ctypes.c_int,ctypes.c_int),pointer),
                "acl_valid":((pointer,),ctypes.c_int),
                "acl_get_entry":((pointer,ctypes.c_int,ctypes.POINTER(pointer)),ctypes.c_int),
                "acl_free":((pointer,),ctypes.c_int)}
    for name,(arguments,result) in signatures.items():
        call=getattr(lib,name)
        call.argtypes,call.restype=arguments,result
    return lib


def _require_private_acl(fd):
    if sys.platform!="darwin":
        return  # Production caption host and enable CLI require Apple Silicon.
    import ctypes
    lib=_darwin_acl()
    # Apple sys/acl.h: ACL_TYPE_EXTENDED=0x100, ACL_FIRST_ENTRY=0.
    ctypes.set_errno(0)
    acl=lib.acl_get_fd_np(fd,0x100)
    if acl==ctypes.c_void_p(-1).value:
        raise CaptionPreferenceError("The native caption path lacks a verified private access policy.")
    if acl:
        try:
            entry=ctypes.c_void_p()
            if lib.acl_valid(acl)==0:
                ctypes.set_errno(0)
                if lib.acl_get_entry(acl,0,ctypes.byref(entry))==-1 and ctypes.get_errno()==errno.EINVAL:
                    return  # A validated empty Darwin ACL has no first entry.
        finally:
            lib.acl_free(acl)
    elif ctypes.get_errno()==errno.ENOENT:
        return  # Exact open descriptor, but no extended ACL.
    raise CaptionPreferenceError("The native caption path lacks a verified private access policy.")


@contextmanager
def _data_directory(root):
    if not root.is_absolute() or root.resolve(strict=True)!=root:
        raise CaptionPreferenceError("Use the exact existing canonical Dex Vox data directory.")
    fd=os.open(root,_READ | os.O_DIRECTORY)
    try:
        original=os.fstat(fd)
        if (not stat.S_ISDIR(original.st_mode) or original.st_uid!=os.getuid()
                or stat.S_IMODE(original.st_mode)!=0o700 or _stamp(root.lstat())!=_stamp(original)):
            raise CaptionPreferenceError("Native captions require an existing owner-only Dex Vox data directory.")
        _require_private_acl(fd)
        try:
            store=os.stat("studio.sqlite3",dir_fd=fd,follow_symlinks=False)
        except FileNotFoundError:
            raise CaptionPreferenceError("The existing private Dex Vox studio database was not found.") from None
        if (not stat.S_ISREG(store.st_mode) or store.st_uid!=os.getuid()
                or stat.S_IMODE(store.st_mode)!=0o600 or store.st_nlink!=1):
            raise CaptionPreferenceError("The existing Dex Vox studio database is not an owner file.")
        yield fd
    finally:
        os.close(fd)


def _record_info(fd):
    info=os.stat(MARKER,dir_fd=fd,follow_symlinks=False)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid()
            or stat.S_IMODE(info.st_mode)!=0o600 or info.st_nlink!=1 or info.st_size>_MAX_SIZE):
        raise CaptionPreferenceError("The native caption record is not a private owner file.")
    return info


def _unique(pairs):
    result={}
    for name,value in pairs:
        if name in result:
            raise CaptionPreferenceError("Invalid native caption record.")
        result[name]=value
    return result


def _decode(contents,model):
    record=json.loads(contents,object_pairs_hook=_unique)
    if (type(record) is not dict or set(record)!=_KEYS or type(record["version"]) is not int
            or record["version"]!=1 or record["model"]!=str(model)):
        raise CaptionPreferenceError("Native caption record does not match the configured model.")
    config,weights=record["config_sha256"],record["weights_sha256"]
    if any(type(pin) is not str or not _PIN.fullmatch(pin) for pin in (config,weights)):
        raise CaptionPreferenceError("Native caption record requires two exact model checksums.")
    return config,weights


def _read_record(fd,model):
    stamp=_stamp(_record_info(fd))
    with os.fdopen(os.open(MARKER,_READ,dir_fd=fd),"rb") as record:
        _require_private_acl(record.fileno())
        if _stamp(os.fstat(record.fileno()))!=stamp:
            raise CaptionPreferenceError("Native caption record changed.")
        contents=record.read(_MAX_SIZE+1)
        if (_stamp(os.fstat(record.fileno()))!=stamp or _stamp(_record_info(fd))!=stamp
                or len(contents)>_MAX_SIZE):
            raise CaptionPreferenceError("Native caption record changed.")
    return _decode(contents,model)


def caption_pins(root,model):
    """A small local read only, never model hashing or worker initialization."""
    try:
        with _data_directory(root) as directory:
            return _read_record(directory,model)
    except (OSError,ValueError,TypeError,RuntimeError,AttributeError):
        return None


def _verify_model_pins(model,config,weights):
    from scripts.mlx_hardware_acceptance import _require_seatbelt, _scan
    from .native_caption_cache import _model_assets, LIMITS
    _require_seatbelt()
    assets=_model_assets(model)
    for (name,maximum),pin in zip(LIMITS.items(),(config,weights),strict=True):
        _scan(assets[name].path,pin,maximum)
    if _model_assets(model)!=assets:
        raise CaptionPreferenceError("The configured native caption model changed during verification.")


def enable(root,model,config,weights,*,verify=_verify_model_pins):
    if not model.is_absolute() or model.resolve(strict=True)!=model or not model.is_dir():
        raise CaptionPreferenceError("Use the exact existing canonical configured model directory.")
    contents=json.dumps({"version":1,"model":str(model),"config_sha256":config,"weights_sha256":weights},
                        sort_keys=True,ensure_ascii=True,separators=(",",":")).encode("ascii")
    if len(contents)>_MAX_SIZE:
        raise CaptionPreferenceError("The model path is too long for the native caption record.")
    _decode(contents,model)
    with _data_directory(root) as directory:
        try:
            existing=_read_record(directory,model)
        except FileNotFoundError:
            existing=None
        if existing is not None and existing!=(config,weights):
            raise CaptionPreferenceError("Disable the existing native caption record before changing its pins.")
        verify(model,config,weights)
        if existing is not None:
            return False
        staging="."+MARKER+".tmp-"+secrets.token_hex(16)
        fd=os.open(staging,os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,0o600,dir_fd=directory)
        try:
            with os.fdopen(fd,"wb") as file:
                # This touches only a file we just created, not existing data.
                os.fchmod(file.fileno(),0o600)
                _require_private_acl(file.fileno())
                file.write(contents)
                file.flush()
                os.fsync(file.fileno())
            # No existing path is replaced, including malformed or insecure
            # ones. The brief two-link phase cannot pass the reader checks.
            os.link(staging,MARKER,src_dir_fd=directory,dst_dir_fd=directory,follow_symlinks=False)
        finally:
            os.unlink(staging,dir_fd=directory)
        return True


def disable(root):
    with _data_directory(root) as directory:
        try:
            stamp=_stamp(_record_info(directory))
            with os.fdopen(os.open(MARKER,_READ,dir_fd=directory),"rb") as record:
                _require_private_acl(record.fileno())
                if _stamp(os.fstat(record.fileno()))!=stamp or _stamp(_record_info(directory))!=stamp:
                    raise CaptionPreferenceError("Native caption record changed.")
        except FileNotFoundError:
            return False
        os.unlink(MARKER,dir_fd=directory)
        return True


def main():
    from argparse import ArgumentParser
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("enable","disable","status"))
    parser.add_argument("--data",required=True,type=Path)
    parser.add_argument("--model-dir",type=Path)
    parser.add_argument("--config-sha256")
    parser.add_argument("--weights-sha256")
    args=parser.parse_args()
    try:
        pins=(args.config_sha256,args.weights_sha256)
        if args.action=="enable":
            if not args.model_dir or not all(pins):
                parser.error("Enable needs the configured model and both exact approved model digests.")
            changed=enable(args.data,args.model_dir,*pins)
            result={"local_preference":"enabled","changed":changed,"live_availability_verified":False}
        elif args.action=="disable":
            if args.model_dir or any(pins):
                parser.error("Disable needs only the existing Dex Vox data directory.")
            changed=disable(args.data)
            result={"local_preference":"disabled","changed":changed,"live_availability_verified":False}
        else:
            if not args.model_dir or any(pins):
                parser.error("Status needs the existing data directory and configured model directory.")
            result={"local_preference":"enabled" if caption_pins(args.data,args.model_dir) else "off_or_unreadable",
                    "live_availability_verified":False}
        print(json.dumps(result,sort_keys=True))
    except CaptionPreferenceError as error:
        parser.exit(2,str(error)+"\n")
    except Exception:
        parser.exit(2,"The local native caption preference could not be safely verified or changed.\n")


if __name__=="__main__":
    main()
