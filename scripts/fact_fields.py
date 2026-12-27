"""One claim per optional structured upload, stored in the normal reviewed body."""

from __future__ import annotations
import unicodedata

LABELS = (("subject", "对象"), ("attribute", "属性"), ("value", "内容"), ("conditions", "条件"))
REQUIRED = {"subject", "attribute", "value"}


def render(fact):
    if not isinstance(fact, dict) or not REQUIRED <= set(fact) <= REQUIRED | {"conditions"}:
        raise ValueError("FACT_FIELDS_INVALID")
    lines = []
    for key, name in LABELS:
        if key not in fact:
            continue
        text = fact[key]
        if (
            not isinstance(text, str)
            or not text.strip()
            or len(text) > (2048 if key in ("value", "conditions") else 160)
            or any(unicodedata.category(c) in {"Cc", "Zl", "Zp"} for c in text)
        ):
            raise ValueError("FACT_FIELD_INVALID")
        lines.append(name + "：" + text.strip())
    return "\n".join(lines)


def parse(body):
    # The canonical writer normalizes full-width punctuation with NFKC.
    lines = body.splitlines()
    if len(lines) not in (3, 4):
        return None
    result = {}
    for line, (key, name) in zip(lines, LABELS):
        if not line.startswith((name + ":", name + "：")):
            return None
        text = line[len(name) + 1 :].strip()
        if not text:
            return None
        result[key] = text
    return result
