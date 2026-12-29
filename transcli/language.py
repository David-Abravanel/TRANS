"""Bounded, deterministic sampling. The parser has already removed structure."""
import re
from collections import Counter
from functools import lru_cache


LANGUAGES = dict(
    en="English", he="Hebrew", fr="French", es="Spanish", it="Italian",
    de="German", pt="Portuguese", nl="Dutch", pl="Polish", tr="Turkish",
    ro="Romanian", sv="Swedish", da="Danish", fi="Finnish", cs="Czech",
    hu="Hungarian", id="Indonesian", vi="Vietnamese", ru="Russian",
    uk="Ukrainian", bg="Bulgarian", ar="Arabic", fa="Persian", ur="Urdu",
    el="Greek", hi="Hindi", ja="Japanese", ko="Korean", th="Thai",
    **{"zh-CN": "Chinese (Simplified)", "zh-TW": "Chinese (Traditional)"},
)
SHARED = {
    "latin": "en fr es it de pt nl pl tr ro sv da fi cs hu id vi sk hr sl et lv lt sw af ms sq",
    "cyrillic": "ru uk bg be sr mk",
    "arabic": "ar fa ur",
    "indic": "hi mr",
}
SCRIPTS = (
    ("he", r"[\u0590-\u05ff]"), ("latin", r"[a-zA-Z\u00c0-\u024f\u1e00-\u1eff]"),
    ("cyrillic", r"[\u0400-\u052f]"), ("arabic", r"[\u0600-\u06ff\u0750-\u077f]"),
    ("el", r"[\u0370-\u03ff]"), ("indic", r"[\u0900-\u097f]"),
    ("ja", r"[\u3040-\u30ff]"), ("ko", r"[\uac00-\ud7af]"),
    ("zh-CN", r"[\u3400-\u9fff]"), ("th", r"[\u0e00-\u0e7f]"),
)
PATTERNS = {key: re.compile(expr) for key, expr in SCRIPTS}
UNCERTAIN = "Source language uncertain or unsupported. Specify --from CODE (see --languages)."

# Both varieties use Han. Count distinct, common diagnostic characters so
# a repeated name cannot dominate a sample. Never convert the input text.
_TRADITIONAL = frozenset(
    "這個們為麼來過還說話聽見時後會從對沒讓誰應當裡點樣開關門問題學習"
    "電愛認識覺實經長發現寫讀書請謝歡樂頭夢親帶進離別給錢車運動風"
    "國臺灣語體簡轉換詞萬歲間氣東邊師醫辦嗎與總難場報錯機張聲遠處無"
    "買賣熱飯腦係隻專業廣於變輕飛訴記結準備幫屬"
    "鄭製麗詩聰願視訊網頁龍馬貓漢聖華慶數據試測該濟線權"
)
_SIMPLIFIED = frozenset(
    "这个们为来过还说话听见时会从对没让谁应当点样开关门问题学习"
    "电爱认识觉实经长发现写读书请谢欢乐头梦亲带进离别给钱车运动风"
    "国湾语体简转换词万岁间气东边师医办吗与总难场报错机张声远处无"
    "买卖热饭脑专业广变轻飞诉记结备帮属"
    "郑丽诗聪愿视讯网页龙马猫汉圣华庆数据试测该济线权"
)


def _chinese_variant(letters):
    chars = set(letters)
    traditional = len(chars & _TRADITIONAL)
    simplified = len(chars & _SIMPLIFIED)
    if not (traditional or simplified) or max(traditional, simplified) < 2 * min(traditional, simplified):
        raise ValueError(UNCERTAIN)
    code = "zh-TW" if traditional > simplified else "zh-CN"
    return code, max(traditional, simplified) / (traditional + simplified)


