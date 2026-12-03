from __future__ import annotations

import base64
import hashlib
import hmac
import json
import random
import time
import urllib.parse
import uuid

import websockets

from ...config import AGE_THRESHOLDS, settings
from .base import EvalRequest, EvalResult, OverallEval
from .normalizer import map_engine_words_to_display, status_from_score


def _build_soe_wss_url(req: EvalRequest) -> str:
    now = int(time.time())
    age_cfg = AGE_THRESHOLDS.get(req.age_group, AGE_THRESHOLDS["6-8"])
    appid = str(settings.tencent_app_id).strip()
    params = {
        "secretid": settings.tencent_secret_id.strip(),
        "timestamp": str(now),
        "expired": str(now + 600),
        "nonce": str(random.randint(100000, 99999999)),
        "voice_id": uuid.uuid4().hex,
        "server_engine_type": "16k_en",
        "eval_mode": "0" if req.mode == "word" else "1",
        "rec_mode": "1",  # One-shot full audio evaluation mode (no 40ms throttling needed)
        "voice_format": "0",  # 0 = PCM (16kHz 16bit mono)
        "score_coeff": str(age_cfg["score_coeff"]),
        "ref_text": req.engine_text,
        "keyword": "",
        "text_mode": "0",
        "sentence_info_enabled": "0",
    }
    host = "soe.cloud.tencent.com"
    path = f"/soe/api/{appid}"

    sorted_keys = sorted(params.keys())
    sign_query = "&".join(f"{k}={params[k]}" for k in sorted_keys)
    sign_source = f"{host}{path}?{sign_query}"
    digest = hmac.new(
        settings.tencent_secret_key.strip().encode("utf-8"),
        sign_source.encode("utf-8"),
        hashlib.sha1,
    ).digest()
    signature = urllib.parse.quote(base64.b64encode(digest).decode("utf-8"), safe="")

    url_query = "&".join(f"{k}={urllib.parse.quote(str(params[k]))}" for k in sorted_keys)
    return f"wss://{host}{path}?{url_query}&signature={signature}"


class TencentSOEProvider:
    """Tencent Cloud Smart Oral Evaluation (New Age / Product 1774) via async WebSocket."""

    async def evaluate(self, req: EvalRequest) -> EvalResult:
        if not (settings.tencent_app_id and settings.tencent_secret_id and settings.tencent_secret_key):
            raise RuntimeError("未配置腾讯云智聆密钥 (TENCENT_APP_ID / SECRET_ID / SECRET_KEY)")

        wss_url = _build_soe_wss_url(req)
        final_payload: dict = {}

        async with websockets.connect(wss_url, open_timeout=18, close_timeout=5, max_size=8 * 1024 * 1024) as ws:
            # Wait for handshake ack if sent, then transmit full PCM (rec_mode=1)
            await ws.send(req.pcm16k)
            await ws.send(json.dumps({"type": "end"}))

            async for msg in ws:
                if isinstance(msg, bytes):
                    msg = msg.decode("utf-8", errors="ignore")
                data = json.loads(msg)
                code = data.get("code", 0)
                if code != 0:
                    raise RuntimeError(f"腾讯云 SOE 评测出错 (code={code}): {data.get('message', '')}")
                final_payload = data
                if data.get("final") == 1 or "result" in data:
                    if data.get("final") == 1:
                        break

        res = final_payload.get("result") or final_payload
        raw_words_in = res.get("Words") or []
        parsed_words: list[dict] = []
        eng_cursor = 0

        for w in raw_words_in:
            match_tag = int(w.get("MatchTag", 0))
            word_txt = str(w.get("Word", ""))
            acc = float(w.get("PronAccuracy", 0.0))
            phones_in = w.get("PhoneInfos") or []
            phones = [
                {"phone": str(p.get("Phone", "")), "score": round(max(0.0, float(p.get("PronAccuracy", 0.0))), 1)}
                for p in phones_in
            ]
            # MatchTag: 0=match, 1=inserted, 2=missing, 3=repeat, 4=not in dict
            if match_tag == 1:
                parsed_words.append(
                    {"engine_index": -1, "word": word_txt, "status": "inserted", "score": 0.0, "phones": []}
                )
                continue
            elif match_tag == 2:
                parsed_words.append(
                    {"engine_index": eng_cursor, "word": word_txt, "status": "missing", "score": 0.0, "phones": []}
                )
            else:
                st = status_from_score(max(0.0, acc), req.age_group)
                parsed_words.append(
                    {
                        "engine_index": eng_cursor,
                        "word": word_txt,
                        "status": st,
                        "score": round(max(0.0, acc), 1),
                        "phones": phones,
                    }
                )
            eng_cursor += 1

        suggested = float(res.get("SuggestedScore", 0.0))
        pron_acc = float(res.get("PronAccuracy", suggested))
        pron_flu = res.get("PronFluency")
        pron_comp = float(res.get("PronCompletion", 1.0)) * 100.0
        flu_norm = round(max(0.0, float(pron_flu) * 100.0 if pron_flu is not None and float(pron_flu) <= 1.0 else float(pron_flu or 0.0)), 1)

        mapped = map_engine_words_to_display(req, parsed_words)
        return EvalResult(
            provider="tencent-soe",
            overall=OverallEval(
                score=round(max(0.0, min(100.0, suggested)), 1),
                accuracy=round(max(0.0, min(100.0, pron_acc)), 1),
                fluency=None if req.mode == "word" else flu_norm,
                integrity=round(max(0.0, min(100.0, pron_comp)), 1),
            ),
            words=mapped,
            raw=final_payload,
        )
