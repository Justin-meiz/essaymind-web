/**
 * EssayMind Cloudflare Worker Proxy (`essamin`)
 * Proxies AI generation, draft diagnosis, and ASR transcription to Zhipu BigModel
 * without exposing the developer's LLM_API_KEY in public frontend assets.
 */

const DEFAULT_BASE_URL = "https://open.bigmodel.cn/api/paas/v4";
const DEFAULT_ALLOWED_ORIGINS = [
  "https://justin-meiz.github.io",
  "http://127.0.0.1:8765",
  "http://localhost:8765",
  "https://essamin.lzs127abc.workers.dev",
];
const PUBLIC_PAGE_URL = "https://justin-meiz.github.io/essaymind-web/";
const MAX_JSON_BODY_BYTES = 20480;
const MAX_ASR_BYTES = 15 * 1024 * 1024;
const VALID_PILLARS = new Set(["p1", "p2", "p3", "p4", "p5", "p6"]);

const PREFIX_RE = new RegExp(
  "^(?:[①②③④⑤]|[1-5][\\.\\、\\)）])?\\s*" +
    "(?:分论点|现实前提|中间齿轮|具体后果|后果推演|反面例子|边界内(?:的)?精准剪裁(?:例子)?|精准剪裁|滑坡反例|滑坡排错|诊断结论|缺了哪步中间齿轮|补齐后的现实前提|改紧半步(?:示范段)?|合成示范段)[:：\\s]*"
);

const AI_GENERATE_PROMPT = `[C · Context 背景与受众]
你是“EssayMind 高中思辨议论文逆向工坊”的核心引擎，面向刚上高一、容易写空话与流水账的学生，示范如何把一个话题拆成紧致有因果的 4 步逻辑链，并把平淡白开水升格成高考 58+ 质感的议论文主体段。

[R · Role 角色]
你是精通形式逻辑、非形式谬误识别与高考 58+ 思辨议论文写作的逻辑大师与一线写作教练。你的表达严谨克制、步步咬合、言简意赅，绝不写同义反复的车轱辘话，也绝不堆砌空洞排比。

[I · Instructions 核心逻辑铁律]
1. 严禁同义反复：绝不能用“忽视长期学习”去解释“不利于长期学习”，每跨一步因果必须写出真实的心理诱因或现实机制（讲清“凭什么”）。
2. 论据方向必须一致：exampleGood 必须正面印证本段推演出的后果，只剪 3 个贴合论点的连续动作，用真实普遍的校园/家庭/网络日常场景（严禁编造假新闻/假名言，严禁写成“后来改过自新考了高分”的反方向鸡汤）。
3. 滑坡反例必须真滑坡：slipperyBad 必须是“由小前提一步跨到极端大后果”的跳步谬误（如“看了几天短视频，一辈子就荒废了”），绝不能写成与论点相反的主张。
4. 先升格语言再成段：先在 languageUpgrades 中列出 2–3 组「平淡白话 → 考场精准表达」对照，再把这些精准表达自然写进 paragraph。
5. 示范段禁止拼接废话：paragraph 必须像下方标杆范文那样一气呵成（130–175 字），只把 premise → bridge → consequence → exampleGood 自然融合成一段紧凑的高分议论文，严禁把 exampleBad、slipperyBad、slipperyWhy 或任何序号标签拼进示范段。

[S · Style & Constraints 双轨文风与 4 条逆向语言法则]
- 轨道一（拆解字段：thesis / premise / bridge / consequence / exampleBad / exampleGood / slipperyBad / slipperyWhy）：用高一秒懂的紧凑大白话。长度约束：thesis(15-28字)、premise(18-35字)、bridge(25-50字)、consequence(25-50字)、exampleBad(20-40字)、exampleGood(35-65字)、slipperyBad(18-35字)、slipperyWhy(25-50字)。严禁在字段值开头自带“①”“现实前提”“中间齿轮”“反面例子”“滑坡反例”等标签前缀。
- 轨道二（示范段 paragraph —— 逆向提炼自 58 分标杆范文，必须严格遵守）：
  1) 强动词替虚动词：禁用“不利于、导致、影响、产生……的态度/期望、……的重要性”等软绵绵虚动词，换用带画面与阻力的精准动词（如“抽空、消解、滤去、裹挟、驯化、视作过场、贴上标签、稀释”）。
  2) 句式张力：段内至少自然融入 2 种——对比对举（“看见了……却看不见……”）、翻折界定（“本非……而是……”）、克制的四字节拍（如“潜心伏首、日积月累”），或段尾一句冷峻反问。
  3) 具象切面替抽象大词：用具体可感的物象和动作（如“错题本、草稿纸、冷板凳、收藏夹、指尖划走”）替代空心的“基础知识、长期学习、消极态度”。
  4) 平视思辨口吻：统一用“人们 / 我们”，禁用居高临下的“学生可能会……某学生……综上所述/总之”病例报告腔。
- 禁词：绝不使用夸张营销词或抽象评价黑话（如“深度赋能”“彰显”“凸显”等）。
- 必须只输出纯 JSON，不要 markdown 代码块，不要任何多余文字。

[P · Pattern & Few-Shot 58 分标杆仿写范例]
示例话题：偏爱“突然开窍”的戏剧故事（如牛顿被苹果砸到）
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
}`;

