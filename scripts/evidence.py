"""Local question-to-passage checks. Scores are ranking evidence, not probabilities."""

from __future__ import annotations
import hashlib
import re
import unicodedata
from pathlib import Path

from .fact_fields import parse
from .evidence_context import conditions, high_wording_overlap

MODEL = "onnx-community/bge-reranker-v2-m3-ONNX"
REVISION = "sha256:912fc1215c2dbff6499700534bd8d31253af01573861abbfc43afd1fab6cce5d"
FILES = {
    "model.onnx": "912fc1215c2dbff6499700534bd8d31253af01573861abbfc43afd1fab6cce5d",
    "tokenizer.json": "8bf8afbfd11306bd872018c53bfdf2e160a56f8edbcf49933324404791c148d3",
}


class PairScorer:
    """One immutable, local ONNX session, no persistent question or text cache."""

    def __init__(self, directory: Path):
        def checked(name):
            p = directory / name
            if p.is_symlink() or not p.is_file() or p.stat().st_size > 576_000_000:
                raise ValueError("EVIDENCE_MODEL_UNAVAILABLE")
            data = p.read_bytes()
            if hashlib.sha256(data).hexdigest() != FILES[name]:
                raise ValueError("EVIDENCE_MODEL_CHANGED")
            return data

        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.np = np
        options = ort.SessionOptions()
        options.intra_op_num_threads = 4
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            checked("model.onnx"), options, providers=["CPUExecutionProvider"]
        )
        self.tokenizer = Tokenizer.from_str(checked("tokenizer.json").decode())
        self.tokenizer.enable_padding(pad_id=1, pad_token="<pad>")
        if [v.name for v in self.session.get_inputs()] != ["input_ids", "attention_mask"]:
            raise ValueError("EVIDENCE_MODEL_CONTRACT")

    def score(self, pairs):
        if not pairs:
            return []
        if len(pairs) > 32 or any(len(q) > 2048 or len(p) > 8192 for q, p in pairs):
            raise ValueError("EVIDENCE_WINDOW_EXCEEDED")
        encoded = self.tokenizer.encode_batch(pairs)
        if any(len(x.ids) > 512 or x.overflowing for x in encoded):
            raise ValueError("EVIDENCE_WINDOW_EXCEEDED")
        scores = self.session.run(
            ["logits"],
            {
                "input_ids": self.np.asarray([x.ids for x in encoded], dtype="int64"),
                "attention_mask": self.np.asarray(
                    [x.attention_mask for x in encoded], dtype="int64"
                ),
            },
        )[0]
        if scores.shape != (len(pairs), 1) or not self.np.isfinite(scores).all():
            raise ValueError("EVIDENCE_SCORE_INVALID")
        return scores[:, 0].tolist()


def supplement(original, dense, sparse, eligible):
    """Retrieve neighbors in the existing scope, without relying on a lexical veto."""
    order = list(original)
    best = max((dense.get(k, 0) for k in eligible), default=0)
    if not order and best < 0.40:
        return order
    floor = max(0.31, best - 0.22)
    extra = [k for k in eligible if k not in order and dense.get(k, 0) >= floor]
    extra.sort(key=lambda k: (-dense[k], -sparse.get(k, 0), k))
    return order + extra[: max(0, 5 - len(order))]


