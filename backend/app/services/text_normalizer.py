from __future__ import annotations

import hashlib
import re
from typing import Any

from ..db import get_conn

POLYPHONES: dict[str, list[dict[str, str]]] = {
    "read": [
        {"key": "read_present", "label": "现在时 /riːd/ (读)", "hint": "一般现在时或不定式 (to read / can read)"},
        {"key": "read_past", "label": "过去式 /red/ (读过)", "hint": "过去时或被动语态 (I read it yesterday)"},
    ],
    "wind": [
        {"key": "wind_noun", "label": "名词 /wɪnd/ (风)", "hint": "自然界中的风"},
        {"key": "wind_verb", "label": "动词 /waɪnd/ (缠绕/上发条)", "hint": "盘绕、拧紧发条"},
    ],
    "live": [
        {"key": "live_verb", "label": "动词 /lɪv/ (居住/生活)", "hint": "表示居住、活着"},
        {"key": "live_adj", "label": "形容词 /laɪv/ (活的/现场的)", "hint": "表示活生生的、现场直播"},
    ],
    "bow": [
        {"key": "bow_arch", "label": "名词 /bəʊ/ (弓/蝴蝶结)", "hint": "弓箭、蝴蝶结、彩虹相关"},
        {"key": "bow_bend", "label": "动词 /baʊ/ (鞠躬)", "hint": "弯腰行礼"},
    ],
    "tear": [
        {"key": "tear_drop", "label": "名词 /tɪər/ (眼泪)", "hint": "流眼泪"},
        {"key": "tear_rip", "label": "动词 /teər/ (撕裂)", "hint": "撕开、扯破"},
    ],
    "close": [
        {"key": "close_verb", "label": "动词 /kləʊz/ (关闭)", "hint": "关门、合上"},
        {"key": "close_adj", "label": "形容词 /kləʊs/ (近的/亲密的)", "hint": "距离近、亲近"},
    ],
    "present": [
        {"key": "present_noun", "label": "名词/形容词 /ˈpreznt/ (礼物/现在)", "hint": "礼物、出席的"},
        {"key": "present_verb", "label": "动词 /prɪˈzent/ (赠送/展示)", "hint": "颁发、呈现"},
    ],
    "record": [
        {"key": "record_noun", "label": "名词 /ˈrekɔːd/ (记录/唱片)", "hint": "纪录、档案"},
        {"key": "record_verb", "label": "动词 /rɪˈkɔːd/ (录制/记录)", "hint": "录音、记下"},
    ],
    "lead": [
        {"key": "lead_verb", "label": "动词 /liːd/ (带领)", "hint": "引导、领先"},
        {"key": "lead_metal", "label": "名词 /led/ (铅)", "hint": "金属铅"},
    ],
    "use": [
        {"key": "use_verb", "label": "动词 /juːz/ (使用)", "hint": "使用某物"},
        {"key": "use_noun", "label": "名词 /juːs/ (用途)", "hint": "用法、用途"},
    ],
}

ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
        "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
        "seventeen", "eighteen", "nineteen"]
TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
ORDINALS = {
    1: "first", 2: "second", 3: "third", 4: "fourth", 5: "fifth",
    6: "sixth", 7: "seventh", 8: "eighth", 9: "ninth", 10: "tenth",
    11: "eleventh", 12: "twelfth", 13: "thirteenth", 14: "fourteenth", 15: "fifteenth",
    16: "sixteenth", 17: "seventeenth", 18: "eighteenth", 19: "nineteenth",
    20: "twentieth", 30: "thirtieth", 40: "fortieth", 50: "fiftieth",
    60: "sixtieth", 70: "seventieth", 80: "eightieth", 90: "ninetieth",
}


