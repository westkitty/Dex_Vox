"""Owner-authored literal canon checks. No persistence, models, or network."""
from __future__ import annotations

import re
import unicodedata

MAX_REPLY = 16_384
MAX_RULES = 32
MAX_TERMS = 16


def _tokens(text: str) -> tuple[str, ...]:
    normalized = unicodedata.normalize("NFKC", text).casefold().replace("’", "'")
    return tuple(re.findall(r"[^\W_]+(?:'[^\W_]+)*", normalized))


def _phrase(text: object) -> tuple[str, ...]:
    if not isinstance(text, str) or not 1 <= len(text) <= 160:
        raise ValueError("Invalid phrase.")
    if not (tokens := _tokens(text)) or len(tokens) > 16:
        raise ValueError("Phrase must have 1–16 words.")
    return tokens


def review(contract: object, reply: object) -> dict:
    """Return rule numbers and review reasons only, never private rule/reply text."""
    if (not isinstance(contract, dict) or set(contract) != {"version", "rules"}
            or type(contract["version"]) is not int or contract["version"] != 1):
        raise ValueError("Expected a version 1 canon contract.")
    rules = contract["rules"]
    if not isinstance(rules, list) or not 1 <= len(rules) <= MAX_RULES:
        raise ValueError("Expected 1–32 canon rules.")
    if not isinstance(reply, str) or not reply.strip() or len(reply) > MAX_REPLY:
        raise ValueError("Expected a nonempty reply of at most 16,384 characters.")
    tokens = _tokens(reply)
    indexes: dict[tuple[str, ...], bool] = {}

    def has(phrase: tuple[str, ...]) -> bool:
        if phrase not in indexes:
            size = len(phrase)
            indexes[phrase] = any(tokens[pos:pos + size] == phrase
                                  for pos in range(len(tokens) - size + 1))
        return indexes[phrase]

    findings = []
    checked = 0
    for idx, rule in enumerate(rules, 1):
        if not isinstance(rule, dict) or set(rule) - {"kind", "phrases", "when"}:
            raise ValueError(f"Invalid canon rule {idx}.")
        kind, phrases = rule.get("kind"), rule.get("phrases")
        if kind not in ("require", "avoid", "review") or not isinstance(phrases, list) or not 1 <= len(phrases) <= MAX_TERMS:
            raise ValueError(f"Invalid canon rule {idx}.")
        try:
            needles = tuple(_phrase(term) for term in phrases)
            gate = _phrase(rule["when"]) if "when" in rule else None
        except ValueError:
            raise ValueError(f"Invalid phrase in canon rule {idx}.") from None
        if len(set(needles)) != len(needles):
            raise ValueError(f"Duplicate phrase in canon rule {idx}.")
        if gate and not has(gate):
            continue
        checked += 1
        matches = sum(map(has, needles))
        if kind == "require" and matches != len(needles):
            findings.append({"rule": idx, "finding": "required_phrase_missing", "count": len(needles) - matches})
        elif matches and kind in ("avoid", "review"):
            findings.append({"rule": idx, "finding": "avoided_phrase_found" if kind == "avoid" else "human_review", "count": matches})
    return {"version": 1, "rules_total": len(rules), "rules_checked": checked, "findings": findings,
            "verdict": "human_review_needed" if findings else "no_literal_flags",
            "semantic_verdict": "not_assessed"}