# Necessary signals only. Presence of a unit is never proof of the answer.
_NUMBER = (
    r"(?:\d+(?:\.\d+)?|[零〇一二两三四五六七八九十百千万半]+|"
    r"\b(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"dozen|fifteen|twenty|thirty|forty|fifty|sixty|hundred|half)\b)\s*"
)
_COUNT = r"本|台|份|箱|张|件|组|袋|套|名|人|位|个|支|次|条|根|辆|瓶|册|桶|把|页|封|间|只|种|双|场|块|席|盘|包|层|颗|行|个名额"
_DURATION = (
    r"(?:个)?(?:工作日|交易日|自然日|日历日|小时|分钟|秒钟?|天|日|星期|礼拜|周|月|年|时|分)"
    r"|(?:(?:working|business|calendar)\s+)?(?:seconds?|minutes?|hours?|days?|weeks?|months?|years?)\b"
)
_TIME = (
    rf"{_NUMBER}(?:{_DURATION})|(?<!\d)\d{{1,2}}:\d{{2}}|[上中下早晚]午|早上|夜间|次日|当天|"
    r"当日|实时|立即|随时|周[一二三四五六日天]|[零一二三四五六七八九十\d]+点|"
    r"\b(?:overnight|noon|midnight|immediately|daily|weekly|monthly|annually|"
    r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|tomorrow|today)\b"
)
_CHECKS = [
    (
        "mass",
        r"多重|重量|载重|多少克|(?:多少|几)(?:公斤|千克|斤|克)|\b(?:weigh\w*|how heavy|kilograms?|pounds?)\b",
        _NUMBER
        + r"(?:公斤|千克|毫克|克|斤|吨|千磅|kg\b|g\b|lbs?\b|pounds?\b|kilograms?\b|grams?\b|tons?\b)",
    ),
    (
        "temperature",
        r"温度|几度|多少度|\b(?:temperature|degrees?|fahrenheit|celsius)\b",
        r"°\s*[cf]|摄氏|华氏|零下|[零一二三四五六七八九十百两\d]\s*度|degrees?\b|celsius|fahrenheit",
    ),
    (
        "money",
        r"多少钱|几元|多少元|什么价|价格|单价|金额|费用|收费|收多少|押金.{0,5}多少|"
        r"\b(?:price|pricing|costs?|fees?|charge|how much money|how much is|how much .*pay)\b",
        r"[$¥€£₹￥]|\d\s*(?:元|块钱|美元|欧元|美金|港币|%|rmb|usd)|[零一二三四五六七八九十百千万]元|"
        r"免费|不收取|不收费|免收|无偿|按实|全额|半价|币种|\b(?:free|no charge|dollars?|euros?|yuan|usd|cny)\b",
    ),
    (
        "time",
        r"几点|几时|何时|什么时候|多久|多长时间|多长时[段间]|什么时间|哪[天年日]|时间上限|"
        r"(?:几|多少)(?:个)?(?:小时|秒|分钟|天|工作日|周|月|年)|哪一年|"
        r"\b(?:what time|what year|which year|which day|how many (?:business |working )?(?:days?|hours?|weeks?|months?|minutes?))\b",
        _TIME,
    ),
    (
        "distance",
        r"多少(?:厘|毫|千|公)?米|多宽|多高|多厚|长度|高度|宽度|厚度|\bhow (?:wide|high|tall|deep|thick|far)\b",
        _NUMBER
        + r"(?:公分|毫米|厘米|公里|千米|米|英寸|英尺|(?:c|m|k)?m\b|(?:centi|milli|kilo)?met(?:er|re)s?\b|inches|feet|miles?)",
    ),
    (
        "volume",
        r"多少毫升|几升|多少升|how many (?:milli)?lit(?:er|re)s",
        _NUMBER + r"(?:毫升|升|ml\b|l\b|(?:milli)?lit(?:er|re)s?)",
    ),
    (
        "clock",
        r"几点|时刻|\b(?:what time|at which time|time of day)\b",
        r"(?<!\d)(?:[01]?\d|2[0-3]):[0-5]\d(?!\d)|\d\s*(?:am|pm|a\.m\.|p\.m\.)|[一二三四五六七八九十两\d](?:点|时整)|noon|midnight|午夜|正午",
    ),
    (
        "color",
        r"(?:什么|哪种|哪个)颜色|\b(?:what|which) colou?r",
        r"[红橙黄绿青蓝紫白黑灰棕褐粉金银]色?|\b(?:red|green|purple|blue|black|white|yellow|orange|gray|grey|pink|silver|gold|brown|amber|violet|teal)\b|#[0-9a-f]{6}",
    ),
    (
        "quantity",
        rf"(?<![好哪那这])(?:几|多少)(?:{_COUNT})(?!月|工作日|小时|星期|自然日)|\bhow many (?!business |working |minutes?|hours?|days?|weeks?|months?|years?)",
        rf"{_NUMBER}(?:{_COUNT})(?!月|小时|星期|工作日|自然日)|\b(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|twelve|twenty) "
        r"(?!(?:calendar |business |working )?(?:years?|months?|weeks?|days?|minutes?|hours?|seconds?)\b)[a-z]+|不限|无限|不限量|unlimited",
    ),
]
_CHECKS = [(name, re.compile(ask), re.compile(signal)) for name, ask, signal in _CHECKS]
_EVENTS = [
    (
        "retention",
        r"保管(?:期|几|多久)|保留(?:期|几|多久)|保存(?:期|几|多久)|存(?:几天|多久)|retention period|how long .{0,32}(?:stored|kept|retained)",
        r"保管|保留|保存|存放|寄存|暂存|留存|存储|留置|封存|存期|storage|stor(?:e|ed|ing)\b|kept|keep|retain",
    ),
    (
        "settlement",
        r"到账|入账|打款|收款|汇款|credited|paid out|payment arrive",
        r"到账|入账|打款|收款|汇款|退回|原路退|退款|付款|放款|划款|转账|结算|支付|credit|payout|paid|transfer",
    ),
    (
        "refund",
        r"退款|退回.{0,4}(?:钱|款|押金)|refund",
        r"退还|退回|退款|退费|退票|退钱|返还|原路退|refund|reimburse|deposit .{0,15}return",
    ),
    ("cancellation", r"取消|撤销|cancel(?:lation)?\b", r"取消|撤销|作废|撤回|cancel|withdraw"),
]
_EVENTS = [(name, re.compile(ask), re.compile(signal)) for name, ask, signal in _EVENTS]