def int_to_words(n: int) -> list[str]:
    if n < 0:
        return ["minus"] + int_to_words(-n)
    if n < 20:
        return [ONES[n]]
    if n < 100:
        ten, rem = divmod(n, 10)
        return [TENS[ten]] + ([ONES[rem]] if rem else [])
    if n < 1000:
        hund, rem = divmod(n, 100)
        res = [ONES[hund], "hundred"]
        if rem:
            res.extend(int_to_words(rem))
        return res
    if n < 1_000_000:
        thou, rem = divmod(n, 1000)
        res = int_to_words(thou) + ["thousand"]
        if rem:
            res.extend(int_to_words(rem))
        return res
    return [ONES[int(d)] for d in str(n)]


def expand_number_token(token: str) -> list[str] | None:
    # Ordinal 1st..99th
    m = re.fullmatch(r"(\d{1,2})(st|nd|rd|th)", token, re.IGNORECASE)
    if m:
        num = int(m.group(1))
        if num in ORDINALS:
            return [ORDINALS[num]]
        if 20 < num < 100:
            ten, rem = divmod(num, 10)
            return [TENS[ten], ORDINALS.get(rem, ONES[rem])]

    # Time HH:MM
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", token)
    if m:
        hh, mm = int(m.group(1)), int(m.group(2))
        if 0 <= hh <= 23 and 0 <= mm <= 59:
            res = int_to_words(hh)
            if mm == 0:
                res.append("o'clock")
            elif mm < 10:
                res.extend(["o", ONES[mm]])
            else:
                res.extend(int_to_words(mm))
            return res

    # Decimal
    m = re.fullmatch(r"(\d+)\.(\d+)", token)
    if m:
        return int_to_words(int(m.group(1))) + ["point"] + [ONES[int(d)] for d in m.group(2)]

    # Plain integer
    if re.fullmatch(r"\d+", token):
        return int_to_words(int(token))

    # Hyphenated digits e.g. 86-130
    if re.fullmatch(r"\d+(?:-\d+)+", token):
        out: list[str] = []
        for ch in token:
            if ch.isdigit():
                out.append(ONES[int(ch)])
        return out

    return None


