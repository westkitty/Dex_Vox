"""Fail closed on Ollama cloud aliases even when the HTTP broker is loopback."""

import re
from .studio import Problem

_DIGEST = re.compile(r"(?:sha256:)?([0-9a-fA-F]{64})")
# Treat obvious cloud spellings as unsupported even if catalog metadata is incomplete.
_CLOUD_NAME = re.compile(r"(^|[/:._-])cloud($|[/:._-])",re.I)

def remote_metadata(record):
    if not isinstance(record,dict):
        return True
    details=record.get("details")
    return any(row.get(k) for row in (record,details if isinstance(details,dict) else {})
               for k in ("remote_model","remote_host"))

def local_catalog(reply):
    rows=reply.get("models") if isinstance(reply,dict) else None
    if not isinstance(rows,list):
        raise Problem("The local Ollama catalog could not be verified.")
    allowed,seen={},set()
    for row in rows:
        if not isinstance(row,dict):
            continue
        name=row.get("name")
        if not isinstance(name,str) or not name or len(name)>180:
            continue
        if name in seen:
            allowed.pop(name,None)
            continue
        seen.add(name)
        match=_DIGEST.fullmatch(row.get("digest","")) if isinstance(row.get("digest"),str) else None
        if not match or remote_metadata(row) or _CLOUD_NAME.search(name) or _CLOUD_NAME.search(str(row.get("model",""))):
            continue
        allowed[name]=match[1].lower()
    return allowed

def configured_name(requested,names):
    if not isinstance(requested,str):
        return None
    if requested in names:
        return requested
    return requested+":latest" if ":" not in requested and requested+":latest" in names else None
