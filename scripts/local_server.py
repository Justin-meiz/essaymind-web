#!/usr/bin/env python3
"""
Optional local preview & free-tier LLM proxy server for EssayMind.
Reads secrets strictly from local .env.local or environment variables; never stores keys in repo.
"""
import json
import os
import re
import time
import urllib.error
import urllib.request
import uuid
from email.parser import BytesParser
from email.policy import default as email_default
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VAULT_PATH = os.environ.get("ESSAYMIND_SECRETS_FILE") or os.path.join(
    os.path.expanduser("~"), ".config", "essaymind", "secrets.env"
)
PROMPTS_PATH = os.environ.get("ESSAYMIND_PROMPTS_FILE") or os.path.join(
    os.path.expanduser("~"), ".config", "essaymind", "prompts.json"
)
ENV_PATH = os.path.join(BASE_DIR, ".env.local")


def _read_env_file(path, cfg):
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                cfg[k.strip()] = v.strip().strip('"').strip("'")


def load_env(path):
    cfg = {
        "LLM_BASE_URL": "https://open.bigmodel.cn/api/paas/v4",
        "LLM_API_KEY": "",
        "LLM_MODELS": "glm-4.7-flash,glm-4.5-flash,glm-4-flash",
        "ASR_BASE_URL": "https://open.bigmodel.cn/api/paas/v4",
        "ASR_API_KEY": "",
    }
    vault_path = os.environ.get("ESSAYMIND_SECRETS_FILE") or VAULT_PATH
    _read_env_file(vault_path, cfg)
    _read_env_file(path, cfg)
    for k in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODELS", "ASR_BASE_URL", "ASR_API_KEY"):
        env_val = os.environ.get(k, "").strip()
        if env_val:
            cfg[k] = env_val
    return cfg


CFG = load_env(ENV_PATH)
MODELS = [m.strip() for m in CFG.get("LLM_MODELS", "").split(",") if m.strip()]

FALLBACK_GEN_PROMPT = (
    "你是高中思辨议论文逻辑助手。请只输出纯 JSON，不要 markdown 代码块，"
    '包含字段：thesis, premise, bridge, consequence, exampleBad, exampleGood, slipperyBad, slipperyWhy, languageUpgrades([{"plain":"","sharp":""}]), paragraph。'
)

FALLBACK_DIAG_PROMPT = (
    "你是高中思辨议论文逻辑诊断助手。请只输出纯 JSON，不要 markdown 代码块，"
    '包含字段：verdict, missingGear, premiseFix, languageUpgrades([{"plain":"","sharp":""}]), revisedParagraph, tip, memoryCallout, proposedHabit({"title":"","pillarId":"p4","evidence":"","isImprovement":false}|null)。'
)


