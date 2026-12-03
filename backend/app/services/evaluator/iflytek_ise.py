from __future__ import annotations

import asyncio
import base64
import email.utils
import hashlib
import hmac
import json
import urllib.parse
import xml.etree.ElementTree as ET

import websockets

from ...config import settings
from .base import EvalRequest, EvalResult, OverallEval
from .normalizer import map_engine_words_to_display, status_from_score


def _build_ise_wss_url() -> str:
    host = "ise-api.xfyun.cn"
    path = "/v2/open-ise"
    date = email.utils.formatdate(usegmt=True)
    signature_origin = f"host: {host}\ndate: {date}\nGET {path} HTTP/1.1"
    sig_sha = hmac.new(
        settings.iflytek_api_secret.encode("utf-8"),
        signature_origin.encode("utf-8"),
        hashlib.sha256,
    ).digest()
    signature = base64.b64encode(sig_sha).decode("utf-8")
    auth_origin = (
        f'api_key="{settings.iflytek_api_key}", '
        f'algorithm="hmac-sha256", headers="host date request-line", signature="{signature}"'
    )
    authorization = base64.b64encode(auth_origin.encode("utf-8")).decode("utf-8")
    qs = urllib.parse.urlencode({"authorization": authorization, "date": date, "host": host})
    return f"wss://{host}{path}?{qs}"


class IFlytekISEProvider:
    """iFlytek ISE streaming English evaluator (backup engine; no group=pupil for English)."""

    async def evaluate(self, req: EvalRequest) -> EvalResult:
        if not (settings.iflytek_app_id and settings.iflytek_api_key and settings.iflytek_api_secret):
            raise RuntimeError("未配置科大讯飞 ISE 密钥 (IFLYTEK_APP_ID / API_KEY / API_SECRET)")

        url = _build_ise_wss_url()
        category = "read_word" if req.mode == "word" else "read_sentence"
        # Strip Tencent {::pron{...}} markers if any when sending to iFlytek
        clean_text = req.engine_text.replace("{::pron{", "").replace("}}", "")

        xml_b64 = ""
        async with websockets.connect(url, open_timeout=10, close_timeout=5) as ws:
            # 1. ssb frame
            ssb = {
                "common": {"app_id": settings.iflytek_app_id},
                "business": {
                    "sub": "ise",
                    "ent": "en_vip",
                    "category": category,
                    "cmd": "ssb",
                    "auf": "audio/L16;rate=16000",
                    "aue": "raw",
                    "tte": "utf-8",
                    "rstcd": "utf8",
                    "text": "\uFEFF" + clean_text,
                },
                "data": {"status": 0, "encoding": "raw", "data_type": 1, "data": ""},
            }
            await ws.send(json.dumps(ssb))

            # 2. Stream audio in 1280-byte frames every 40ms
            frame_size = 1280
            pcm = req.pcm16k
            total = len(pcm)
            offset = 0
            first_audio = True
            while offset < total:
                chunk = pcm[offset : offset + frame_size]
                offset += frame_size
                is_last = offset >= total
                status = 1 if first_audio else (4 if is_last else 2)
                first_audio = False
                frame = {
                    "business": {"cmd": "auw", "aus": 1 if status == 1 else (4 if status == 4 else 2)},
                    "data": {
                        "status": status,
                        "encoding": "raw",
                        "data_type": 1,
                        "data": base64.b64encode(chunk).decode("ascii"),
                    },
                }
                await ws.send(json.dumps(frame))
                if not is_last:
                    await asyncio.sleep(0.04)

            if total == 0:
                await ws.send(json.dumps({"business": {"cmd": "auw", "aus": 4}, "data": {"status": 4, "data": ""}}))

            async for msg in ws:
                data = json.loads(msg)
                if data.get("code", 0) != 0:
                    raise RuntimeError(f"讯飞 ISE 评测出错 (code={data.get('code')}): {data.get('message', '')}")
                d = data.get("data") or {}
                if d.get("status") == 2 and d.get("data"):
                    xml_b64 = d["data"]
                    break

        xml_str = base64.b64decode(xml_b64).decode("utf-8", errors="ignore") if xml_b64 else ""
        return self._parse_ise_xml(req, xml_str)

    def _parse_ise_xml(self, req: EvalRequest, xml_str: str) -> EvalResult:
        if not xml_str:
            raise RuntimeError("讯飞 ISE 未返回有效评测结果")
        root = ET.fromstring(xml_str)
        rec = root.find(".//read_sentence") or root.find(".//read_word") or root
        total_score = float(rec.attrib.get("total_score", 0.0)) * 20.0  # iFlytek uses 0~5 scale
        acc_score = float(rec.attrib.get("accuracy_score", total_score / 20.0)) * 20.0
        flu_score = float(rec.attrib.get("fluency_score", total_score / 20.0)) * 20.0
        int_score = float(rec.attrib.get("integrity_score", 5.0)) * 20.0

        parsed_words: list[dict] = []
        eng_cursor = 0
        for word_el in root.findall(".//word"):
            content = (word_el.attrib.get("content") or "").strip()
            if not content or content in {"sil", "fil"}:
                continue
            dp_msg = word_el.attrib.get("dp_message", "0")
            w_score = float(word_el.attrib.get("total_score", 0.0)) * 20.0
            phones = [
                {
                    "phone": ph.attrib.get("content", ""),
                    "score": round(max(0.0, min(100.0, float(ph.attrib.get("total_score", 0.0)) * 20.0)), 1),
                }
                for ph in word_el.findall(".//phone")
            ]
            # dp_message: 0=ok, 16=missing, 32=inserted
            if dp_msg == "32":
                parsed_words.append({"engine_index": -1, "word": content, "status": "inserted", "score": 0.0, "phones": []})
                continue
            elif dp_msg == "16":
                parsed_words.append({"engine_index": eng_cursor, "word": content, "status": "missing", "score": 0.0, "phones": []})
            else:
                parsed_words.append(
                    {
                        "engine_index": eng_cursor,
                        "word": content,
                        "status": status_from_score(w_score, req.age_group),
                        "score": round(max(0.0, min(100.0, w_score)), 1),
                        "phones": phones,
                    }
                )
            eng_cursor += 1

        mapped = map_engine_words_to_display(req, parsed_words)
        return EvalResult(
            provider="iflytek-ise",
            overall=OverallEval(
                score=round(max(0.0, min(100.0, total_score)), 1),
                accuracy=round(max(0.0, min(100.0, acc_score)), 1),
                fluency=None if req.mode == "word" else round(max(0.0, min(100.0, flu_score)), 1),
                integrity=round(max(0.0, min(100.0, int_score)), 1),
            ),
            words=mapped,
            raw={"xml": xml_str},
        )