def split_sentences(text: str) -> list[str]:
    cleaned = re.sub(r"\s+", " ", text.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')).strip()
    if not cleaned:
        return []
    parts = re.split(r'(?<=[.!?])\s+(?=[A-Z0-9"\'])', cleaned)
    return [p.strip() for p in parts if p.strip()]


def tokenize_sentence(sentence: str) -> list[dict[str, Any]]:
    raw_parts = sentence.strip().split()
    tokens: list[dict[str, Any]] = []
    for raw in raw_parts:
        m = re.match(r'^([^A-Za-z0-9]*)(.*?)([^A-Za-z0-9]*)$', raw)
        if not m:
            continue
        lead_punc, core, trail_punc = m.groups()
        if not core:
            continue
        expanded = expand_number_token(core)
        engine_words = expanded if expanded is not None else [core]
        lemma = core.lower()
        tokens.append(
            {
                "word": core,
                "lemma": lemma,
                "leadPunctuation": lead_punc,
                "punctuation": trail_punc,
                "engineWords": engine_words,
                "scored": True,
                "pron": "",
                "bbox": None,
            }
        )
    return tokens


def build_engine_text_and_map(tokens: list[dict[str, Any]]) -> tuple[str, list[list[int]]]:
    engine_pieces: list[str] = []
    token_map: list[list[int]] = []
    eng_idx = 0

    for tok in tokens:
        if not tok.get("scored", True):
            token_map.append([])
            continue
        ewords = tok.get("engineWords") or [tok["word"]]
        pron = (tok.get("pron") or "").strip()
        idxs: list[int] = []
        if pron and len(ewords) == 1:
            engine_pieces.append(f"{{::pron{{{pron}}}}}")
            idxs.append(eng_idx)
            eng_idx += 1
        else:
            for ew in ewords:
                engine_pieces.append(ew)
                idxs.append(eng_idx)
                eng_idx += 1
        token_map.append(idxs)

    return " ".join(engine_pieces), token_map


def lookup_known_words(words: set[str]) -> set[str]:
    if not words:
        return set()
    lowered = sorted({w.lower() for w in words})
    with get_conn() as conn:
        placeholders = ",".join("?" for _ in lowered)
        rows = conn.execute(
            f"SELECT word FROM ecdict WHERE word IN ({placeholders})",
            lowered,
        ).fetchall()
    return {r["word"] for r in rows}


def is_word_known(core: str, known_set: set[str]) -> bool:
    low = core.lower()
    if low in known_set:
        return True
    if expand_number_token(core) is not None:
        return True
    if "'" in low:
        base = low.split("'")[0]
        if base in known_set or base in {"can", "don", "doesn", "didn", "won", "isn", "aren", "wasn", "weren", "it", "i", "you", "he", "she", "we", "they", "that", "there", "here", "what", "who", "let", "one"}:
            return True
    # Simple plural/verb inflection fallback
    for suffix in ("s", "es", "ed", "ing"):
        if low.endswith(suffix) and len(low) > len(suffix) + 1:
            stem = low[: -len(suffix)]
            if stem in known_set:
                return True
    if low.endswith("ies") and len(low) > 4:
        if (low[:-3] + "y") in known_set:
            return True
    return False


def sentence_content_hash(text: str, tokens: list[dict[str, Any]]) -> str:
    payload = text.strip() + "|" + "|".join(
        f"{t['word']}:{','.join(t.get('engineWords', []))}:{t.get('scored', True)}:{t.get('pron', '')}"
        for t in tokens
    )
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def normalize_page_text(
    book_id: str,
    page_number: int,
    text: str,
    existing_overrides: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Split page text into normalized sentences, detect unknown words, polyphones, and >20-word warnings."""
    sents_raw = split_sentences(text)
    all_cores: set[str] = set()
    parsed_sents: list[tuple[str, list[dict[str, Any]]]] = []
    for s in sents_raw:
        toks = tokenize_sentence(s)
        if toks:
            parsed_sents.append((s, toks))
            for t in toks:
                all_cores.add(t["word"])

    known_set = lookup_known_words(all_cores)
    overrides = existing_overrides or {}

    sentences_out: list[dict[str, Any]] = []
    unknown_words: list[str] = []
    polyphones_found: list[dict[str, Any]] = []
    long_sentence_warnings: list[str] = []

    for idx, (s_text, toks) in enumerate(parsed_sents, start=1):
        sid = f"{book_id}/p{page_number}/s{idx}"
        scored_count = 0
        for t in toks:
            low = t["lemma"]
            if low in overrides:
                if "scored" in overrides[low]:
                    t["scored"] = bool(overrides[low]["scored"])
                if "pron" in overrides[low]:
                    t["pron"] = str(overrides[low]["pron"])
            if not is_word_known(t["word"], known_set) and t["word"] not in unknown_words:
                unknown_words.append(t["word"])
            if low in POLYPHONES and not any(p["word"] == low for p in polyphones_found):
                polyphones_found.append({"word": low, "sentence": s_text, "options": POLYPHONES[low]})
            if t.get("scored", True):
                scored_count += len(t.get("engineWords") or [t["word"]])

        eval_mode = "word" if scored_count == 1 else "sentence"
        engine_text, token_map = build_engine_text_and_map(toks)
        if scored_count > 20:
            long_sentence_warnings.append(f"第 {idx} 句含 {scored_count} 个计分词（超过 20 词将计 2 次评测额度），建议拆句")

        sentences_out.append(
            {
                "id": sid,
                "text": s_text,
                "evalMode": eval_mode,
                "engineText": engine_text,
                "tokenMap": token_map,
                "contentHash": sentence_content_hash(s_text, toks),
                "tokens": toks,
            }
        )

    return {
        "sentences": sentences_out,
        "unknownWords": unknown_words,
        "polyphones": polyphones_found,
        "longSentenceWarnings": long_sentence_warnings,
    }