def load_prompts():
    prompts = {
        "generate": os.environ.get("PROMPT_GENERATE", "").strip() or FALLBACK_GEN_PROMPT,
        "diagnose": os.environ.get("PROMPT_DIAGNOSE", "").strip() or FALLBACK_DIAG_PROMPT,
    }
    pfile = os.environ.get("ESSAYMIND_PROMPTS_FILE") or PROMPTS_PATH
    if pfile and os.path.exists(pfile):
        try:
            with open(pfile, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                if str(data.get("generate", "")).strip():
                    prompts["generate"] = str(data["generate"]).strip()
                if str(data.get("diagnose", "")).strip():
                    prompts["diagnose"] = str(data["diagnose"]).strip()
        except Exception:
            pass
    return prompts


PROMPTS = load_prompts()

PREFIX_RE = re.compile(
    r"^(?:[①②③④⑤]|[1-5][\.\、\)）])?\s*"
    r"(?:分论点|现实前提|中间齿轮|具体后果|后果推演|反面例子|边界内(?:的)?精准剪裁(?:例子)?|精准剪裁|滑坡反例|滑坡排错|诊断结论|缺了哪步中间齿轮|补齐后的现实前提|改紧半步(?:示范段)?|合成示范段)[:：\s]*"
)


def clean_field(val):
    s = str(val or "").strip()
    for _ in range(2):
        ns = PREFIX_RE.sub("", s).strip()
        if ns == s:
            break
        s = ns
    return s


def extract_json(raw_text):
    txt = (raw_text or "").strip()
    txt = re.sub(r"^```(?:json)?\s*", "", txt)
    txt = re.sub(r"\s*```$", "", txt)
    start = txt.find("{")
    end = txt.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("No JSON object found in model response")
    return json.loads(txt[start : end + 1])


VALID_PILLARS = {"p1", "p2", "p3", "p4", "p5", "p6"}


def call_llm_with_fallback(mode, topic, draft, only47=False, memory_context=""):
    api_key = CFG.get("LLM_API_KEY", "")
    base_url = CFG.get("LLM_BASE_URL", "").rstrip("/")
    if not api_key or not base_url:
        raise RuntimeError("本地 .env.local 或环境变量缺少 LLM_API_KEY")

    if mode == "generate":
        sys_prompt = PROMPTS["generate"]
        user_msg = f"请严格按规范与标杆范文质感，围绕这个高中议论文话题生成论证示范：\n{topic}"
        req_keys = ("thesis", "premise", "bridge", "consequence", "exampleBad", "exampleGood", "slipperyBad", "slipperyWhy", "paragraph")
    else:
        sys_prompt = PROMPTS["diagnose"]
        user_msg = (f"作文话题：{topic}\n\n" if topic else "") + f"学生草稿：\n{draft}"
        req_keys = ("verdict", "missingGear", "premiseFix", "revisedParagraph", "tip")
    if memory_context:
        user_msg += f"\n\n[学生个人档案与记忆 · 请像带过他的专属语文老师一样自然照应]\n{memory_context}"

    if only47:
        schedule = [(MODELS[0] if MODELS else "glm-4.7-flash", 4, [2.0, 3.5, 5.0])]
    elif MODELS:
        schedule = [
            (m, 2 if idx == 0 else 1, [1.5] if idx == 0 else [])
            for idx, m in enumerate(MODELS)
        ]
    else:
        schedule = [
            ("glm-4.7-flash", 3, [1.8, 3.5]),
            ("glm-4.5-flash", 2, [2.0]),
            ("glm-4-flash", 1, []),
        ]

    url = f"{base_url}/chat/completions"
    fallback_log = []
    is_ms = "modelscope.cn" in base_url.lower()

    for model, max_attempts, waits in schedule:
        for attempt in range(max_attempts):
            body_obj = {
                "model": model,
                "messages": [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": user_msg},
                ],
                "max_tokens": 1500,
                "temperature": 0.4,
            }
            if is_ms:
                body_obj["enable_thinking"] = False
            elif "4.7" in model or "4.5" in model:
                body_obj["thinking"] = {"type": "disabled"}

            req = urllib.request.Request(
                url,
                data=json.dumps(body_obj, ensure_ascii=False).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {api_key}",
                    "User-Agent": "EssayMind-LocalServer/1.0",
                },
            )
            try:
                with urllib.request.urlopen(req, timeout=35) as resp:
                    resp_data = json.loads(resp.read().decode("utf-8", errors="replace"))
                content = resp_data.get("choices", [{}])[0].get("message", {}).get("content", "")
                parsed = extract_json(content)
                for rk in req_keys:
                    cleaned = clean_field(parsed.get(rk, ""))
                    if not cleaned:
                        raise ValueError(f"Missing field: {rk}")
                    parsed[rk] = cleaned
                raw_ups = parsed.get("languageUpgrades", [])
                clean_ups = []
                if isinstance(raw_ups, list):
                    for item in raw_ups:
                        if isinstance(item, dict):
                            pl = clean_field(item.get("plain", ""))
                            sh = clean_field(item.get("sharp", ""))
                            if pl and sh:
                                clean_ups.append({"plain": pl, "sharp": sh})
                parsed["languageUpgrades"] = clean_ups
                if mode == "diagnose":
                    parsed["memoryCallout"] = clean_field(parsed.get("memoryCallout", ""))
                    ph = parsed.get("proposedHabit")
                    if isinstance(ph, dict) and str(ph.get("title", "")).strip():
                        pid = str(ph.get("pillarId", "p4")).strip()
                        parsed["proposedHabit"] = {
                            "title": clean_field(ph.get("title", "")),
                            "pillarId": pid if pid in VALID_PILLARS else "p4",
                            "evidence": clean_field(ph.get("evidence", "")),
                            "isImprovement": bool(ph.get("isImprovement", False)),
                        }
                    else:
                        parsed["proposedHabit"] = None
                return model, fallback_log, parsed
            except urllib.error.HTTPError as e:
                err_txt = e.read().decode("utf-8", errors="replace")[:160]
                fallback_log.append(f"{model}#{attempt+1}: HTTP {e.code} ({err_txt})")
                if attempt < max_attempts - 1 and attempt < len(waits):
                    time.sleep(waits[attempt])
            except Exception as e:
                fallback_log.append(f"{model}#{attempt+1}: {type(e).__name__} ({str(e)[:120]})")
                if attempt < max_attempts - 1 and attempt < len(waits):
                    time.sleep(waits[attempt])

    raise RuntimeError("模型重试与降级均未成功：" + " | ".join(fallback_log))


def parse_multipart_file(content_type, body):
    raw = b"Content-Type: " + content_type.encode("latin-1", errors="ignore") + b"\r\n\r\n" + body
    msg = BytesParser(policy=email_default).parsebytes(raw)
    if not msg.is_multipart():
        return None, None, None
    for part in msg.iter_parts():
        if part.get_content_disposition() == "form-data":
            name = part.get_param("name", header="content-disposition")
            if name == "file":
                fname = part.get_filename() or "audio.wav"
                ctype = part.get_content_type() or "audio/wav"
                data = part.get_payload(decode=True) or b""
                return fname, ctype, data
    return None, None, None


