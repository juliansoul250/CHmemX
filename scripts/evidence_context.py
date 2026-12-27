"""Conservative compatibility checks for explicit qualifiers in a question and a passage."""

import re

_DAY = ("一", "二", "三", "四", "五", "六", "日天")
_ENGLISH = ("mon", "tues", "wednes", "thurs", "fri", "satur", "sun")
_SLOTS = {
    "weekday": [rf"(?:星期|周|礼拜)[{d}]|\b{e}days?\b" for d, e in zip(_DAY, _ENGLISH)],
    "schedule": [
        r"工作日|平日|weekdays?|business days?|working days?|周一[至到-](?:周)?五",
        r"周末|双休日|weekends?",
    ],
    "season": [
        r"春季|春天|春款|春装|\bspring\b",
        r"夏季|夏天|夏款|夏装|\bsummer\b",
        r"秋季|秋天|秋款|秋装|\b(?:autumn|fall)\b",
        r"冬季|冬天|冬款|冬装|\bwinter\b",
    ],
    "language": [
        rf"{cn}(?:语|文)|\b{en}\b"
        for cn, en in (
            ("中", "chinese"),
            ("英", "english"),
            ("日", "japanese"),
            ("西班牙", "spanish"),
            ("德", "german"),
            ("法", "french"),
            ("韩", "korean"),
            ("俄", "russian"),
            ("意大利", "italian"),
        )
    ],
    "audience": [
        r"内部版|内部用|内网版|internal (?:edition|version)",
        r"公开版|外发版|public (?:edition|version)",
    ],
    "edition": [r"测试版|试用版|beta version", r"正式版|release version"],
    "period": [
        r"上午|早上|上午场|\bmorning\b",
        r"下午|午后|\bafternoon\b",
        r"晚上|夜间|\bevening\b|\bnight\b",
    ],
    "media": [
        r"电子版|电子稿|digital (?:copy|edition)",
        r"纸质版|纸本|纸稿|paper (?:copy|edition)",
    ],
}
_SLOTS = {k: tuple(re.compile(p) for p in values) for k, values in _SLOTS.items()}
_VERSION = re.compile(r"(?<![a-z0-9])v\d+(?:\.\d+)*(?![a-z0-9.])")
_FORMAT = re.compile(
    r"(?<![a-z0-9])(?:pdf|png|jpg|jpeg|svg|psd|tiff|csv|xlsx|docx|xml|json|mp4|wav)(?![a-z0-9])"
)
_UNKNOWN = re.compile(
    r"另(?:有|行|走|按).{0,8}(?:规定|流程|处理|标准|通知|安排)|未(?:说明|约定|确定|给出|提供|记录|明确)|"
    r"尚无|暂无|另议|待定|不适用|not (?:specified|covered|defined|yet decided)|separate (?:rules?|polic(?:y|ies))"
)
_MORE = re.compile(r"每天|每日|全年|一周七天|daily|every day|seven days a week")
_WEEKDAY_ASK = re.compile(r"星期几|周几|which day of the week")
_PIXELS = re.compile(r"像素|分辨率|\bpixels?\b|\bresolution\b")
_MEASURE = re.compile(r"(?:几|多少)(?:分钟|小时|秒钟?)|how many (?:minutes|seconds|hours)")


def conditions(question, body):
    missing = []
    clauses = re.split(r"[;；。！？\n]", body)
    for name, patterns in _SLOTS.items():
        requested = [p for p in patterns if p.search(question)]
        if not requested:
            continue
        # A qualifier in a disclaimer does not establish an applicable value.
        present = [p for p in patterns if p.search(body)]
        if name in {"weekday", "schedule"} and _MORE.search(body):
            continue
        if name == "weekday" and not present and _SLOTS["schedule"][0].search(body):
            present = list(patterns[:5])
        if name == "weekday" and not present and _SLOTS["schedule"][1].search(body):
            present = list(patterns[5:])
        if present and all(p not in present for p in requested):
            missing.append(name)
        elif any(
            p.search(body) and not any(p.search(c) and not _UNKNOWN.search(c) for c in clauses)
            for p in requested
        ):
            missing.append("unconfirmed_" + name)
    for name, pattern in (("version", _VERSION), ("format", _FORMAT)):
        wanted = set(pattern.findall(question))
        if wanted and not wanted.intersection(pattern.findall(body)):
            missing.append(name)
    if _WEEKDAY_ASK.search(question) and not any(p.search(body) for p in _SLOTS["weekday"]):
        missing.append("day_of_week")
    if _PIXELS.search(question) and not re.search(r"\d\s*(?:px|像素|pixels?|[x×*]\s*\d)", body):
        missing.append("resolution")
    if _MEASURE.search(question) and not re.search(
        r"(?:\d|[一二三四五六七八九十百半两])\s*(?:分钟|秒|小时)|\b(?:seconds?|minutes?|hours?)\b",
        body,
    ):
        missing.append("duration")
    return missing


_CJK_PAIR = re.compile(r"(?=([\u3400-\u9fff]{2}))")


def high_wording_overlap(query, body):
    """A mostly copied query can hide one changed qualifier. Demand stronger support."""
    grams = _CJK_PAIR.findall(query.casefold())
    if len(grams) < 5:
        return False
    text = "".join(body.casefold().split())
    return sum(gram in text for gram in grams) >= 0.20 * len(grams)
