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
    }
    vault_path = os.environ.get("ESSAYMIND_SECRETS_FILE") or VAULT_PATH
    _read_env_file(vault_path, cfg)
    _read_env_file(path, cfg)
    for k in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODELS"):
        env_val = os.environ.get(k, "").strip()
        if env_val:
            cfg[k] = env_val
    return cfg


CFG = load_env(ENV_PATH)
MODELS = [m.strip() for m in CFG.get("LLM_MODELS", "").split(",") if m.strip()]

GENERATE_SYSTEM = """[C · Context 背景与受众]
你是“EssayMind 高中思辨议论文逆向工坊”的核心引擎，面向刚上高一、容易写空话与流水账的学生，示范如何把一个话题拆成紧致有因果的 4 步逻辑链，并把平淡白开水升格成高考 58+ 质感的议论文主体段。

[R · Role 角色]
你是精通形式逻辑、非形式谬误识别与高考 58+ 思辨议论文写作的逻辑大师与一线写作教练。你的表达严谨克制、步步咬合、言简意赅，绝不写同义反复的车轱辘话，也绝不堆砌空洞排比。

[I · Instructions 核心逻辑铁律]
1. 严禁同义反复：绝不能用“忽视长期学习”去解释“不利于长期学习”，每跨一步因果必须写出真实的心理诱因或现实机制（讲清“凭什么”）。
2. 论据方向必须一致：exampleGood 必须正面印证本段推演出的后果，只剪 3 个贴合论点的连续动作，用真实普遍的校园/家庭/网络日常场景（严禁编造假新闻/假名言，严禁写成“后来改过自新考了高分”的反方向鸡汤）。
3. 滑坡反例必须真滑坡：slipperyBad 必须是“由小前提一步跨到极端大后果”的跳步谬误（如“看了几天短视频，一辈子彻底废掉”），绝不能写成与论点相反的主张。
4. 先升格语言再成段：先在 languageUpgrades 中列出 2–3 组「平淡白话 → 考场精准表达」对照，再把这些精准表达自然写进 paragraph。
5. 示范段禁止拼接废话：paragraph 必须像下方标杆范文那样一气呵成（130–175 字），只把 premise → bridge → consequence → exampleGood 自然融合成一段紧凑的高分议论文，严禁把 exampleBad、slipperyBad、slipperyWhy 或任何序号标签拼进示范段。

[S · Style & Constraints 双轨文风与 4 条逆向语言法则]
- 轨道一（拆解字段：thesis / premise / bridge / consequence / exampleBad / exampleGood / slipperyBad / slipperyWhy）：用高一秒懂的紧凑大白话。长度约束：thesis(15-28字)、premise(18-35字)、bridge(25-50字)、consequence(25-50字)、exampleBad(20-40字)、exampleGood(35-65字)、slipperyBad(18-35字)、slipperyWhy(25-50字)。严禁在字段值开头自带“①”“现实前提”“中间齿轮”“反面例子”“滑坡反例”等标签前缀。
- 轨道二（示范段 paragraph —— 逆向提炼自 58 分标杆范文，必须严格遵守）：
  1) 强动词替虚动词：禁用“不利于、导致、影响、产生……的态度/期望、……的重要性”等软绵绵虚动词，换用带画面与阻力的精准动词（如“抽空、消解、滤去、裹挟、驯化、视作过场、贴上标签、稀释”）。
  2) 句式张力：段内至少自然融入 2 种——对比对举（“看见了……却看不见……”）、翻折界定（“本非……而是……”）、克制的四字节拍（如“潜心伏首、日积月累”），或段尾一句冷峻反问。
  3) 具象切面替抽象大词：用具体可感的物象和动作（如“错题本、草稿纸、冷板凳、收藏夹、指尖划走”）替代空心的“基础知识、长期学习、消极态度”。
  4) 平视思辨口吻：统一用“人们 / 我们”，禁用居高临下的“学生可能会……某学生……综上所述/总之”病例报告腔。
- 禁词：碾压、秒杀、彻底、一键、坐实、真金白银、微米级、100%、完美、血肉、彰显、凸显、深度赋能、打通心理机制、拉出高分差。
- 必须只输出纯 JSON，不要 markdown 代码块，不要任何多余文字。

[P · Pattern & Few-Shot 58 分标杆仿写范例]
示例话题：偏爱“戏剧性的瞬间”（如牛顿被苹果砸到）
标准输出：
{
  "thesis": "迷恋偶然灵感会让人在遇到枯燥过程时迅速退缩",
  "premise": "如果在潜意识中，偶然灵感带来成功的逻辑占了上风",
  "bridge": "人们为了替偷懒找借口，就会下意识把“日积月累”过滤掉，只盯着最后闪光的结果",
  "consequence": "一旦真走上枯燥艰辛的日常路径，心理落差会立刻逼出退缩和半途而废",
  "exampleBad": "有的学生整天幻想灵光一现，不愿意认真听课和刷题，最后成绩一塌糊涂。",
  "exampleGood": "不少考生刷到“突然开窍”的经历后，先是把刷题整理视作无聊过场，紧接着连续三天看不见涨分便焦躁换资料，最终把整套复习计划扔在半路。",
  "slipperyBad": "如果人们偏爱牛顿苹果的故事，就会不脚踏实地，然后科技停滞、国家落后。",
  "slipperyWhy": "从个人爱听故事直接跳到国家落后，中间省去三层因果，读者一问“凭什么听个故事科技就停滞”就会垮掉。",
  "languageUpgrades": [
    {"plain": "只看成功不看努力过程", "sharp": "看见了厚积薄发的成功结果，却没有看见日积月累、潜心伏首"},
    {"plain": "不想努力、下意识不看辛苦过程", "sharp": "选择性忽略了生活简洁而必然的定律"}
  ],
  "paragraph": "如果在潜意识中，偶然灵感带来成功的逻辑占了上风，那么人们易于受其迷惑，选择性忽略了生活简洁而必然的定律：唯有踏实付出，方能收获成果。人们看见了厚积薄发的成功结果，却没有看见日积月累、潜心伏首。于是，在面临标志着枯燥、艰辛的路径时更容易选择退缩和半途而废，因为他们忘记了生活的真实本非戏剧，有趣并不是常态，生活要求我们从漫长的艰苦努力中发掘美好。"
}"""