const AI_DIAGNOSE_PROMPT = `[C · Context 背景与受众]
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
- 禁词：绝不使用夸张营销词或抽象评价黑话（如“深度赋能”“彰显”“凸显”等）。
- 只输出纯 JSON，不要 markdown 代码块。

[P · Pattern & Few-Shot]
示例草稿：如果大家只顾着省时省力，就会慢慢变懒，然后学习退步，最后人生失败。
标准输出：
{
  "verdict": "这句话犯了跳步滑坡：从“图省时省力”直接跳到“人生失败”，中间缺了人为什么不再踏实、又怎么遇到困难就退缩的因果齿轮。",
  "missingGear": "缺了“把省事当成习惯 → 选择性忽略日常打磨 → 遇枯燥就放弃”这三层推演。",
  "premiseFix": "如果在潜意识里，图省事走捷径的念头占了上风",
  "languageUpgrades": [
    {"plain": "慢慢变懒", "sharp": "将日复一日的夯实基础视作等待结果前的无聊过场"},
    {"plain": "学习退步", "sharp": "在枯燥与瓶颈横于前路时迅速退缩、半途而废"}
  ],
  "revisedParagraph": "如果在潜意识里，图省事走捷径的念头占了上风，人们便极易将日复一日的夯实基础视作等待结果前的无聊过场。我们看见了他人一步跨过终点的光鲜，却选择性忽略了幕后潜心伏首的漫长打磨。于是，当真正的难题横于前路、反馈不再立竿见影时，心头的落差便会逼出退缩与半途而废，因为我们忘了生活本非捷径，扎实走过的每一步才算数。",
  "tip": "写完“如果……就……”后，顺手追问一句“凭什么前一句一定推出后一句？”，把中间省掉的那两步动作填进去。",
  "memoryCallout": "",
  "proposedHabit": {
    "title": "写“如果…就…”时容易跳过中间“凭什么”直接跳到极端后果",
    "pillarId": "p4",
    "evidence": "草稿从“只顾着省时省力”一步跳到“学习退步、人生失败”",
    "isImprovement": false
  }
}`;

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function getAllowedOrigins(env) {
  const raw = String(env?.ALLOWED_ORIGINS || "").trim();
  if (!raw) return DEFAULT_ALLOWED_ORIGINS;
  return raw
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
}

function resolveCorsOrigin(request, env) {
  const origin = request.headers.get("Origin");
  if (!origin) return { allowed: true, headerOrigin: "*" };
  const allowList = getAllowedOrigins(env);
  if (allowList.includes("*")) return { allowed: true, headerOrigin: "*" };
  if (allowList.includes(origin)) return { allowed: true, headerOrigin: origin };
  return { allowed: false, headerOrigin: "" };
}

function corsHeaders(headerOrigin) {
  const headers = {
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type",
    "Access-Control-Max-Age": "86400",
    "Vary": "Origin",
  };
  if (headerOrigin) headers["Access-Control-Allow-Origin"] = headerOrigin;
  return headers;
}

function jsonResponse(payload, status, headerOrigin) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      ...corsHeaders(headerOrigin),
    },
  });
}