def _windows(units):
    """At most three disjoint windows; bound both characters and rows read."""
    if not units:
        return []
    limit = 2400
    n = len(units)
    if n == 1:
        value = units[0]
        if len(value) <= 450:
            return [value]
        size = min(limit, len(value) // 3)
        mid = len(value) // 2
        return [value[:size], value[mid-size//2:mid-size//2+size], value[-size:]]
    parts = []
    for third in range(3):
        lo, hi = n * third // 3, n * (third + 1) // 3
        if lo == hi:
            continue
        mid = (lo + hi) // 2
        ranges = ([(lo, hi, 1)] if third == 0 else [(hi-1, lo-1, -1)] if third == 2
                  else [(mid-1, lo-1, -1), (mid, hi, 1)])
        chunk = []
        for start, stop, step in ranges:
            remaining = (limit + 1) // len(ranges) - 1
            rows = []
            for i in range(start, stop, step)[:96 // len(ranges)]:
                text = units[i]
                piece = text[-remaining:] if step < 0 else text[:remaining]
                rows.append(piece)
                remaining -= len(piece) + 1
                if remaining <= 0:
                    break
            chunk.extend(reversed(rows) if step < 0 else rows)
        parts.append("\n".join(chunk))
    return parts


def sample(units: list[str]) -> str:
    return "\n".join(_windows(units))


@lru_cache(maxsize=4)
def _detector(script):
    from lingua import Language, LanguageDetectorBuilder
    choices = [lang for lang in Language.all()
               if lang.iso_code_639_1.name.lower() in SHARED[script].split()]
    return LanguageDetectorBuilder.from_languages(*choices).with_low_accuracy_mode().build()


def _classify(text: str):
    text = text[:7500]
    letters = "".join(c for c in text if c.isalpha())
    if len(letters) < 5:
        raise ValueError(UNCERTAIN)
    counts = Counter({key: len(pattern.findall(letters)) for key, pattern in PATTERNS.items()})
    if counts["ja"] >= 2:
        counts["ja"] += counts.pop("zh-CN")
    script, count = counts.most_common(1)[0]
    if count < len(letters) * .72:
        raise ValueError(UNCERTAIN)
    if script == "zh-CN":
        code, confidence = _chinese_variant(letters)
        return code, confidence * count / len(letters)
    if script not in SHARED:
        return script, count / len(letters)
    if count < 18:
        raise ValueError(UNCERTAIN)
    scores = _detector(script).compute_language_confidence_values(text)
    if not scores or scores[0].value < .65 or scores[0].value - scores[1].value < .25:
        raise ValueError(UNCERTAIN)
    code = scores[0].language.iso_code_639_1.name.lower()
    if code not in LANGUAGES:
        raise ValueError(UNCERTAIN)
    return code, scores[0].value * count / len(letters)


def detect(text: str) -> str:
    return _classify(text)[0]


_NOISE = re.compile(r"(?i)\[[^\]\n]*\]|<[^>\n]*>|(?:https?://|www\.)\S+|"
                    r"\S+@\S+|\b[\w.-]+\.[a-z]{2,}\b\S*|"
                    r"^(?:downloaded from|official .* site:|subtitles? by\b.*)$", re.M)


def vote(units, debug=lambda _: None):
    windows = _windows(units)
    debug(f"Detection sample: {sum(map(len, windows))} characters.")
    cleaned = []
    for text in windows:
        prose = _NOISE.sub(" ", text)
        letters = sum(c.isalpha() for c in prose)
        cleaned.append(prose if letters >= .35 * len(text) else "")
    # Combine small fragments of a single sentence, not independent paragraphs.
    if sum(map(len, windows)) <= 450 and sum(
            sum(c.isalpha() for c in text) >= 45 for text in cleaned) < 2:
        return detect("\n".join(cleaned))
    scores, counts = Counter(), Counter()
    votes = []
    for text in cleaned:
        try:
            code, confidence = _classify(text)
        except ValueError:
            votes.append(None)
            continue
        votes.append(code)
        scores[code] += confidence * min(1, sum(c.isalpha() for c in text) / 250)
        counts[code] += 1
    debug("Independent language samples: " + ", ".join(v or "?" for v in votes))
    if not scores:
        raise ValueError(UNCERTAIN)
    winner, score = scores.most_common(1)[0]
    if counts[winner] < 2 or score < .60 * scores.total():
        raise ValueError(UNCERTAIN)
    # A language switch at the midpoint can give a misleading 2:1 majority.
    if len(votes) == 3 and all(votes) and votes[0] != votes[2]:
        text = cleaned[1]
        mid = len(text) // 2
        try:
            halves = [detect(text[:mid]), detect(text[mid:])]
        except ValueError:
            halves = []
        if halves == [votes[0], votes[2]]:
            raise ValueError(UNCERTAIN)
    return winner


def target_script(code):
    if code == "zh-TW":
        return PATTERNS["zh-CN"]
    return PATTERNS[next((k for k, v in SHARED.items() if code in v.split()), code)]
