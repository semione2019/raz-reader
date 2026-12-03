from __future__ import annotations

import asyncio
import json
import logging
from typing import Any

from ..config import AGE_THRESHOLDS, settings
from ..middleware.quota import record_usage

_openai_client = None


def _get_openai_client():
    global _openai_client
    if _openai_client is None:
        from openai import OpenAI
        _openai_client = OpenAI(
            api_key=settings.bailian_api_key,
            base_url=settings.bailian_base_url,
            timeout=12.0,
        )
    return _openai_client


def fallback_template_tip(words: list[dict[str, Any]], overall_score: float, age_group: str) -> str:
    cfg = AGE_THRESHOLDS.get(age_group, AGE_THRESHOLDS["6-8"])
    missing = [w["word"] for w in words if w["status"] == "missing"]
    inserted = [w["word"] for w in words if w["status"] == "inserted"]
    red_words = [w["word"] for w in words if w["status"] == "mispronounced" and w["score"] < cfg["orange"]]
    orange_words = [w["word"] for w in words if w["status"] == "mispronounced" and w["score"] >= cfg["orange"]]

    tips: list[str] = []
    if not missing and not inserted and not red_words and not orange_words:
        return "发音准确，未发现明显问题。"

    if missing:
        sample = "、".join(missing[:2])
        tips.append(f"问题：漏读了 {sample}（共 {len(missing)} 词）。指导：按原文顺序逐词指读，不要跳过短词或连读词。")
    if inserted:
        sample = "、".join(inserted[:2])
        tips.append(f"问题：多读了 {sample}。指导：严格按句子文本跟读，不要自行添词。")
    if red_words:
        sample = "、".join(red_words[:2])
        tips.append(f"问题：{sample} 发音不准。指导：先听原音分辨重音与元辅音，再放慢语速把口型和舌位发到位。")
    elif orange_words and not missing:
        sample = "、".join(orange_words[:2])
        tips.append(f"问题：{sample} 发音不够清晰。指导：放慢语速，把元音拉足并将词尾辅音发清楚。")

    return " ".join(tips[:2]) or "请先对照原音逐词跟读，注意元音口型与词尾辅音清晰度。"


async def generate_llm_tip(
    sentence_text: str,
    words: list[dict[str, Any]],
    overall_score: float,
    age_group: str,
) -> str:
    """Strictly base tips ONLY on words flagged by the evaluation engine, with timeout + deterministic template fallback."""
    if not settings.bailian_api_key:
        return fallback_template_tip(words, overall_score, age_group)

    cfg = AGE_THRESHOLDS.get(age_group, AGE_THRESHOLDS["6-8"])
    flagged = []
    for w in words:
        weak_phones = [p["phone"] for p in w.get("phones", []) if p.get("score", 100) < cfg["green"]]
        if w["status"] in ("mispronounced", "missing", "inserted") or (w["status"] == "ok" and weak_phones):
            flagged.append(
                {
                    "word": w["word"],
                    "status": w["status"],
                    "score": w["score"],
                    "weak_phones": weak_phones,
                }
            )
    if not flagged:
        return fallback_template_tip(words, overall_score, age_group)

    prompt = (
        f"你是一位客观直接的英语正音教练，学生年龄段：{age_group} 岁。\n"
        f"原句：{sentence_text}\n"
        f"引擎综合得分：{overall_score}\n"
        f"引擎标记存在问题的词（JSON）：{json.dumps(flagged, ensure_ascii=False)}\n"
        "严格要求：\n"
        "1. 只能针对上面 JSON 中列出的单词与 weak_phones 指出问题并指导如何正确发音，严禁编造或猜测未在 JSON 中的错误。\n"
        "2. 不要任何带有感情色彩的描述、夸奖、鼓励、感叹或寒暄（严禁使用“很棒”“不错”“加油”“别灰心”“勇敢”等情绪词），直接说明问题和发音方法。\n"
        "3. 针对最多 2 个核心问题词，先说明问题（漏读、多读或具体哪个字母/音素读得不准），再给出可执行的口腔发音指导（口型大小、唇齿配合、舌尖位置、送气或长短音对比）。\n"
        "4. 输出简洁平实的中文纯文本，总字数不超过 90 字，不要使用 Markdown 格式或音标斜杠符号，方便语音直接朗读。"
    )

    def _call() -> str:
        client = _get_openai_client()
        kwargs: dict[str, Any] = {}
        if "aliyuncs.com" in settings.bailian_base_url:
            kwargs["extra_body"] = {"enable_thinking": False}
        resp = client.chat.completions.create(
            model=settings.bailian_llm_model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.2,
            max_tokens=220,
            **kwargs,
        )
        return (resp.choices[0].message.content or "").strip()

    try:
        tip = await asyncio.wait_for(asyncio.to_thread(_call), timeout=13.0)
        if tip:
            record_usage(llm_calls=1)
            return tip
    except Exception as exc:
        logging.warning("LLM coach fallback triggered: %s", exc)
    return fallback_template_tip(words, overall_score, age_group)


async def batch_generate_page_glosses(
    page_text: str,
    lemmas: list[str],
) -> dict[str, dict[str, str]]:
    """Batch-generate kid-friendly contextual Chinese glosses for all words on a page during import."""
    if not settings.bailian_api_key or not page_text.strip() or not lemmas:
        return {}

    unique_lemmas = sorted(set(lemmas))
    prompt = (
        f"绘本页面英文：{page_text}\n"
        f"请为以下单词列表结合本页语境给出适合中国儿童理解的简明词性和中文解释：{json.dumps(unique_lemmas)}\n"
        "仅返回合法 JSON 对象，键为小写单词，值为 {\"pos\": \"n./v./adj.等\", \"zh_context\": \"12字以内儿童易懂语境释义\"}。"
    )

    def _call() -> dict[str, dict[str, str]]:
        client = _get_openai_client()
        kwargs: dict[str, Any] = {}
        if "aliyuncs.com" in settings.bailian_base_url:
            kwargs["extra_body"] = {"enable_thinking": False}
        resp = client.chat.completions.create(
            model=settings.bailian_llm_model,
            messages=[{"role": "user", "content": prompt}],
            response_format={"type": "json_object"},
            temperature=0.1,
            **kwargs,
        )
        raw = (resp.choices[0].message.content or "{}").strip()
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}

    try:
        res = await asyncio.to_thread(_call)
        record_usage(llm_calls=1)
        return res
    except Exception:
        return {}