function cleanField(val) {
  let s = String(val ?? "").trim();
  for (let i = 0; i < 2; i++) {
    const ns = s.replace(PREFIX_RE, "").trim();
    if (ns === s) break;
    s = ns;
  }
  return s;
}

function extractJson(rawText) {
  let txt = String(rawText ?? "").trim();
  txt = txt.replace(/^```(?:json)?\s*/i, "").replace(/\s*```$/, "");
  const start = txt.indexOf("{");
  const end = txt.lastIndexOf("}");
  if (start === -1 || end <= start) {
    throw new Error("模型未返回有效 JSON 对象");
  }
  return JSON.parse(txt.slice(start, end + 1));
}

async function checkRateLimit(request, env, routeKey) {
  if (!env?.API_RATE_LIMITER || typeof env.API_RATE_LIMITER.limit !== "function") {
    return true;
  }
  const ip = request.headers.get("CF-Connecting-IP") || "unknown";
  const { success } = await env.API_RATE_LIMITER.limit({ key: `${ip}:${routeKey}` });
  return Boolean(success);
}

function logEvent(level, data) {
  const line = JSON.stringify(data);
  if (level === "error") console.error(line);
  else console.log(line);
}

async function handleGenerate(request, env, headerOrigin) {
  const rawBody = await request.text();
  if (!rawBody || new TextEncoder().encode(rawBody).length > MAX_JSON_BODY_BYTES) {
    return jsonResponse({ ok: false, error: "请求内容长度不合规" }, 400, headerOrigin);
  }

  let reqJson;
  try {
    reqJson = JSON.parse(rawBody);
  } catch {
    return jsonResponse({ ok: false, error: "请求格式错误，需要 JSON" }, 400, headerOrigin);
  }

  const mode = reqJson?.mode;
  const topic = String(reqJson?.topic ?? "").trim();
  const draft = String(reqJson?.draft ?? "").trim();
  const only47 = Boolean(reqJson?.only47);
  const memoryContext = String(reqJson?.memoryContext ?? "").trim().slice(0, 2000);

  if (mode !== "generate" && mode !== "diagnose") {
    return jsonResponse({ ok: false, error: "无效的模式" }, 400, headerOrigin);
  }
  if (mode === "generate" && (!topic || topic.length > 500)) {
    return jsonResponse({ ok: false, error: "请输入 1–500 字的作文话题" }, 400, headerOrigin);
  }
  if (mode === "diagnose" && (!draft || draft.length > 1000)) {
    return jsonResponse({ ok: false, error: "请先粘贴 1–1000 字的草稿" }, 400, headerOrigin);
  }

  const apiKey = String(env?.LLM_API_KEY || "").trim();
  const baseUrl = String(env?.LLM_BASE_URL || DEFAULT_BASE_URL).trim().replace(/\/+$/, "");
  if (!apiKey) {
    return jsonResponse({ ok: false, error: "云端密钥尚未配置，请联系管理员在 Cloudflare 后台添加 LLM_API_KEY" }, 503, headerOrigin);
  }

  const sysPrompt = mode === "generate" ? AI_GENERATE_PROMPT : AI_DIAGNOSE_PROMPT;
  let userMsg =
    mode === "generate"
      ? `请严格按规范与标杆范文质感，围绕这个高中议论文话题生成论证示范：\n${topic}`
      : `${topic ? `作文话题：${topic}\n\n` : ""}学生草稿：\n${draft}`;
  if (memoryContext) {
    userMsg += `\n\n[学生个人档案与记忆 · 请像带过他的专属语文老师一样自然照应]\n${memoryContext}`;
  }

  const reqKeys =
    mode === "generate"
      ? ["thesis", "premise", "bridge", "consequence", "exampleBad", "exampleGood", "slipperyBad", "slipperyWhy", "paragraph"]
      : ["verdict", "missingGear", "premiseFix", "revisedParagraph", "tip"];

  const schedule = only47
    ? [["glm-4.7-flash", 3, [1500, 3000]]]
    : [
        ["glm-4.7-flash", 2, [1500]],
        ["glm-4.5-flash", 2, [1500]],
        ["glm-4-flash", 1, []],
      ];

  const fallbackLog = [];
  const upstreamUrl = `${baseUrl}/chat/completions`;

  for (const [model, maxAttempts, waits] of schedule) {
    for (let attempt = 0; attempt < maxAttempts; attempt++) {
      const bodyObj = {
        model,
        messages: [
          { role: "system", content: sysPrompt },
          { role: "user", content: userMsg },
        ],
        max_tokens: 1500,
        temperature: 0.4,
      };
      if (model.includes("4.7") || model.includes("4.5")) {
        bodyObj.thinking = { type: "disabled" };
      }

      try {
        const upstreamResp = await fetch(upstreamUrl, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "Authorization": `Bearer ${apiKey}`,
            "User-Agent": "EssayMind-Worker/1.0",
          },
          body: JSON.stringify(bodyObj),
        });
        const respText = await upstreamResp.text();
        if (!upstreamResp.ok) {
          throw new Error(`HTTP ${upstreamResp.status}: ${respText.slice(0, 140)}`);
        }
        const respData = JSON.parse(respText);
        const content = respData?.choices?.[0]?.message?.content || "";
        const parsed = extractJson(content);

        for (const rk of reqKeys) {
          const cleaned = cleanField(parsed[rk]);
          if (!cleaned) throw new Error(`Missing field: ${rk}`);
          parsed[rk] = cleaned;
        }

        const rawUps = Array.isArray(parsed.languageUpgrades) ? parsed.languageUpgrades : [];
        parsed.languageUpgrades = rawUps
          .filter((item) => item && typeof item === "object")
          .map((item) => ({ plain: cleanField(item.plain), sharp: cleanField(item.sharp) }))
          .filter((item) => item.plain && item.sharp);

        if (mode === "diagnose") {
          parsed.memoryCallout = cleanField(parsed.memoryCallout || "");
          const ph = parsed.proposedHabit;
          if (ph && typeof ph === "object" && String(ph.title || "").trim()) {
            const pid = String(ph.pillarId || "p4").trim();
            parsed.proposedHabit = {
              title: cleanField(ph.title),
              pillarId: VALID_PILLARS.has(pid) ? pid : "p4",
              evidence: cleanField(ph.evidence || ""),
              isImprovement: Boolean(ph.isImprovement),
            };
          } else {
            parsed.proposedHabit = null;
          }
        }

        return jsonResponse({ ok: true, modelUsed: model, fallbackLog, result: parsed }, 200, headerOrigin);
      } catch (err) {
        const msg = err instanceof Error ? err.message : String(err);
        fallbackLog.push(`${model}#${attempt + 1}: ${msg.slice(0, 140)}`);
        if (attempt < maxAttempts - 1 && attempt < waits.length) {
          await sleep(waits[attempt]);
        }
      }
    }
  }

  return jsonResponse({ ok: false, error: `模型重试与降级均未成功：${fallbackLog.join(" | ")}` }, 502, headerOrigin);
}

