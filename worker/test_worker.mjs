import test from "node:test";
import assert from "node:assert/strict";
import worker from "./src/worker.js";

const ALLOWED_ORIGIN = "https://justin-meiz.github.io";

test("GET / redirects to EssayMind GitHub Pages", async () => {
  const req = new Request("https://essamin.lzs127abc.workers.dev/");
  const resp = await worker.fetch(req, {}, {});
  assert.equal(resp.status, 302);
  assert.equal(resp.headers.get("location"), "https://justin-meiz.github.io/essaymind-web/");
});

test("GET /api/health reports hasKey status and CORS header", async () => {
  const req = new Request("https://essamin.lzs127abc.workers.dev/api/health", {
    headers: { Origin: ALLOWED_ORIGIN },
  });
  const respNoKey = await worker.fetch(req, {}, {});
  assert.equal(respNoKey.status, 200);
  assert.equal(respNoKey.headers.get("access-control-allow-origin"), ALLOWED_ORIGIN);
  const dataNoKey = await respNoKey.json();
  assert.equal(dataNoKey.hasKey, false);
  assert.equal(dataNoKey.proxy, "cloudflare-worker");

  const respWithKey = await worker.fetch(req, { LLM_API_KEY: "dummy-key" }, {});
  const dataWithKey = await respWithKey.json();
  assert.equal(dataWithKey.hasKey, true);
});

test("OPTIONS preflight honors allowed origin and blocks unknown origin", async () => {
  const okReq = new Request("https://essamin.lzs127abc.workers.dev/api/generate-arg", {
    method: "OPTIONS",
    headers: { Origin: ALLOWED_ORIGIN },
  });
  const okResp = await worker.fetch(okReq, {}, {});
  assert.equal(okResp.status, 204);
  assert.equal(okResp.headers.get("access-control-allow-origin"), ALLOWED_ORIGIN);

  const badReq = new Request("https://essamin.lzs127abc.workers.dev/api/generate-arg", {
    method: "OPTIONS",
    headers: { Origin: "https://evil.example.com" },
  });
  const badResp = await worker.fetch(badReq, {}, {});
  assert.equal(badResp.status, 403);
});

test("POST /api/generate-arg validates origin, rate limit, missing key, bad input, and mocks upstream success", async () => {
  const makePost = (body, origin = ALLOWED_ORIGIN) =>
    new Request("https://essamin.lzs127abc.workers.dev/api/generate-arg", {
      method: "POST",
      headers: { "Content-Type": "application/json", Origin: origin },
      body: JSON.stringify(body),
    });

  // 1. Disallowed origin
  const rOrigin = await worker.fetch(makePost({ mode: "generate", topic: "测试" }, "https://bad.site"), {}, {});
  assert.equal(rOrigin.status, 403);

  // 2. Rate limiter blocked
  const rLimit = await worker.fetch(
    makePost({ mode: "generate", topic: "测试" }),
    { LLM_API_KEY: "k", API_RATE_LIMITER: { limit: async () => ({ success: false }) } },
    {}
  );
  assert.equal(rLimit.status, 429);

  // 3. Invalid mode
  const rBad = await worker.fetch(makePost({ mode: "unknown" }), { LLM_API_KEY: "k" }, {});
  assert.equal(rBad.status, 400);

  // 4. Missing key
  const rNoKey = await worker.fetch(makePost({ mode: "generate", topic: "测试" }), {}, {});
  assert.equal(rNoKey.status, 503);

  // 5. Upstream success (mock global fetch & verify encrypted secret prompts are injected)
  let seenSystemPrompt = "";
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (_url, init) => {
    const reqBody = JSON.parse(init?.body || "{}");
    seenSystemPrompt = reqBody?.messages?.[0]?.content || "";
    const userMsg = reqBody?.messages?.[1]?.content || "";
    const isDiagnose = userMsg.includes("学生草稿");
    const payload = isDiagnose
      ? {
          verdict: "草稿从图省事直接跳到结果，缺了中间因果链。",
          missingGear: "缺了依赖快捷方式导致耐力退化的中间环节。",
          premiseFix: "如果在日常练习中频繁依赖速成套路",
          languageUpgrades: [{ plain: "学习退步", sharp: "在陌生问题前迅速卡壳" }],
          revisedParagraph:
            "如果在日常练习中频繁依赖速成套路，人们便容易把扎实拆解题干的过程视作多余过场，久而久之面对陌生条件便只剩卡壳。",
          tip: "写完如果就之后，追问一句凭什么。",
          memoryCallout: "",
          proposedHabit: null,
        }
      : {
          thesis: "迷恋捷径会削弱长期思考定力",
          premise: "当人们习惯几秒获得现成答案",
          bridge: "反复省去排查细节的摩擦后，独立梳理复杂因果的耐心会逐渐变薄",
          consequence: "真上考场面对陌生变式题时就无从下手",
          exampleBad: "很多同学天天走捷径，最后成绩很差。",
          exampleGood: "不少人依赖速成清单，错题只看答案不亲自重推，月考一换条件就卡壳。",
          slipperyBad: "如果看总结，以后人生就彻底失败。",
          slipperyWhy: "中间跳过了习惯固化到能力退化的环节。",
          languageUpgrades: [{ plain: "失去耐心", sharp: "消解主动辨别的耐心" }],
          paragraph:
            "当人们习惯借助速成工具省去排查细节的麻烦，原本独立拆解难题的耐心便会被悄悄消解。真正决定考场发挥的，从来不是背下多少现成套话，而是直面陌生条件时步步推进的定力。",
        };
    return new Response(
      JSON.stringify({
        choices: [{ message: { content: JSON.stringify(payload) } }],
      }),
      { status: 200, headers: { "Content-Type": "application/json" } }
    );
  };

  try {
    const rOk = await worker.fetch(
      makePost({ mode: "generate", topic: "速成攻略与慢思考" }),
      {
        LLM_API_KEY: "dummy-secret",
        PROMPT_GENERATE_1: "SECRET_PART_ONE\n",
        PROMPT_GENERATE_2: "SECRET_PART_TWO",
        API_RATE_LIMITER: { limit: async () => ({ success: true }) },
      },
      {}
    );
    assert.equal(rOk.status, 200);
    const data = await rOk.json();
    assert.equal(data.ok, true);
    assert.equal(data.modelUsed, "glm-4.7-flash");
    assert.equal(data.result.thesis, "迷恋捷径会削弱长期思考定力");
    assert.equal(seenSystemPrompt, "SECRET_PART_ONE\nSECRET_PART_TWO");

    // 6. Diagnose mode uses PROMPT_DIAGNOSE secret
    const rDiag = await worker.fetch(
      makePost({ mode: "diagnose", draft: "只看速成技巧不思考，成绩就会一塌糊涂。" }),
      {
        LLM_API_KEY: "dummy-secret",
        PROMPT_DIAGNOSE: "SECRET_DIAG_ONLY",
        API_RATE_LIMITER: { limit: async () => ({ success: true }) },
      },
      {}
    );
    assert.equal(rDiag.status, 200);
    assert.equal(seenSystemPrompt, "SECRET_DIAG_ONLY");
  } finally {
    globalThis.fetch = originalFetch;
  }
});
