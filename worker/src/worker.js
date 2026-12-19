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

const FALLBACK_GENERATE_PROMPT =
  '你是高中议论文逻辑助手。请只输出纯 JSON（不要 markdown 代码块），字段：thesis, premise, bridge, consequence, exampleBad, exampleGood, slipperyBad, slipperyWhy, languageUpgrades([{"plain":"","sharp":""}]), paragraph。';

const FALLBACK_DIAGNOSE_PROMPT =
  '你是高中议论文诊断助手。请只输出纯 JSON（不要 markdown 代码块），字段：verdict, missingGear, premiseFix, languageUpgrades([{"plain":"","sharp":""}]), revisedParagraph, tip, memoryCallout, proposedHabit({"title":"","pillarId":"p4","evidence":"","isImprovement":false}|null)。';

function getSystemPrompt(mode, env) {
  if (mode === "generate") {
    const full = String(env?.PROMPT_GENERATE ?? "");
    if (full.trim()) return full.trim();
    const combined = `${String(env?.PROMPT_GENERATE_1 ?? "")}${String(env?.PROMPT_GENERATE_2 ?? "")}`;
    return combined.trim() || FALLBACK_GENERATE_PROMPT;
  }
  const diag = String(env?.PROMPT_DIAGNOSE ?? "").trim();
  return diag || FALLBACK_DIAGNOSE_PROMPT;
}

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

  const msKey = String(env?.MODELSCOPE_API_KEY || "").trim();
  const zhipuKey = String(env?.LLM_API_KEY || "").trim();
  const baseUrl = String(env?.LLM_BASE_URL || DEFAULT_BASE_URL).trim().replace(/\/+$/, "");
  const isModelScope = baseUrl.includes("modelscope.cn") || Boolean(msKey);
  const apiKey = msKey || zhipuKey;
  if (!apiKey) {
    return jsonResponse({ ok: false, error: "云端密钥尚未配置，请联系管理员在 Cloudflare 后台添加 LLM_API_KEY" }, 503, headerOrigin);
  }

  const sysPrompt = getSystemPrompt(mode, env);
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

  const envModels = String(env?.LLM_MODELS || "")
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);

  const schedule = [];
  if (only47) {
    schedule.push([envModels[0] || "glm-4.7-flash", 3, [1500, 3000], baseUrl, apiKey]);
  } else if (envModels.length > 0) {
    envModels.forEach((m, idx) => {
      schedule.push([m, idx === 0 ? 2 : 1, idx === 0 ? [1500] : [], baseUrl, apiKey]);
    });
  } else {
    schedule.push(
      ["glm-4.7-flash", 2, [1500], baseUrl, apiKey],
      ["glm-4.5-flash", 2, [1500], baseUrl, apiKey],
      ["glm-4-flash", 1, [], baseUrl, apiKey]
    );
  }
  if (isModelScope && zhipuKey && msKey && zhipuKey !== msKey) {
    schedule.push(
      ["glm-4.7-flash", 1, [], DEFAULT_BASE_URL, zhipuKey],
      ["glm-4.5-flash", 1, [], DEFAULT_BASE_URL, zhipuKey]
    );
  }

  const fallbackLog = [];

  for (const [model, maxAttempts, waits, candBase, candKey] of schedule) {
    const upstreamUrl = `${candBase}/chat/completions`;
    const candIsMs = candBase.includes("modelscope.cn");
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
      if (candIsMs) {
        bodyObj.enable_thinking = false;
      } else if (model.includes("4.7") || model.includes("4.5")) {
        bodyObj.thinking = { type: "disabled" };
      }

      try {
        const upstreamResp = await fetch(upstreamUrl, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "Authorization": `Bearer ${candKey}`,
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

  const apiKey = String(env?.ASR_API_KEY || env?.LLM_API_KEY || "").trim();
  const rawBase = String(env?.ASR_BASE_URL || env?.LLM_BASE_URL || DEFAULT_BASE_URL).trim().replace(/\/+$/, "");
  const baseUrl = rawBase.includes("modelscope.cn") ? DEFAULT_BASE_URL : rawBase;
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
        const hasKey = Boolean(String(env?.MODELSCOPE_API_KEY || env?.LLM_API_KEY || "").trim());
        const cfgModels = String(env?.LLM_MODELS || "")
          .split(",")
          .map((s) => s.trim())
          .filter(Boolean);
        const body = {
          ok: true,
          hasKey,
          models: cfgModels.length ? cfgModels : ["glm-4.7-flash", "glm-4.5-flash", "glm-4-flash"],
          retryPolicy: cfgModels.length ? cfgModels.join(" -> ") : "4.7x2 -> 4.5x2 -> 4-flash",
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