async function handleAsr(request, env, headerOrigin) {
  const ctype = request.headers.get("Content-Type") || "";
  if (!ctype.toLowerCase().includes("multipart/form-data")) {
    return jsonResponse({ ok: false, error: "需要 multipart/form-data 上传音频" }, 400, headerOrigin);
  }
  const contentLen = Number(request.headers.get("Content-Length") || "0");
  if (contentLen > MAX_ASR_BYTES) {
    return jsonResponse({ ok: false, error: "音频文件大小超限（最大 15 MB）" }, 400, headerOrigin);
  }

  const apiKey = String(env?.LLM_API_KEY || "").trim();
  const baseUrl = String(env?.LLM_BASE_URL || DEFAULT_BASE_URL).trim().replace(/\/+$/, "");
  if (!apiKey) {
    return jsonResponse({ ok: false, error: "云端密钥尚未配置，请联系管理员在 Cloudflare 后台添加 LLM_API_KEY" }, 503, headerOrigin);
  }

  const incomingForm = await request.formData();
  const fileEntry = incomingForm.get("file");
  if (!fileEntry || typeof fileEntry === "string") {
    return jsonResponse({ ok: false, error: "未收到有效音频文件字段 file" }, 400, headerOrigin);
  }
  if (typeof fileEntry.size === "number" && fileEntry.size > MAX_ASR_BYTES) {
    return jsonResponse({ ok: false, error: "音频文件大小超限（最大 15 MB）" }, 400, headerOrigin);
  }

  const outForm = new FormData();
  outForm.append("model", "glm-asr-2512");
  outForm.append("file", fileEntry, fileEntry.name || "audio.wav");

  const upstreamResp = await fetch(`${baseUrl}/audio/transcriptions`, {
    method: "POST",
    headers: {
      "Authorization": `Bearer ${apiKey}`,
      "User-Agent": "EssayMind-Worker/1.0",
    },
    body: outForm,
  });

  const respText = await upstreamResp.text();
  if (!upstreamResp.ok) {
    return jsonResponse({ ok: false, error: `语音识别请求失败 (HTTP ${upstreamResp.status})` }, 502, headerOrigin);
  }

  const data = JSON.parse(respText);
  return jsonResponse({ ok: true, text: String(data?.text || "").trim() }, 200, headerOrigin);
}

