"""Two-Wave Hybrid DAG orchestrator with localized retry, verbatim backfill, and v5.2 pack assembly."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from typing import Any, Awaitable, Callable

from pydantic import BaseModel

from engine.config import EngineConfig, estimate_cost_cny
from engine.consistency import (
    assert_lock_integrity,
    assert_truth_integrity,
    freeze_stage1a,
    freeze_stage1_truth,
    run_four_point_consistency_audit,
)
from engine.llm_client import LLMClientProtocol
from engine.patch_guard import apply_json_patch, validate_patch_list
from engine.preprocess import (
    backfill_verbatim_anchors,
    build_immutable_static_prefix,
    build_slim_strong_prefix,
    classify_essay_type_heuristic,
    normalize_dissection_ablations,
    split_into_sentences,
)
from engine.prompt_vault import load_private_prompts
from engine.redline_gate import RedlineGate, extract_delayed_json
from engine.schemas import (
    ConceptLadderOutput,
    ConsistencyAuditOutput,
    GlobalBlueprintOutput,
    ModuleTrace,
    ParagraphDissectionBare,
    ParagraphDissectionFull,
    PipelineRunReport,
    SentenceMap,
    Stage1aLocksOutput,
    Stage1UnifiedTruthOutput,
    SummaryPracticeFlawOutput,
    TransferDiagnosticOutput,
)

EventCallback = Callable[[dict[str, Any]], Awaitable[None] | None]


async def _emit(cb: EventCallback | None, event: dict[str, Any]) -> None:
    if cb is None:
        return
    res = cb(event)
    if asyncio.iscoroutine(res):
        await res


def _format_sent_map(sent_map: SentenceMap) -> str:
    lines = ["[题干物理分句]"]
    for s in sent_map.prompt_sentences:
        lines.append(f"{s.sentence_id}: {s.text}")
    if sent_map.essay_paragraphs:
        lines.append("[范文物理分句（只准引用ID，严禁手抄原句）]")
        for para in sent_map.essay_paragraphs:
            for s in para:
                lines.append(f"{s.sentence_id}: {s.text}")
    return "\n".join(lines)


_MODULE_RULES: dict[str, str] = {
    "stage1_truth": (
        "【stage1_truth 强推理单核审题总控硬规则】\n"
        "- promptLocks（2-3项）：每项字段名严格为 {\"phrase\": \"原题连续子串\", \"group\": \"time\"|\"actor\"|\"result\", \"groupLabel\": \"中文标签\", \"unlock\": \"破锁说明\"}，group 只能取英文 time/actor/result 之一，phrase 彼此绝不重叠！\n"
        "- hiddenPreconditions（>=2项）：每项字段名严格为 {\"surfacePhrase\": \"原题连续子串\", \"impliedPremise\": \"...\", \"coreConflict\": \"...\"}；switches 每项为 {\"keyword\": \"...\", \"explain\": \"...\"}。\n"
        "- atomicDeconstruction：surface_locks（2-6项）每项 surface_span 必须是原题干精确连续子串且覆盖 >=2 种不同 lock_role（time_space/actor_relation/stance_constraint/mechanism_part）；\n"
        "- implicit_context_premise 与 unpacked_premise 必须揭示题干未明写的现实处境/限制，严禁复述原题字面（EchoRatio <= 0.35），严禁使用“蕴含深刻哲理/引发深入思考/具有重要时代意义/辩证统一/缺一不可/相辅相成/共同进步”；\n"
        "- rejected_naive_reading 与 language_boundary_not_this 每条必须显式包含否定或错解词（如 不是/不等于/并非/误以为/忽略）；\n"
        "- conceptAnalysis.keyTerms（>=2项）每项 term 必须是原始题干精确连续子串；angles（>=3项）必须且只能有 1 项 isAuthorLevel: true；\n"
        "- deepDims（>=3项）每项 options 至少 2 项且恰好 1 项 isDeep: true；selectedConceptIds 必须从系统前缀 CONCEPT BANK 中严格选 2 个真实 id；paragraphRoles 严格输出 3 个推进阶段角色说明。"
    ),
    "stage1a": (
        "【stage1a 专属硬规则】\n"
        "- promptLocks（2-3项）：每项 phrase 必须是原始题干中的精确连续子串，且彼此绝对不重叠，尽量覆盖 2-3 个不同 group（time / actor / result）。\n"
        "- deepDimFirst.options 至少 2 项，且必须恰好 1 项 isDeep: true。"
    ),
    "stage1b_blueprint": (
        "【stage1b_blueprint 专属硬规则】\n"
        "- lockedLockRefinements 的 phrase 列表必须与 Stage 1a promptLocks 的 phrase 数量相同、顺序与字面一字不差（严禁增删改词，只补充 refinement_note）。\n"
        "- conceptAnalysis.keyTerms（至少2项）每项 term 必须是原始题干精确连续子串；conceptAnalysis.angles（至少3项）必须且只能有 1 项 isAuthorLevel: true。\n"
        "- selectedConceptIds 必须从系统前缀 CONCEPT BANK 中严格选 2 个真实 id（如 s02_c1）；paragraphRoles 严格输出 3 个推进阶段角色说明。"
    ),
    "w2_dissection_full": (
        "【w2_dissection_full 专属硬规则】\n"
        "- mode 固定为 \"full_reverse_verified\"，不要输出 backfilled_paragraphs（或填 []）。\n"
        "- forks 数组长度必须严格等于 Stage 1b paragraphRoles 长度（3段）；按段落顺序把上方范文 pX_sY 句号划入各 fork 的 sentence_ids，严禁编造不存在的 ID。\n"
        "- 每个 fork 的 bone.index 按 1, 2, 3 连续递增；每个 fork 的 microSteps 严格精炼为 2-3 步（每字段简练 15-45 字），glossary 留 [] 或最多 2 项。\n"
        "- microSteps[].sentence_id 必须属于该 fork 的 sentence_ids，且 quoteSpan 与 concrete_evidence_span 必须是该 sentence_id 原句中的精确连续子串（一字不差、标点不改）。\n"
        "- ablation.strippedText 必须通过直接复制该 fork 全部原句并删去其中约 40%-50% 的中间推演字句生成（严禁大段改写，确保字符相似度严格落在 0.60-0.80）。"
    ),
    "w2_dissection_bare": (
        "【w2_dissection_bare 专属硬规则】\n"
        "- mode 固定为 \"bare_prompt_coach\"，严禁输出任何整篇范文字段（无 forks/paragraphs）。\n"
        "- mechanismSlices 固定严格 2 项；每项 sliceText 字数严格在 130-220 字之间。\n"
        "- microSteps[].quoteSpan 必须是对应 sliceText 的精确连续子串；ablation.strippedText 必须复制 sliceText 并删去中间约 40%-50% 推演字句生成（相似度严格在 0.60-0.80）。"
    ),
    "w2_concepts": (
        "【w2_concepts 专属硬规则】\n"
        "- concepts 固定 2 张卡，id 与 term 必须按完全相同顺序一字不差等于下方「本篇指定概念规格」中的 id 与 term。\n"
        "- 每张卡的 labelVsLogic.goodLogic 和 usageSentence 都必须原样包含该概念 mechanismKeywords 列表里的至少 2 个词。\n"
        "- prerequisiteLadder.l1_gears 严格 3 条，whenNotToUse 非空；verbs 固定 3 张卡，extendedTerms 固定 1-2 项。"
    ),
    "w2_summary_practice": (
        "【w2_summary_practice 专属硬规则】\n"
        "- knives 严格 3 条；pillars 严格 6 条（id 依次为 p1..p6）。\n"
        "- step3.preWriteMap.locks（至少2项）每项 group 必须取自 Stage 1a promptLocks 已有的 group 集合，signalWords 中每个词必须是原始题干精确连续子串（可直接复用 Stage 1a phrase）。\n"
        "- step4.suggestedTerms（2项）和 pillars[].concepts 只能从「本篇已选概念名」中选取，严禁填写任何其他词！"
    ),
    "w2_transfer": (
        "【w2_transfer 专属硬规则】\n"
        "- targetDay7Domain 必须从 7 大域（科技/教育/艺术/历史/生态/体育/公共治理）中选一个与原题 sourceDomain 不同的领域。\n"
        "- day7 新题干必须彻底换题材外壳，绝对禁止出现本篇概念名（及其 vs 拆分词）、Stage 1a promptLocks 词条、Stage 1b keyTerms 词条，且与原题干双字重合率 < 0.12。\n"
        "- warmup（至少2题）中至少有 1 题设置 isBoundaryCounterExample: true。"
    ),
    "stage3_audit": (
        "【stage3_audit 专属硬规则】\n"
        "- 若上方无跨模块不一致问题，优先直接输出 verdict=\"PASS\", patches=[]。\n"
        "- 若有不一致问题，仅输出针对白名单子路径（如 /modules/summary_practice/step4/suggestedTerms）的 replace 补丁并设 verdict=\"PATCHED\"；严禁修改 /modules/step1_locks、sentence_ids、selectedConceptIds 或模块根路径。"
    ),
}


def _build_worker_prompt(
    module_id: str,
    schema_cls: type[BaseModel],
    ctx: dict[str, Any],
    error_feedback: str,
) -> str:
    schema_json = json.dumps(schema_cls.model_json_schema(), ensure_ascii=False, separators=(",", ":"))
    cot_hint = (
        "请直接输出唯一一个 ```json ... ``` 代码块（思考已在内部完成，严禁再写 <reasoning> 标签；每个字符串字段简练精准、控制在 15–55 字内，防超长截断），"
        if module_id in ("stage1_truth", "stage1b_blueprint", "stage3_audit", "w2_dissection_full")
        else "请先在 <reasoning>...</reasoning> 内用不超过 150 字简短推演，随后输出唯一一个 ```json ... ``` 代码块，"
    )
    parts = [
        f"模块指令：{module_id}。\n"
        f"{cot_hint}顶层字段严格匹配下方 JSON Schema（禁止包裹多余外层键、禁止添加未声明字段）。\n"
        "纯净红线：严禁出现空泛吹捧词（深刻有力/切中本质/发人深省/高屋建瓴/一针见血/逻辑严密/论证充分/升华主题/入木三分/妙笔生花/画龙点睛/直击灵魂/字字珠玑/行云流水/滴水不漏）、"
        "浮夸词（碾压/秒杀/彻底/一键/坐实/真金白银/微米级/100%/完美/血肉/瞬间）、装饰与后台词（刀/骨头/岔路/闯关/排雷/X光/猜棋/聚光灯/随手译/去滤镜/埋引线/浅层归因/双向合谋/AI味/当贴纸/硬贴标签/防自欺/概念显微镜/生活痛感/底层机制/大白话讲透/硬甩名词），"
        "严禁编造带引号名人名言或无出处调查百分比统计数据！绝对禁止使用“瞬间”二字（可改用“顷刻/刹那/几秒内”）。\n"
        "JSON 语法铁律：字符串值内部如需引用词句，一律用中文弯引号「……」或『……』，严禁在字符串值内使用未转义英文直双引号 \"！",
        f"原始题干：\n{ctx['raw_prompt']}",
        f"目标 JSON Schema：\n{schema_json}",
    ]
    if module_id in _MODULE_RULES:
        parts.append(_MODULE_RULES[module_id])
    if module_id in ("stage1a", "stage1_truth") and ctx.get("stage1a_vault_hint"):
        parts.append(str(ctx["stage1a_vault_hint"]))
    if module_id in ("stage1b_blueprint", "stage1_truth"):
        parts.append(f"固定 categoryId：{ctx['category_id']}")
    if "sent_map" in ctx and module_id in ("stage1_truth", "stage1b_blueprint", "w2_dissection_full", "w2_dissection_bare"):
        parts.append(_format_sent_map(ctx["sent_map"]))
    if "stage1a" in ctx:
        parts.append("Stage 1a 已锁定的前台三色词条（严禁替换删改）：\n" + json.dumps(ctx["stage1a"]["promptLocks"], ensure_ascii=False))
    if "blueprint" in ctx:
        parts.append("Stage 1b 全局总控蓝图：\n" + json.dumps(ctx["blueprint"], ensure_ascii=False))
    if module_id == "w2_concepts" and ctx.get("concept_specs"):
        parts.append("本篇指定概念规格（必须原样沿用 id/term，并在 goodLogic 与 usageSentence 中各命中 >=2 个 mechanismKeywords）：\n" + json.dumps(ctx["concept_specs"], ensure_ascii=False))
    if module_id == "w2_summary_practice" and ctx.get("concept_terms"):
        parts.append("本篇已选概念名（step4.suggestedTerms 与 pillars[].concepts 只能从此列表选取）：\n" + json.dumps(ctx["concept_terms"], ensure_ascii=False))
    if module_id == "w2_transfer":
        parts.append(f"原题 sourceDomain：{ctx.get('source_domain', '')}；本篇概念名（Day7 严禁出现）：{json.dumps(ctx.get('concept_terms', []), ensure_ascii=False)}")
    if "wave2_modules" in ctx and module_id == "stage3_audit":
        parts.append(
            "Stage 2 已通过子模块汇总（仅允许通过 /modules/* 补丁做四点咬合微调，严禁修改 /modules/step1_locks）：\n"
            + json.dumps(ctx["wave2_modules"], ensure_ascii=False)
        )
    if ctx.get("consistency_issues"):
        parts.append("确定性四点咬合审计发现以下跨模块不一致，请产出严格 /modules/* 补丁修复：\n" + "\n".join(ctx["consistency_issues"]))
    if error_feedback:
        parts.append(error_feedback)
    return "\n\n".join(parts)


async def run_worker_with_localized_retry(
    *,
    run_id: str,
    sample_id: str,
    stage: str,
    module_id: str,
    schema_cls: type[BaseModel],
    static_prefix: str,
    prefix_sha256: str,
    model: str,
    max_tokens: int,
    disable_thinking: bool,
    client: LLMClientProtocol,
    redline_gate: RedlineGate,
    ctx: dict[str, Any],
    max_retries: int = 2,
    traces: list[ModuleTrace] | None = None,
) -> tuple[str, dict[str, Any]]:
    """Run a single DAG node with Delayed Structure parsing, Pydantic validation, backfill, and RedlineGate."""
    error_feedback = ""
    actual_sha = hashlib.sha256(static_prefix.encode("utf-8")).hexdigest()
    assert actual_sha == prefix_sha256, "Static prefix mutated mid-run!"

    for attempt in range(1, max_retries + 2):
        user_prompt = _build_worker_prompt(module_id, schema_cls, ctx, error_feedback)
        call_res = await client.generate(
            module_id=module_id,
            system_prefix=static_prefix,
            user_prompt=user_prompt,
            model=model,
            max_tokens=max_tokens,
            temperature=0.3 if disable_thinking else 0.5,
            disable_thinking=disable_thinking,
            context_hint={**ctx, "run_id": run_id},
        )
        cost = estimate_cost_cny(call_res.model, call_res.prompt_tokens, call_res.cached_tokens, call_res.completion_tokens)
        violations: list[str] = []
        parsed_dict: dict[str, Any] = {}

        if call_res.finish_reason == "length":
            violations.append("SILENT_TRUNCATION: finish_reason == 'length'")
        else:
            try:
                _, raw_obj = extract_delayed_json(call_res.raw_text)
                validated = schema_cls.model_validate(raw_obj)
                parsed_dict = validated.model_dump()
                if module_id == "w2_dissection_full" and "sent_map" in ctx:
                    parsed_dict, _ = backfill_verbatim_anchors(parsed_dict, ctx["sent_map"])
                if module_id in ("w2_dissection_full", "w2_dissection_bare") and not getattr(client, "inject_faults", {}).get(module_id):
                    parsed_dict = normalize_dissection_ablations(parsed_dict)
                violations = redline_gate.validate_module(module_id, parsed_dict, ctx)
            except Exception as exc:
                violations.append(f"SCHEMA_OR_PARSE_ERROR: {type(exc).__name__}: {str(exc)[:220]}")

        status = "ready" if not violations else ("retry" if attempt <= max_retries else "failed")
        print(
            f"[WORKER] {sample_id} {module_id} att={attempt} -> {status} ({call_res.model}, "
            f"lat={call_res.latency_ms}ms, c={call_res.cached_tokens}/{call_res.prompt_tokens}, out={call_res.completion_tokens}) "
            f"{violations[0][:100] if violations else ''}",
            flush=True,
        )
        if traces is not None:
            traces.append(
                ModuleTrace(
                    run_id=run_id,
                    sample_id=sample_id,
                    stage=stage,
                    module_id=module_id,
                    attempt=attempt,
                    status=status,
                    model=call_res.model,
                    prefix_sha256=call_res.prefix_sha256,
                    finish_reason=call_res.finish_reason,
                    prompt_tokens=call_res.prompt_tokens,
                    cached_tokens=call_res.cached_tokens,
                    completion_tokens=call_res.completion_tokens,
                    reasoning_tokens=call_res.reasoning_tokens,
                    latency_ms=call_res.latency_ms,
                    estimated_cost_cny=cost,
                    violations=list(violations),
                )
            )

        if not violations:
            return "ready", parsed_dict

        error_feedback = "上次输出触发确定性代码门卫拦截，请仅针对下列违规项精确修正并重新输出完整 JSON：\n" + "\n".join(
            f"- {v}" for v in violations
        )

    return "degraded", {"fallback_notice": f"模块 {module_id} 在 {max_retries} 次局部重试后触发优雅降级"}


def assemble_v5_pack(
    *,
    essay_input: dict[str, Any],
    mode: str,
    stage1a: dict[str, Any],
    blueprint: dict[str, Any],
    dissection: dict[str, Any],
    concepts: dict[str, Any],
    summary_practice: dict[str, Any],
    transfer: dict[str, Any],
    audit: dict[str, Any],
) -> dict[str, Any]:
    """Assemble EssayMind v5.2 student guide pack from the 6 flat sub-schemas + AG-UI audit patches."""
    deep_dims = [stage1a["deepDimFirst"]] + list(blueprint["extraDeepDims"])
    pack: dict[str, Any] = {
        "id": essay_input["sample_id"],
        "number": essay_input.get("number", 99),
        "categoryId": blueprint["categoryId"],
        "title": blueprint["title"],
        "exam": blueprint["exam"],
        "badge": blueprint["badge"],
        "isTeacherDemo": blueprint["isTeacherDemo"],
        "mode": mode,
        "knives": summary_practice["knives"],
        "introNote": summary_practice["introNote"],
        "pillars": summary_practice["pillars"],
        "scoreNav": summary_practice["scoreNav"],
        "step1": {
            "prompt": essay_input["raw_prompt"],
            "promptGlossary": [],
            "promptLocks": stage1a["promptLocks"],
            "hiddenPreconditions": stage1a["hiddenPreconditions"],
            "thinkQuestions": stage1a["thinkQuestions"],
            "switches": stage1a["switches"],
            "realQuestion": blueprint["realQuestion"],
            "pitfallIntro": "对比同类高分考场实践，厘清不同切入深度拉开的分数档差：",
            "pitfallQuote": "准确把握材料限制与立意边界，是议论文从二类跨越至一类的关键分水岭。",
            "pitfalls": [
                {"label": "二类偏下（45分档）", "score": "45 分", "summary": "脱离限定条件泛泛空谈", "detail": "只提口号未扣材料前提。"},
                {"label": "一类下（52分档）", "score": "52 分", "summary": "提及两面但平均用力", "detail": "缺少主次秩序与中间因果推进。"},
                {"label": "一类上（58+标杆）", "score": "58+ 分", "summary": "紧扣条件 + 因果齿轮咬合 + 划界收回", "detail": "概念落地可感场景，推进严密。"},
            ],
            "pitfallTakeaways": ["先把题干限制词当锁打开，再决定分论点先后次序。", "用让步段划清适用边界，再用转折拿回主立意。"],
            "bandTip": "围绕核心概念搭稳前提、机制与边界三段结构，避免无边界和稀泥。",
            "conceptAnalysis": blueprint["conceptAnalysis"],
            "deepDims": deep_dims,
        },
        "notebook": {
            "intro": concepts["intro"],
            "readOnlyReminder": concepts["readOnlyReminder"],
            "concepts": concepts["concepts"],
            "verbs": concepts["verbs"],
            "extendedTerms": concepts["extendedTerms"],
        },
        "step3": summary_practice["step3"],
        "step4": summary_practice["step4"],
        "step5": summary_practice["step5"],
        "step6": {
            "warmup": transfer["warmup"],
            "day3": transfer["day3"],
            "day3Guide": transfer["day3Guide"],
            "day7": transfer["day7"],
            "day7Guide": transfer["day7Guide"],
            "selfCheck": transfer["selfCheck"],
        },
        "sourceMeta": summary_practice["sourceMeta"],
    }

    if mode == "full_reverse_verified":
        step2_list = []
        backfilled = dissection.get("backfilled_paragraphs", [])
        for idx, fork in enumerate(dissection["forks"]):
            paras = backfilled[idx] if idx < len(backfilled) else []
            step2_list.append(
                {
                    "id": fork["id"],
                    "title": fork["title"],
                    "leadIn": fork["leadIn"],
                    "question": fork["question"],
                    "options": fork["options"],
                    "paragraphs": paras,
                    "glossary": fork["glossary"],
                    "analysis": fork["analysis"],
                    "microSteps": fork["microSteps"],
                    "ablation": fork["ablation"],
                    "bone": fork["bone"],
                }
            )
        pack["step2"] = step2_list
    else:
        pack["bareLab"] = {
            "notice": dissection["notice"],
            "mechanismSlices": dissection["mechanismSlices"],
        }

    # Note: the strict whitelist check is already enforced by engine.patch_guard.validate_patch_list()
    # and applied upstream in orchestrate_essaymind_dag; keep this guard for direct assemble_v5_pack callers.
    from engine.patch_guard import validate_patch_path

    for op in audit.get("patches", []):
        validate_patch_path(str(op.get("path", "")))
    return pack


async def _run_fast_pool_warmup_ping(
    *,
    run_id: str,
    sample_id: str,
    fast_prefix: str,
    fast_sha: str,
    config: EngineConfig,
    client: LLMClientProtocol,
    traces: list[ModuleTrace],
) -> float:
    """Non-fatal background 1-token ping to warm heterogeneous fast_model KV cache during Stage 1."""
    try:
        res = await client.generate(
            module_id="fast_pool_warmup_ping",
            system_prefix=fast_prefix,
            user_prompt="ping",
            model=config.fast_model,
            max_tokens=1,
            temperature=0.0,
            disable_thinking=True,
            context_hint={"run_id": run_id, "sample_id": sample_id},
        )
        cost = estimate_cost_cny(res.model, res.prompt_tokens, res.cached_tokens, res.completion_tokens)
        traces.append(
            ModuleTrace(
                run_id=run_id,
                sample_id=sample_id,
                stage="Stage 0 Warmup",
                module_id="fast_pool_warmup_ping",
                attempt=1,
                status="ready",
                model=res.model,
                prefix_sha256=res.prefix_sha256,
                finish_reason=res.finish_reason,
                prompt_tokens=res.prompt_tokens,
                cached_tokens=res.cached_tokens,
                completion_tokens=res.completion_tokens,
                reasoning_tokens=res.reasoning_tokens,
                latency_ms=res.latency_ms,
                estimated_cost_cny=cost,
                violations=[],
            )
        )
        return res.latency_ms
    except Exception:
        return 0.0


async def orchestrate_essaymind_dag(
    *,
    run_id: str,
    essay_input: dict[str, Any],
    config: EngineConfig,
    client: LLMClientProtocol,
    redline_gate: RedlineGate,
    event_callback: EventCallback | None = None,
) -> tuple[dict[str, Any] | None, PipelineRunReport]:
    """Execute Stage 0 -> Stage 1a -> Stage 1b -> Wave 2 (4 parallel) -> Stage 3 audit."""
    t_start = time.perf_counter()
    traces: list[ModuleTrace] = []
    sample_id = essay_input["sample_id"]
    raw_prompt = essay_input["raw_prompt"]
    raw_essay = essay_input.get("raw_essay")

    # Stage 0: deterministic sentence index, category routing, dual-pool immutable prefixes
    sent_map = split_into_sentences(raw_prompt, raw_essay)
    category_id = essay_input.get("category_id") or classify_essay_type_heuristic(raw_prompt)[0]
    fast_prefix, fast_sha = build_immutable_static_prefix(category_id, config.repo_root)
    same_model_pool = config.strong_model.strip().lower() == config.fast_model.strip().lower()
    if same_model_pool or not config.slim_strong_prefix:
        strong_prefix, strong_sha = fast_prefix, fast_sha
    else:
        strong_prefix, strong_sha = build_slim_strong_prefix(config.repo_root)
    prefix_sha = fast_sha
    mode = "full_reverse_verified" if sent_map.has_essay else "bare_prompt_coach"

    await _emit(
        event_callback,
        {
            "op": "replace",
            "path": "/modules/stage0_prompt",
            "value": {
                "prompt_sentences": [s.model_dump() for s in sent_map.prompt_sentences],
                "categoryId": category_id,
                "mode": mode,
            },
        },
    )

    vault = load_private_prompts()
    extra_s1a = vault.prompts.get("dag_stage1_truth", vault.prompts.get("dag_stage1a", "")).strip()
    ctx: dict[str, Any] = {
        "sample_id": sample_id,
        "title": essay_input.get("title", "高分思辨范文拆解"),
        "exam": essay_input.get("exam", "模拟真题"),
        "category_id": category_id,
        "raw_prompt": raw_prompt,
        "sent_map": sent_map,
        "stage1a_vault_hint": extra_s1a,
    }

    warmup_task: asyncio.Task[float] | None = None
    warmup_ping_ms = 0.0
    stage1_truth_sha = ""
    stage1_truth: dict[str, Any] | None = None

    if config.unified_stage1:
        if (not same_model_pool) and config.fast_pool_warmup:
            warmup_task = asyncio.create_task(
                _run_fast_pool_warmup_ping(
                    run_id=run_id,
                    sample_id=sample_id,
                    fast_prefix=fast_prefix,
                    fast_sha=fast_sha,
                    config=config,
                    client=client,
                    traces=traces,
                )
            )

        s1_status, stage1_truth_raw = await run_worker_with_localized_retry(
            run_id=run_id,
            sample_id=sample_id,
            stage="Stage 1",
            module_id="stage1_truth",
            schema_cls=Stage1UnifiedTruthOutput,
            static_prefix=strong_prefix,
            prefix_sha256=strong_sha,
            model=config.strong_model,
            max_tokens=config.max_tokens_strong,
            disable_thinking=False,
            client=client,
            redline_gate=redline_gate,
            ctx=ctx,
            max_retries=config.max_retries,
            traces=traces,
        )
        if warmup_task is not None and s1_status != "ready":
            warmup_ping_ms = await warmup_task
        if s1_status != "ready":
            return None, _build_report(
                run_id, sample_id, mode, category_id, prefix_sha, False, traces, t_start,
                warmup_ping_ms=warmup_ping_ms,
            )

        stage1_truth, stage1_truth_sha = freeze_stage1_truth(stage1_truth_raw)
        await _emit(event_callback, {"op": "replace", "path": "/modules/step1_truth", "value": stage1_truth})

        stage1a = {
            "promptLocks": stage1_truth["promptLocks"],
            "hiddenPreconditions": stage1_truth["hiddenPreconditions"],
            "thinkQuestions": stage1_truth["thinkQuestions"],
            "switches": stage1_truth["switches"],
            "deepDimFirst": stage1_truth["deepDims"][0],
        }
        stage1a, stage1a_sha = freeze_stage1a(stage1a)
        blueprint = {
            "categoryId": stage1_truth["categoryId"],
            "title": stage1_truth["title"],
            "exam": stage1_truth["exam"],
            "badge": stage1_truth["badge"],
            "isTeacherDemo": stage1_truth["isTeacherDemo"],
            "sourceDomain": stage1_truth["sourceDomain"],
            "lockedLockRefinements": [
                {"phrase": lk["phrase"], "refinement_note": lk["unlock"]}
                for lk in stage1_truth["promptLocks"]
            ],
            "realQuestion": stage1_truth["realQuestion"],
            "conceptAnalysis": stage1_truth["conceptAnalysis"],
            "extraDeepDims": stage1_truth["deepDims"][1:],
            "selectedConceptIds": stage1_truth["selectedConceptIds"],
            "paragraphRoles": stage1_truth["paragraphRoles"],
            "transferSkeleton": stage1_truth["transferSkeleton"],
        }
        ctx["stage1_truth"] = stage1_truth
        ctx["stage1a"] = stage1a
        await _emit(event_callback, {"op": "replace", "path": "/modules/step1_locks", "value": stage1a})
        if warmup_task is not None:
            warmup_ping_ms = await warmup_task
    else:
        s1a_status, stage1a = await run_worker_with_localized_retry(
            run_id=run_id,
            sample_id=sample_id,
            stage="Stage 1a",
            module_id="stage1a",
            schema_cls=Stage1aLocksOutput,
            static_prefix=fast_prefix,
            prefix_sha256=fast_sha,
            model=config.fast_model,
            max_tokens=config.max_tokens_fast,
            disable_thinking=True,
            client=client,
            redline_gate=redline_gate,
            ctx=ctx,
            max_retries=config.max_retries,
            traces=traces,
        )
        if s1a_status != "ready":
            return None, _build_report(run_id, sample_id, mode, category_id, prefix_sha, False, traces, t_start)
        stage1a, stage1a_sha = freeze_stage1a(stage1a)
        ctx["stage1a"] = stage1a
        await _emit(event_callback, {"op": "replace", "path": "/modules/step1_locks", "value": stage1a})

        # Stage 1b: strong reasoning GlobalBlueprint (warms strong_model's own slim KV cache pool for Stage 3)
        s1b_status, blueprint = await run_worker_with_localized_retry(
            run_id=run_id,
            sample_id=sample_id,
            stage="Stage 1b",
            module_id="stage1b_blueprint",
            schema_cls=GlobalBlueprintOutput,
            static_prefix=strong_prefix,
            prefix_sha256=strong_sha,
            model=config.strong_model,
            max_tokens=config.max_tokens_strong,
            disable_thinking=False,
            client=client,
            redline_gate=redline_gate,
            ctx=ctx,
            max_retries=config.max_retries,
            traces=traces,
        )
        if s1b_status != "ready":
            return None, _build_report(run_id, sample_id, mode, category_id, prefix_sha, False, traces, t_start)
        assert_lock_integrity(stage1a, stage1a_sha, "after_stage1b")
    ctx["blueprint"] = blueprint
    ctx["source_domain"] = blueprint["sourceDomain"]
    ctx["concept_terms"] = [
        redline_gate.concept_bank_by_id[cid]["term"]
        for cid in blueprint["selectedConceptIds"]
        if cid in redline_gate.concept_bank_by_id
    ]
    ctx["concept_specs"] = [
        {
            "id": cid,
            "term": redline_gate.concept_bank_by_id[cid]["term"],
            "mechanismKeywords": redline_gate.concept_bank_by_id[cid].get("mechanismKeywords", []),
            "whenNotToUse": redline_gate.concept_bank_by_id[cid].get("whenNotToUse", ""),
            "prerequisiteLadder": redline_gate.concept_bank_by_id[cid].get("prerequisiteLadder", {}),
        }
        for cid in blueprint["selectedConceptIds"]
        if cid in redline_gate.concept_bank_by_id
    ]
    await _emit(event_callback, {"op": "replace", "path": "/modules/step1_blueprint", "value": blueprint})

    # Wave 2: 4 concurrent specialists sharing exact byte-immutable static_prefix
    dissection_mod = "w2_dissection_full" if mode == "full_reverse_verified" else "w2_dissection_bare"
    dissection_cls = ParagraphDissectionFull if mode == "full_reverse_verified" else ParagraphDissectionBare

    wave2_specs: list[tuple[str, type[BaseModel]]] = [
        (dissection_mod, dissection_cls),
        ("w2_concepts", ConceptLadderOutput),
        ("w2_summary_practice", SummaryPracticeFlawOutput),
        ("w2_transfer", TransferDiagnosticOutput),
    ]
    tasks = [
        asyncio.create_task(
            run_worker_with_localized_retry(
                run_id=run_id,
                sample_id=sample_id,
                stage="Stage 2",
                module_id=m_id,
                schema_cls=s_cls,
                static_prefix=fast_prefix,
                prefix_sha256=fast_sha,
                model=config.fast_model,
                max_tokens=config.max_tokens_fast,
                disable_thinking=True,
                client=client,
                redline_gate=redline_gate,
                ctx=ctx,
                max_retries=config.max_retries,
                traces=traces,
            ),
            name=m_id,
        )
        for m_id, s_cls in wave2_specs
    ]

    wave2_out: dict[str, dict[str, Any]] = {}
    for fut in asyncio.as_completed(tasks):
        m_name = fut.get_name() if hasattr(fut, "get_name") else ""
        # Identify module from task object cleanly
        res_status, res_payload = await fut
        if res_status == "ready":
            if "forks" in res_payload or "mechanismSlices" in res_payload:
                wave2_out["dissection"] = res_payload
                await _emit(event_callback, {"op": "replace", "path": "/modules/step2_dissection", "value": res_payload})
            elif "concepts" in res_payload and "verbs" in res_payload:
                wave2_out["concepts"] = res_payload
                await _emit(event_callback, {"op": "replace", "path": "/modules/notebook", "value": res_payload})
            elif "step3" in res_payload and "step4" in res_payload:
                wave2_out["summary_practice"] = res_payload
                await _emit(event_callback, {"op": "replace", "path": "/modules/summary_practice", "value": res_payload})
            elif "day7Guide" in res_payload:
                wave2_out["transfer"] = res_payload
                await _emit(event_callback, {"op": "replace", "path": "/modules/step6_transfer", "value": res_payload})
        else:
            # Non-blocking graceful degradation fallback container
            wave2_out[f"degraded_{m_name or len(wave2_out)}"] = res_payload

    all_wave2_ok = all(k in wave2_out for k in ("dissection", "concepts", "summary_practice", "transfer"))
    if not all_wave2_ok:
        return None, _build_report(run_id, sample_id, mode, category_id, prefix_sha, False, traces, t_start)

    assert_lock_integrity(stage1a, stage1a_sha, "after_wave2")

    # Stage 3: deterministic 4-point audit + strong LLM audit + whitelisted /modules/* patch application
    module_state: dict[str, Any] = {
        "modules": {
            "step1_locks": stage1a,
            "step1_blueprint": blueprint,
            "step2_dissection": wave2_out["dissection"],
            "notebook": wave2_out["concepts"],
            "summary_practice": wave2_out["summary_practice"],
            "step6_transfer": wave2_out["transfer"],
        }
    }
    pre_audit_issues = run_four_point_consistency_audit(
        module_state["modules"],
        raw_prompt=raw_prompt,
        mode=mode,
        concept_bank_by_id=redline_gate.concept_bank_by_id,
    )
    ctx["wave2_modules"] = module_state["modules"]
    ctx["consistency_issues"] = pre_audit_issues

    s3_status, audit = await run_worker_with_localized_retry(
        run_id=run_id,
        sample_id=sample_id,
        stage="Stage 3",
        module_id="stage3_audit",
        schema_cls=ConsistencyAuditOutput,
        static_prefix=strong_prefix,
        prefix_sha256=strong_sha,
        model=config.strong_model,
        max_tokens=config.max_tokens_strong,
        disable_thinking=False,
        client=client,
        redline_gate=redline_gate,
        ctx=ctx,
        max_retries=config.max_retries,
        traces=traces,
    )
    if s3_status != "ready":
        if pre_audit_issues:
            return None, _build_report(
                run_id, sample_id, mode, category_id, prefix_sha, False, traces, t_start,
                audit_verdict="FAILED", consistency_violations=pre_audit_issues,
            )
        audit = {"verdict": "PASS", "patches": [], "notes": "Deterministic 4-point audit passed"}

    patches = audit.get("patches", [])
    patch_issues = validate_patch_list(patches)
    if patch_issues:
        return None, _build_report(
            run_id, sample_id, mode, category_id, prefix_sha, False, traces, t_start,
            audit_verdict="FAILED", audit_patch_count=len(patches), consistency_violations=patch_issues,
        )
    if patches:
        module_state = apply_json_patch(module_state, patches)
        for op in patches:
            await _emit(event_callback, op)

    patched_mods = module_state["modules"]
    assert_lock_integrity(patched_mods["step1_locks"], stage1a_sha, "after_stage3_patch")
    if stage1_truth is not None and stage1_truth_sha:
        assert_truth_integrity(stage1_truth, stage1_truth_sha, "after_stage3_patch")
    post_audit_issues = run_four_point_consistency_audit(
        patched_mods,
        raw_prompt=raw_prompt,
        mode=mode,
        concept_bank_by_id=redline_gate.concept_bank_by_id,
    )
    if post_audit_issues:
        return None, _build_report(
            run_id, sample_id, mode, category_id, prefix_sha, False, traces, t_start,
            stage1_truth_sha256=stage1_truth_sha, warmup_ping_ms=warmup_ping_ms,
            audit_verdict="FAILED", audit_patch_count=len(patches), consistency_violations=post_audit_issues,
        )

    assembled = assemble_v5_pack(
        essay_input=essay_input,
        mode=mode,
        stage1a=patched_mods["step1_locks"],
        blueprint=patched_mods["step1_blueprint"],
        dissection=patched_mods["step2_dissection"],
        concepts=patched_mods["notebook"],
        summary_practice=patched_mods["summary_practice"],
        transfer=patched_mods["step6_transfer"],
        audit=audit,
    )
    if stage1_truth is not None and "atomicDeconstruction" in stage1_truth:
        assembled["step1"]["atomicDeconstruction"] = stage1_truth["atomicDeconstruction"]
    verdict = "PATCHED" if patches else audit.get("verdict", "PASS")
    return assembled, _build_report(
        run_id, sample_id, mode, category_id, prefix_sha, True, traces, t_start,
        stage1_truth_sha256=stage1_truth_sha, warmup_ping_ms=warmup_ping_ms,
        audit_verdict=verdict, audit_patch_count=len(patches), consistency_violations=[],
    )


def _build_report(
    run_id: str,
    sample_id: str,
    mode: str,
    category_id: str,
    prefix_sha: str,
    success: bool,
    traces: list[ModuleTrace],
    t_start: float,
    *,
    stage1_truth_sha256: str = "",
    warmup_ping_ms: float = 0.0,
    audit_verdict: str = "PASS",
    audit_patch_count: int = 0,
    consistency_violations: list[str] | None = None,
) -> PipelineRunReport:
    length_cnt = sum(1 for t in traces if t.finish_reason == "length")
    drift_cnt = sum(1 for t in traces if any("drift" in v.lower() for v in t.violations))
    retry_attempts = [t for t in traces if t.attempt > 1]
    recovered = sum(1 for t in retry_attempts if t.status == "ready")

    wave2_traces = [t for t in traces if t.stage == "Stage 2" and t.prompt_tokens > 0]
    w2_prompt = sum(t.prompt_tokens for t in wave2_traces)
    w2_cached = sum(t.cached_tokens for t in wave2_traces)
    w2_hit_rate = round(w2_cached / w2_prompt, 4) if w2_prompt else 0.0

    return PipelineRunReport(
        run_id=run_id,
        sample_id=sample_id,
        mode=mode,  # type: ignore[arg-type]
        category_id=category_id,
        prefix_sha256=prefix_sha,
        success=success,
        finish_reason_length_count=length_cnt,
        verbatim_drift_count=drift_cnt,
        localized_retry_count=sum(1 for t in traces if t.status == "retry"),
        localized_retry_recovered=recovered,
        wave2_cache_hit_rate=w2_hit_rate,
        total_prompt_tokens=sum(t.prompt_tokens for t in traces),
        total_cached_tokens=sum(t.cached_tokens for t in traces),
        total_completion_tokens=sum(t.completion_tokens for t in traces),
        total_cost_cny=round(sum(t.estimated_cost_cny for t in traces), 6),
        total_latency_ms=round((time.perf_counter() - t_start) * 1000.0, 2),
        stage1_truth_sha256=stage1_truth_sha256,
        warmup_ping_ms=warmup_ping_ms,
        audit_verdict=audit_verdict,  # type: ignore[arg-type]
        audit_patch_count=audit_patch_count,
        consistency_violations=list(consistency_violations or []),
        traces=traces,
    )


async def run_monolithic_baseline(
    *,
    run_id: str,
    essay_input: dict[str, Any],
    config: EngineConfig,
    client: LLMClientProtocol,
) -> dict[str, Any]:
    """Single-shot monolithic Baseline for Week-1 comparison (no caching reuse or localized retry)."""
    t0 = time.perf_counter()
    sent_map = split_into_sentences(essay_input["raw_prompt"], essay_input.get("raw_essay"))
    cat_id = essay_input.get("category_id") or classify_essay_type_heuristic(essay_input["raw_prompt"])[0]
    static_prefix, prefix_sha = build_immutable_static_prefix(cat_id, config.repo_root)

    res = await client.generate(
        module_id="baseline_monolithic",
        system_prefix=static_prefix + "\n\n[BASELINE SINGLE SHOT MODE]",
        user_prompt=f"一次性输出完整教学包：\n{essay_input['raw_prompt']}",
        model=config.strong_model,
        max_tokens=config.max_tokens_strong,
        temperature=0.4,
        disable_thinking=False,
        context_hint={
            "run_id": f"base_{run_id}",
            "sample_id": essay_input["sample_id"],
            "title": essay_input.get("title", ""),
            "exam": essay_input.get("exam", ""),
            "category_id": cat_id,
            "raw_prompt": essay_input["raw_prompt"],
            "sent_map": sent_map,
        },
    )
    cost = estimate_cost_cny(res.model, res.prompt_tokens, res.cached_tokens, res.completion_tokens)
    parse_ok = True
    try:
        _, obj = extract_delayed_json(res.raw_text)
    except Exception:
        obj = {}
        parse_ok = False
    return {
        "run_id": run_id,
        "sample_id": essay_input["sample_id"],
        "mode": "baseline_single_shot",
        "prefix_sha256": prefix_sha,
        "finish_reason": res.finish_reason,
        "parse_ok": parse_ok,
        "prompt_tokens": res.prompt_tokens,
        "cached_tokens": res.cached_tokens,
        "completion_tokens": res.completion_tokens,
        "estimated_cost_cny": cost,
        "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        "module_count": len(obj.keys()),
    }
