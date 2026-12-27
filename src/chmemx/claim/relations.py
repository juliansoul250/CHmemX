"""Surface evidence helps distinguish small substitutions from a free paraphrase."""

import re
import unicodedata
from difflib import SequenceMatcher

_PARTICLE = re.compile(
    r"^[的在由从于对到向并和还呢吗了着有将把要该需后前而且可应才先给里会请能够当得或是这那谁什么何时几多少哪个做按来就说我你们用上下个每各其与时为完都需须]{1,4}$"
)
_COMPOUND = re.compile(r"[?？].{2,}|分别|各自|还有|又要|还需|以及|\b(?:and|both|also|each)\b")
_TOKEN = re.compile(r"[\u3400-\u9fff]|[a-z0-9]+")
_PRONOUN = re.compile(r"这[次份批张个项]|那[个批份项]|\b(?:it|this|that|they|them)\b")
_CONDITIONAL = re.compile(
    r"如果|若|除外|例外|另|才|仅|普通|早于|[之以][前后]|\b(?:if|only|unless|otherwise|except|regular|before|earlier)\b"
)


def terms(text):
    return _TOKEN.findall(unicodedata.normalize("NFKC", text).casefold())


def argument_shift(q, body):
    """Reject a changed short content span inside an otherwise identical frame."""
    x, y = terms(q), terms(body)
    if len(x) < 9 or len(x) > 160 or len(y) > 600:
        return False
    ops = SequenceMatcher(a=x, b=y, autojunk=False).get_opcodes()
    for pos, (kind, i, j, k, l) in enumerate(ops):
        if kind != "replace" or not 0 < pos < len(ops) - 1 or not (j - i <= 3 and l - k <= 3):
            continue
        left, right = ops[pos - 1], ops[pos + 1]
        if not (
            left[0] == right[0] == "equal"
            and i - left[1] >= 2
            and right[2] - j >= 2
            and i - left[1] + right[2] - j >= 8
        ):
            continue
        a, b = "".join(x[i:j]), "".join(y[k:l])
        if (
            re.search("哪|何|谁|几|多久|什么", a)
            or _PARTICLE.fullmatch(a)
            or _PARTICLE.fullmatch(b)
        ):
            continue
        if a not in "".join(y) and b not in "".join(x):
            return True
    return False


def relationship(q, bodies):
    q = unicodedata.normalize("NFKC", q).casefold()
    text = " ".join(bodies).casefold()
    words = terms(q)
    many = len(bodies) > 1
    vague = (
        not many
        and bool(_CONDITIONAL.search(text))
        and (
            (len(words) < 18 and _PRONOUN.search(q))
            or (len(words) < 9 and re.search("[a-z]", q) and not re.search(r"\d", q))
        )
    )
    if vague and re.search("[a-z]", q) and len(words) >= 10:
        vague = False
    shift = not many and argument_shift(q, text)
    specific = re.findall(r"(?=([\u3400-\u9fff]{2}))", q)
    loose = len(specific) >= 8 and sum(t in text for t in specific) < 0.18 * len(specific)
    return bool(vague), bool(shift), bool(loose), many


def accept(features, margin, proof, audit, subject):
    """Check the object separately from the event. Scores are not probabilities."""
    vague, shift, loose, many = features
    if margin <= 0 or proof < -1.75:
        return False
    if many:
        # Independent subquestions can require complementary passages.
        return audit >= -3 and proof + audit >= -2.25
    if (vague and subject < 2.0) or (shift and subject < 3.5):
        return False
    if loose:
        return subject >= -2.5 and audit >= -3 and proof + audit >= -2.25
    if subject < -0.25:
        return False
    return margin >= 0.5 and proof >= -0.5 and audit >= -2 and proof + audit >= 0