export default {
  async fetch(request, env, _ctx) {
    const startMs = Date.now();
    const url = new URL(request.url);
    const { pathname } = url;

    try {
      if (pathname === "/") {
        logEvent("info", { event: "redirect_home", method: request.method, path: pathname, status: 302, ms: Date.now() - startMs });
        return Response.redirect(PUBLIC_PAGE_URL, 302);
      }

      const cors = resolveCorsOrigin(request, env);
      if (request.method === "OPTIONS") {
        if (!cors.allowed) {
          return jsonResponse({ ok: false, error: "Origin not allowed" }, 403, "");
        }
        return new Response(null, { status: 204, headers: corsHeaders(cors.headerOrigin) });
      }

      if (pathname === "/api/health" && request.method === "GET") {
        const hasKey = Boolean(String(env?.LLM_API_KEY || "").trim());
        const body = {
          ok: true,
          hasKey,
          models: ["glm-4.7-flash", "glm-4.5-flash", "glm-4-flash"],
          retryPolicy: "4.7x2 -> 4.5x2 -> 4-flash",
          proxy: "cloudflare-worker",
        };
        logEvent("info", { event: "health", method: "GET", path: pathname, status: 200, hasKey, ms: Date.now() - startMs });
        return jsonResponse(body, 200, cors.allowed ? cors.headerOrigin : "*");
      }

      if (!cors.allowed) {
        logEvent("info", { event: "cors_blocked", method: request.method, path: pathname, status: 403, ms: Date.now() - startMs });
        return jsonResponse({ ok: false, error: "不允许的来源域名" }, 403, "");
      }

      if (pathname === "/api/generate-arg" && request.method === "POST") {
        if (!(await checkRateLimit(request, env, "generate"))) {
          logEvent("info", { event: "rate_limited", route: "generate", status: 429, ms: Date.now() - startMs });
          return jsonResponse({ ok: false, error: "请求过于频繁，请稍等一分钟再试" }, 429, cors.headerOrigin);
        }
        const resp = await handleGenerate(request, env, cors.headerOrigin);
        logEvent("info", { event: "generate", method: "POST", path: pathname, status: resp.status, ms: Date.now() - startMs });
        return resp;
      }

      if (pathname === "/api/asr" && request.method === "POST") {
        if (!(await checkRateLimit(request, env, "asr"))) {
          logEvent("info", { event: "rate_limited", route: "asr", status: 429, ms: Date.now() - startMs });
          return jsonResponse({ ok: false, error: "语音识别过于频繁，请稍等再试" }, 429, cors.headerOrigin);
        }
        const resp = await handleAsr(request, env, cors.headerOrigin);
        logEvent("info", { event: "asr", method: "POST", path: pathname, status: resp.status, ms: Date.now() - startMs });
        return resp;
      }

      return jsonResponse({ ok: false, error: "Not Found" }, 404, cors.headerOrigin);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      logEvent("error", { event: "unhandled_error", method: request.method, path: pathname, status: 500, error: msg.slice(0, 200), ms: Date.now() - startMs });
      return jsonResponse({ ok: false, error: "服务器内部处理异常" }, 500, "*");
    }
  },
};