# Concrete requested measures cannot be supplied by a different number
# elsewhere in a policy. Alternative units in the same dimension are possible.
_MEASURES = (
    (r"几本|多少本|how many (?:books|volumes)", r"本|册|books?|volumes?"),
    (r"(?:几|多少)件|how many (?:pieces|items)", r"件|pieces?|items?"),
    (r"(?:几|多少)次|how many times", r"次|times?|回|rounds?"),
    (
        r"(?:几|多少)(?:个)?(?:工作日|自然日|天)|how many (?:working |calendar |business )?days",
        r"(?:个)?(?:工作日|自然日|天|日|周|星期|月)|(?:working |calendar |business )?(?:days?|weeks?|months?)",
    ),
)
_MEASURES = [
    (re.compile(ask), re.compile(_NUMBER + "(?:" + units + ")")) for ask, units in _MEASURES
]

_MULTI = re.compile(
    r"(?:分别|以及|另一个|同时|还(?:要|得|需)|又(?:该|要)|[？?].{3}|\band\b|\balso\b|\bboth\b|[、；;])"
)
_SPECIFIC = re.compile(
    r"多少|几[天周年月度次个件本点]|谁|哪种|哪家|哪位|哪个|品牌|规格|型号|上限|下限|高[度矮]|"
    r"\b(?:how (?:many|much|long|often|wide|tall|far)|who|whose|which|what (?!should|if|do|can|would))\b"
)


def missing_evidence(query, body):
    q = unicodedata.normalize("NFKC", query).casefold()
    text = unicodedata.normalize("NFKC", body).casefold()
    missing = conditions(q, text)
    fields = parse(text)
    value = fields["value"] if fields else text
    if fields:
        text = fields["attribute"] + " " + value
    for name, ask, signal in _CHECKS:
        if ask.search(q) and not signal.search(value):
            missing.append(name)
    for ask, signal in _MEASURES:
        if (
            ask.search(q)
            and not signal.search(value)
            and not re.search(r"不限|无限|unlimited|no limit", value)
        ):
            missing.append("requested_measure")
    for name, ask, signal in _EVENTS:
        if ask.search(q) and not signal.search(text):
            missing.append(name)
    return missing


def choose(questions, entries, scorer, limit):
    """Rank bounded passages. Return only actual candidates and an abstention reason."""
    if not entries:
        return [], "insufficient"
    original = questions[0].strip().casefold()
    exact = [e for e in entries if e["key"].casefold() == original]
    if exact and len(questions) == 1:
        return (exact, "key_lookup") if len(exact) == 1 else ([], "ambiguous_key")
    # Avoid silent prefix matches. A partial comparison must not masquerade as a full check.
    try:
        scores = [scorer.score([(q, e["body"]) for e in entries]) for q in questions]
    except ValueError as exc:
        if str(exc) != "EVIDENCE_WINDOW_EXCEEDED":
            raise
        return [], "window_exceeded"
    multi = len(questions) > 1 or bool(_MULTI.search(original))
    # Calibrated on historical synthetic questions for this model revision.
    # A request for a concrete attribute needs stronger evidence than an open paraphrase.
    threshold = 1.5 if _SPECIFIC.search(original) and not multi else -1.5
    ranked = []
    for i, record in enumerate(entries):
        missing = [set(missing_evidence(q, record["body"])) for q in questions]
        eligible = [v[i] for v, gaps in zip(scores, missing) if not gaps]
        value = max(eligible, default=float("-inf"))
        # A compound question may require more than one source. A partial
        # match can contribute only alongside independent, complementary support.
        if multi:
            value = max(value, scores[0][i] - 1.0)
        # Lexically close single-fact queries can differ in just one crucial
        # condition. This additional floor is specific to the pinned model.
        # Structured labels repeat predictable words. Their value and
        # conditions have already been tested separately, so the prose-only
        # overlap penalty would count boilerplate as evidence of a near miss.
        prose = parse(record["body"]) is None
        cutoff = (
            5.5
            if prose and not multi and high_wording_overlap(original, record["body"])
            else threshold
        )
        if value >= cutoff:
            ranked.append((value, record, missing[0]))
    if not ranked:
        return [], "insufficient"
    ranked.sort(key=lambda row: (-row[0], row[1]["key"], row[1]["id"]))
    cutoff = ranked[0][0] - (5 if multi else 1.5)
    ranked = [row for row in ranked[:limit] if row[0] >= cutoff]
    if set.intersection(*(gaps for _, _, gaps in ranked)):
        return [], "insufficient"
    kept = []
    for value, record, gaps in ranked:
        record["vector_pointer"]["evidence_score"] = round(value, 5)
        record["vector_pointer"]["partial_evidence"] = bool(gaps)
        kept.append(record)
    return kept, "supported_candidate"
