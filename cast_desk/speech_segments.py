"""Bounded streaming speech phrases, independent of text reply length."""
import re

_SOFT_MAX = 156
_HARD_MAX = 320
_MIN_PHRASE = 17
_END = re.compile(r"""[.!?]+["'”’»…)\]}]*(?=\s)""")
_ABBREVIATION = re.compile(
    r"(?i)\b(?:dr|mr|mrs|ms|prof|st|sr|jr|vs|etc|fig|no|e\.g|i\.e|(?:[a-z]\.)+[a-z])\.$"
)
_INITIAL = re.compile(r"(?<![\w.])[A-Z]\.$")
_MAX_TEXT_CHARS = 3000


def _next_cut(pending):
    # Lookahead uses the same prefix whether the model sends whole paragraphs
    # or individual deltas. Never mistake a decimal/version dot for a boundary.
    prefix=pending[:_SOFT_MAX+1]
    for end in _END.finditer(prefix):
        if end.end()<_MIN_PHRASE:
            continue
        if end.group().startswith(".") and not any(p in end.group() for p in "!?"):
            before=pending[:end.start()+1]
            if end.group().startswith("..") or _ABBREVIATION.search(before) or _INITIAL.search(before):
                continue
        return end.end()
    if len(pending)>_SOFT_MAX:
        for i in range(_SOFT_MAX-1,_SOFT_MAX//2-1,-1):
            if pending[i].isspace():
                before=pending[:i].rstrip()
                if not (_ABBREVIATION.search(before) or _INITIAL.search(before)):
                    return i
        # Do not retain an unbroken model token without bound.
        for i in range(_SOFT_MAX,min(len(pending),_HARD_MAX)):
            if pending[i].isspace():
                return i
        if len(pending)>_HARD_MAX:
            return _HARD_MAX
    return None


def sentences(parts, stop):
    pending=""
    source=iter(parts)
    while not stop.is_set():
        try:
            part=next(source)
        except StopIteration:
            break
        if stop.is_set():
            return
        pending=(pending+part).lstrip()
        while not stop.is_set() and (cut:=_next_cut(pending)) is not None:
            phrase,pending=pending[:cut].rstrip(),pending[cut:].lstrip()
            if phrase:
                yield phrase
    if pending and not stop.is_set():
        yield pending.rstrip()


def text_reply(parts,stop):
    """Retain the model's text up to its own explicit, independent limit."""
    stored=[]
    remaining=_MAX_TEXT_CHARS
    for part in parts:
        if stop.is_set():
            return ""
        if not stored:
            part=part.lstrip()
        kept=part[:remaining]
        if kept:
            stored.append(kept)
            remaining-=len(kept)
        tail=part[len(kept):]
        # Provider padding is not visible content. Only mark truncation after
        # seeing omitted non-whitespace; never store overflow while checking.
        if tail and not tail.isspace():
            return "".join(stored).rstrip()+"…"
    return "" if stop.is_set() else "".join(stored).strip()
