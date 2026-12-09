"""Small, private spelling hints for an explicitly reviewed Live Talk session."""

def spelling_hints(pronunciations):
    """Only the written form of simple terms. Never send prompts or recaps."""
    terms = []
    size = 0
    seen = set()
    for row in pronunciations:
        if not isinstance(row, dict):
            continue
        written = row.get("text")
        if (not isinstance(written, str) or not 2 <= len(written) <= 40
                or not written[0].isalpha() or not written[-1].isalpha()
                or not all(c.isalpha() or c in " '-’" for c in written)
                or "  " in written or len(written.split()) > 4):
            continue
        if written.casefold() in seen:
            continue
        if size + len(written) > 160 or len(terms) == 8:
            break
        size += len(written) + 2
        terms.append(written)
        seen.add(written.casefold())
    return tuple(terms)