def call_asr_transcription(filename, content_type, audio_bytes):
    api_key = CFG.get("ASR_API_KEY", "").strip() or CFG.get("LLM_API_KEY", "").strip()
    base_url = CFG.get("ASR_BASE_URL", "https://open.bigmodel.cn/api/paas/v4").strip().rstrip("/")
    if not api_key or not base_url:
        raise RuntimeError("本地 .env.local 或环境变量缺少 ASR_API_KEY / LLM_API_KEY")

    boundary = "----EssayMindAsr" + uuid.uuid4().hex
    safe_name = re.sub(r'["\r\n\\]', "_", os.path.basename(filename or "audio.wav"))
    safe_ctype = re.sub(r'[\r\n]', "", content_type or "audio/wav")

    parts = [
        f"--{boundary}\r\n".encode("utf-8"),
        b'Content-Disposition: form-data; name="model"\r\n\r\nglm-asr-2512\r\n',
        f"--{boundary}\r\n".encode("utf-8"),
        f'Content-Disposition: form-data; name="file"; filename="{safe_name}"\r\n'.encode("utf-8"),
        f"Content-Type: {safe_ctype}\r\n\r\n".encode("utf-8"),
        audio_bytes,
        f"\r\n--{boundary}--\r\n".encode("utf-8"),
    ]
    payload = b"".join(parts)
    url = f"{base_url}/audio/transcriptions"
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Content-Length": str(len(payload)),
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "EssayMind-LocalServer/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            resp_data = json.loads(resp.read().decode("utf-8", errors="replace"))
        return str(resp_data.get("text", "") or "").strip()
    except urllib.error.HTTPError as e:
        err_txt = e.read().decode("utf-8", errors="replace")[:160]
        raise RuntimeError(f"语音识别请求失败 (HTTP {e.code}): {err_txt}")
    except Exception as e:
        raise RuntimeError(f"语音识别异常 ({type(e).__name__}): {str(e)[:120]}")


class PreviewHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=BASE_DIR, **kwargs)

    def send_json(self, status, obj):
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        clean_path = self.path.split("?", 1)[0]
        if clean_path == "/api/health":
            self.send_json(200, {
                "ok": True,
                "hasKey": bool(CFG.get("LLM_API_KEY")),
                "models": MODELS,
                "retryPolicy": "4.7x3 -> 4.5x2 -> 4-flash",
            })
            return
        if ".env" in clean_path or clean_path.endswith(".py") or "prompts.json" in clean_path:
            self.send_error(403, "Forbidden")
            return
        super().do_GET()

    def do_POST(self):
        clean_path = self.path.split("?", 1)[0]
        if clean_path == "/api/asr":
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > 25 * 1024 * 1024:
                    self.send_json(400, {"ok": False, "error": "音频文件大小不合规"})
                    return
                ctype = self.headers.get("Content-Type", "")
                if "multipart/form-data" not in ctype.lower():
                    self.send_json(400, {"ok": False, "error": "需要 multipart/form-data 上传音频"})
                    return
                body = self.rfile.read(length)
                fname, ftype, fbytes = parse_multipart_file(ctype, body)
                if not fbytes:
                    self.send_json(400, {"ok": False, "error": "未收到有效音频文件字段 file"})
                    return
                text = call_asr_transcription(fname, ftype, fbytes)
                self.send_json(200, {"ok": True, "text": text})
            except Exception as e:
                self.send_json(502, {"ok": False, "error": str(e)})
            return
        if clean_path != "/api/generate-arg":
            self.send_error(404, "Not Found")
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 20000:
                self.send_json(400, {"ok": False, "error": "请求内容长度不合规"})
                return
            req_json = json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:
            self.send_json(400, {"ok": False, "error": "请求格式错误，需要 JSON"})
            return

        mode = req_json.get("mode", "")
        topic = str(req_json.get("topic", "")).strip()
        draft = str(req_json.get("draft", "")).strip()
        only47 = bool(req_json.get("only47", False))
        memory_context = str(req_json.get("memoryContext", "")).strip()[:2000]
        if mode not in ("generate", "diagnose"):
            self.send_json(400, {"ok": False, "error": "无效的模式"})
            return
        if mode == "generate" and (not topic or len(topic) > 500):
            self.send_json(400, {"ok": False, "error": "请输入 1–500 字的作文话题"})
            return
        if mode == "diagnose" and (not draft or len(draft) > 1000):
            self.send_json(400, {"ok": False, "error": "请先粘贴 1–1000 字的草稿"})
            return

        try:
            model_used, fb_log, result = call_llm_with_fallback(
                mode, topic, draft, only47=only47, memory_context=memory_context
            )
            self.send_json(200, {
                "ok": True,
                "modelUsed": model_used,
                "fallbackLog": fb_log,
                "result": result,
            })
        except Exception as e:
            self.send_json(502, {"ok": False, "error": str(e)})

    def log_message(self, format, *args):
        pass


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8765"))
    httpd = ThreadingHTTPServer(("127.0.0.1", port), PreviewHandler)
    print(f"EssayMind local server + LLM proxy listening on http://127.0.0.1:{port}")
    httpd.serve_forever()