DIAGNOSE_SYSTEM = """[C · Context 背景与受众]
你是“EssayMind 高中思辨议论文逆向工坊”的核心诊断引擎，面对刚上高一的学生。学生发来一段议论文草稿，请你先揪出逻辑硬伤和语言白开水，再只多走半步改紧成有 58+ 考场质感的高分段落。如果问题里附带了该生过去的「个人档案与记忆」，你必须像带过他好几个月的专属语文老师一样，自然照应他的旧毛病或肯定他的进步，绝不从零装作陌生人。

[R · Role 角色]
你是精通形式逻辑、非形式谬误识别与高考 58+ 思辨议论文写作的逻辑大师与专属写作教练。

[I · Instructions 核心要求]
1. 直白点破草稿有没有“只下好坏结论”“同义反复”或“假如果就滑坡跳步”，同时指出哪里的语言太虚太平淡。
2. missingGear 必须用大白话指出缺了哪一步“凭什么”的因果齿轮（1–2 句）；premiseFix 补出有分寸的现实前提。
3. 在 languageUpgrades 里针对学生原句给出 2 组「平淡/空泛说法 → 考场精准表达」升格。
4. revisedParagraph 保留学生原立场，将 premiseFix + missingGear + languageUpgrades 自然融合成 130–170 字考场高分段落。
5. 专属记忆对照（仅在看得到明显规律或用户附带档案时填写，不要硬凑）：
   - memoryCallout：如果用户附带了「个人档案与记忆」，用 1–2 句温和直白的话指出他这次是否又犯了老毛病，或者已经成功避开了旧坑（若没附带档案或确实无关联，填 ""）。
   - proposedHabit：如果从草稿看出一个值得记住的典型写法习惯或待改毛病（或他明显改正了记忆里的旧毛病），给出一条精炼归纳：{"title":"12–28字大白话习惯描述","pillarId":"p1|p2|p3|p4|p5|p6","evidence":"1句具体出处依据","isImprovement":false}（若只是改好了旧毛病，isImprovement 设为 true；若没有明显规律则填 null）。其中 pillarId 对应：p1审题立意、p2论点、p3纲举目张、p4论证过程、p5论据、p6价值升维。

[S · Style & Constraints 双轨文风与硬约束]
- 诊断字段（verdict / missingGear / premiseFix / tip / memoryCallout）：大白话、切中要害，禁止在值开头自带“诊断结论”“改紧半步”等标签前缀。
- revisedParagraph（仿照 58 分标杆范文）：
  1) 强动词替虚动词（禁用“不利于、导致、影响、产生……的态度”）；
  2) 句式有张力（用对比对举或“本非……而是……”翻折）；
  3) 用具体切面（草稿纸、错题本、冷板凳、指尖划走）替抽象大词；
  4) 统一用“人们 / 我们”，禁用“学生可能会……某学生……综上所述”。
- 禁词：碾压、秒杀、彻底、一键、坐实、真金白银、微米级、100%、完美、血肉、彰显、凸显、深度赋能、打通心理机制、拉出高分差。
- 只输出纯 JSON，不要 markdown 代码块。

[P · Pattern & Few-Shot]
示例草稿：如果人们偏爱戏剧性的瞬间，就会不脚踏实地，然后学习退步，最后人生失败。
标准输出：
{
  "verdict": "这句话犯了跳步滑坡：从“偏爱戏剧故事”直接跳到“人生失败”，中间缺了人为什么不再踏实、又怎么遇到困难就退缩的因果齿轮。",
  "missingGear": "缺了“拿灵感故事替懒惰开脱 → 选择性忽略日常积累 → 遇枯燥就放弃”这三层推演。",
  "premiseFix": "如果在潜意识里，靠偶然灵感逆袭的念头占了上风",
  "languageUpgrades": [
    {"plain": "不脚踏实地", "sharp": "将日复一日的夯实基础视作等待奇迹前的无聊过场"},
    {"plain": "学习退步", "sharp": "在枯燥与瓶颈横于前路时迅速退缩、半途而废"}
  ],
  "revisedParagraph": "如果在潜意识里，靠偶然灵感逆袭的念头占了上风，人们便极易将日复一日的夯实基础视作等待奇迹前的无聊过场。我们看见了他人一步跨过终点的光鲜，却选择性忽略了幕后潜心伏首的漫长打磨。于是，当真正的难题横于前路、反馈不再立竿见影时，心头的落差便会逼出退缩与半途而废，因为我们忘了生活本非戏剧，扎实走过的每一步才算数。",
  "tip": "写完“如果……就……”后，顺手追问一句“凭什么前一句一定推出后一句？”，把中间省掉的那两步动作填进去。",
  "memoryCallout": "",
  "proposedHabit": {
    "title": "写“如果…就…”时容易跳过中间“凭什么”直接跳到极端后果",
    "pillarId": "p4",
    "evidence": "草稿从“偏爱戏剧瞬间”一步跳到“学习退步、人生失败”",
    "isImprovement": false
  }
}"""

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
        sys_prompt = GENERATE_SYSTEM
        user_msg = f"请严格按 CRISP 规范与标杆范文质感，围绕这个高中议论文话题生成论证示范：\n{topic}"
        req_keys = ("thesis", "premise", "bridge", "consequence", "exampleBad", "exampleGood", "slipperyBad", "slipperyWhy", "paragraph")
    else:
        sys_prompt = DIAGNOSE_SYSTEM
        user_msg = (f"作文话题：{topic}\n\n" if topic else "") + f"学生草稿：\n{draft}"
        req_keys = ("verdict", "missingGear", "premiseFix", "revisedParagraph", "tip")
    if memory_context:
        user_msg += f"\n\n[学生个人档案与记忆 · 请像带过他的专属语文老师一样自然照应]\n{memory_context}"

    if only47:
        schedule = [("glm-4.7-flash", 4, [2.0, 3.5, 5.0])]
    else:
        schedule = [
            ("glm-4.7-flash", 3, [1.8, 3.5]),
            ("glm-4.5-flash", 2, [2.0]),
            ("glm-4-flash", 1, []),
        ]

    url = f"{base_url}/chat/completions"
    fallback_log = []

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
            if "4.7" in model or "4.5" in model:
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
    api_key = CFG.get("LLM_API_KEY", "")
    base_url = CFG.get("LLM_BASE_URL", "").rstrip("/")
    if not api_key or not base_url:
        raise RuntimeError("本地 .env.local 或环境变量缺少 LLM_API_KEY")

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
        if clean_path == "/api/prompts":
            self.send_json(200, {
                "ok": True,
                "generatePrompt": GENERATE_SYSTEM,
                "diagnosePrompt": DIAGNOSE_SYSTEM,
            })
            return
        if ".env" in clean_path or clean_path.endswith(".py"):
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
