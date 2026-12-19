"""Async LLM client adapters: OpenAICompatibleClient and deterministic MockDeterministicClient."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from openai import AsyncOpenAI

from engine.schemas import SentenceMap


@dataclass
class LLMCallResult:
    raw_text: str
    finish_reason: str
    prompt_tokens: int
    cached_tokens: int
    completion_tokens: int
    reasoning_tokens: int
    latency_ms: float
    model: str
    prefix_sha256: str


class LLMClientProtocol(Protocol):
    async def generate(
        self,
        *,
        module_id: str,
        system_prefix: str,
        user_prompt: str,
        model: str,
        max_tokens: int,
        temperature: float,
        disable_thinking: bool,
        context_hint: dict[str, Any] | None = None,
    ) -> LLMCallResult: ...


class OpenAICompatibleClient:
    """Thin async wrapper around OpenAI-compatible chat endpoints with cache telemetry extraction."""

    def __init__(self, base_url: str, api_key: str, max_concurrency: int | None = None):
        self._base_url = base_url
        self._client = AsyncOpenAI(base_url=base_url, api_key=api_key, timeout=125.0, max_retries=0)
        env_conc = os.environ.get("ESSAYMIND_MAX_CONCURRENCY", "").strip()
        if max_concurrency is not None:
            resolved_conc = max_concurrency
        elif env_conc.isdigit():
            resolved_conc = int(env_conc)
        elif "modelscope.cn" in base_url.lower():
            resolved_conc = 2
        elif "bigmodel.cn" in base_url.lower():
            resolved_conc = 1
        else:
            resolved_conc = 4
        self._sem = asyncio.Semaphore(max(1, resolved_conc))
        self._cooldown_until: dict[str, float] = {}

    async def generate(
        self,
        *,
        module_id: str,
        system_prefix: str,
        user_prompt: str,
        model: str,
        max_tokens: int,
        temperature: float,
        disable_thinking: bool,
        context_hint: dict[str, Any] | None = None,
    ) -> LLMCallResult:
        prefix_sha = hashlib.sha256(system_prefix.encode("utf-8")).hexdigest()
        is_ms = "modelscope.cn" in self._base_url.lower()
        schedule: list[tuple[str, int, tuple[float, ...]]] = [(model, 2, (1.5,))]
        if is_ms:
            ms_fbs = (
                [
                    ("Qwen/Qwen3.8-Flash-Next", 2, (1.5,)),
                    ("Qwen/Qwen3.8-27B", 1, ()),
                    ("Shanghai_AI_Laboratory/Intern-S2-Preview", 1, ()),
                ]
                if disable_thinking
                else [
                    ("Qwen/Qwen3.8-27B", 2, (1.5,)),
                    ("deepseek-ai/DeepSeek-V4-Pro-0813", 1, ()),
                    ("deepseek-ai/DeepSeek-V4.1-Flash-1017", 1, ()),
                    ("Qwen/Qwen3.8-Flash-Next", 1, ()),
                ]
            )
            for fb, att, bks in ms_fbs:
                if fb != model:
                    schedule.append((fb, att, bks))
        elif "glm" in model.lower():
            for fb in ("glm-4.5-flash", "glm-4-flash-250414", "glm-4-flash"):
                if fb != model:
                    schedule.append((fb, 2 if fb == "glm-4.5-flash" else 1, (1.5,)))

        last_exc: Exception | None = None
        for cand_model, max_attempts, backoffs in schedule:
            now_mono = time.monotonic()
            if self._cooldown_until.get(cand_model, 0.0) > now_mono:
                continue
            req_max_tokens = max_tokens
            if is_ms:
                if "qwen" in cand_model.lower() or "intern" in cand_model.lower():
                    req_max_tokens = min(max_tokens, 8192)
                else:
                    req_max_tokens = min(max_tokens, 12288)
            elif "glm-4.5" in cand_model.lower():
                req_max_tokens = min(max_tokens, 8192)
            elif "glm-4-flash" in cand_model.lower():
                req_max_tokens = min(max_tokens, 4096)

            for attempt in range(max_attempts):
                kwargs: dict[str, Any] = {
                    "model": cand_model,
                    "messages": [
                        {"role": "system", "content": system_prefix},
                        {"role": "user", "content": user_prompt},
                    ],
                    "max_tokens": req_max_tokens,
                    "temperature": temperature,
                }
                if disable_thinking:
                    if is_ms:
                        kwargs["extra_body"] = {"enable_thinking": False}
                    elif "glm-4.7" in cand_model.lower() or "glm-4.5" in cand_model.lower():
                        kwargs["extra_body"] = {"thinking": {"type": "disabled"}}

                try:
                    async with self._sem:
                        t0 = time.perf_counter()
                        resp = await self._client.chat.completions.create(**kwargs)
                    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                    choice = resp.choices[0]
                    raw_text = choice.message.content or ""
                    finish_reason = choice.finish_reason or "stop"

                    usage = resp.usage
                    prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
                    completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)

                    cached_tokens = 0
                    details = getattr(usage, "prompt_tokens_details", None)
                    if details is not None:
                        cached_tokens = int(getattr(details, "cached_tokens", 0) or 0)
                    if not cached_tokens:
                        cached_tokens = int(getattr(usage, "prompt_cache_hit_tokens", 0) or 0)

                    reasoning_tokens = 0
                    comp_details = getattr(usage, "completion_tokens_details", None)
                    if comp_details is not None:
                        reasoning_tokens = int(getattr(comp_details, "reasoning_tokens", 0) or 0)

                    return LLMCallResult(
                        raw_text=raw_text,
                        finish_reason=finish_reason,
                        prompt_tokens=prompt_tokens,
                        cached_tokens=cached_tokens,
                        completion_tokens=completion_tokens,
                        reasoning_tokens=reasoning_tokens,
                        latency_ms=latency_ms,
                        model=cand_model,
                        prefix_sha256=prefix_sha,
                    )
                except Exception as exc:
                    last_exc = exc
                    err_txt = str(exc)
                    err_low = err_txt.lower()
                    if (
                        "1305" in err_txt
                        or "访问量过大" in err_txt
                        or "no provider supported" in err_low
                        or "timed out" in err_low
                        or "timeout" in err_low
                        or isinstance(exc, TimeoutError)
                    ):
                        self._cooldown_until[cand_model] = time.monotonic() + 90.0
                        break
                    if attempt < len(backoffs):
                        await asyncio.sleep(backoffs[attempt])

        assert last_exc is not None
        raise last_exc


class MockDeterministicClient:
    """Zero-cost deterministic mock client grounded in real input sentences, bank concepts, and cache simulation."""

    def __init__(self, repo_root: Path, inject_faults: dict[str, str] | None = None):
        self.repo_root = repo_root
        self.inject_faults = dict(inject_faults or {})
        self._attempt_counts: dict[str, int] = {}
        self._warm_prefixes: set[tuple[str, str]] = set()
        bank = json.loads((repo_root / "data" / "concept_bank.json").read_text(encoding="utf-8"))
        self._concepts_by_cat: dict[str, list[dict]] = {}
        for c in bank["concepts"]:
            self._concepts_by_cat.setdefault(c["sourceCategory"], []).append(c)
        self._all_concepts = bank["concepts"]

    @staticmethod
    def _approx_tokens(text: str) -> int:
        return max(120, int(len(text) * 0.55))

    def _pick_locks(self, raw_prompt: str) -> list[dict]:
        clean = re.sub(r"\s+", " ", raw_prompt).strip()
        segments = [s.strip() for s in re.split(r"[，。；：\n]+", clean) if len(s.strip()) >= 4]
        candidates: list[str] = []
        occupied: list[tuple[int, int]] = []

        def _try_add(sub: str) -> bool:
            if not sub or sub not in raw_prompt:
                return False
            start = 0
            while True:
                pos = raw_prompt.find(sub, start)
                if pos == -1:
                    return False
                span = (pos, pos + len(sub))
                if all(span[1] <= os or span[0] >= oe for os, oe in occupied):
                    candidates.append(sub)
                    occupied.append(span)
                    return True
                start = pos + 1

        for seg in segments:
            sub = seg[:8] if len(seg) > 10 else seg
            _try_add(sub)
            if len(candidates) == 3:
                break
        if len(candidates) < 3:
            for ch_idx in range(0, max(1, len(raw_prompt) - 3)):
                sub = raw_prompt[ch_idx : ch_idx + 2].strip()
                if len(sub) == 2 and sub.isalnum():
                    _try_add(sub)
                if len(candidates) == 3:
                    break
        groups = [("time", "限定前提"), ("actor", "对象视角"), ("result", "判断指向")]
        locks = []
        for idx, phrase in enumerate(candidates):
            grp, glabel = groups[idx % 3]
            locks.append(
                {
                    "phrase": phrase,
                    "group": grp,
                    "groupLabel": glabel,
                    "unlock": f"先看清“{phrase}”在这里划定的讨论范围与真实冲突，不跳过条件直接下结论。",
                }
            )
        return locks

    def _build_degraded_ablation(self, text: str) -> str:
        """Delete roughly ~30% middle/causal clause so SequenceMatcher stays inside [0.55, 0.85]."""
        n = len(text)
        cut_start = int(n * 0.42)
        cut_end = int(n * 0.72)
        degraded = text[:cut_start] + text[cut_end:]
        return degraded if len(degraded) >= 12 else text[: max(10, int(n * 0.70))]

    def _build_stage1a(self, ctx: dict) -> dict:
        raw_prompt = ctx["raw_prompt"]
        locks = self._pick_locks(raw_prompt)
        return {
            "promptLocks": locks,
            "hiddenPreconditions": [
                {
                    "surfacePhrase": lk["phrase"],
                    "impliedPremise": f"题干借“{lk['phrase']}”暗设了具体现实情境与条件边界。",
                    "coreConflict": "不能脱离当下处境直接喊正确废话，必须先把前提说清。",
                }
                for lk in locks[:2]
            ],
            "thinkQuestions": [
                "先圈出题干里最容易被忽略的限定条件。",
                "用一句话写下：题目真正要我权衡哪对矛盾？",
            ],
            "switches": [{"keyword": locks[0]["phrase"], "explain": "决定整篇文章站在哪一层现实处境下展开。"}],
            "deepDimFirst": {
                "dim": "第 1 步 · 先看限定前提",
                "question": "动笔前如果漏掉题干限定条件，最容易出现哪种毛病？",
                "options": [
                    {"key": "A", "text": "离开具体材料，直接空夸或空骂", "isDeep": True, "feedback": "对了，抽掉前提只剩口号。"},
                    {"key": "B", "text": "只要多举名人例子就一定扣题", "isDeep": False, "feedback": "例子不贴前提反而跑偏。"},
                ],
                "reveal": "必须先把题干词句背后的现实前提立住，再决定分论点次序。",
            },
        }

    def _build_stage1_truth(self, ctx: dict, fault: str | None) -> dict:
        s1a = self._build_stage1a(ctx)
        ctx_copy = {**ctx, "stage1a": s1a}
        bp = self._build_stage1b(ctx_copy)
        locks = s1a["promptLocks"]
        p0 = locks[0]["phrase"] if locks else ctx["raw_prompt"][:4]
        p1 = locks[1]["phrase"] if len(locks) > 1 else ctx["raw_prompt"][-4:]
        cat_id = ctx["category_id"]
        arch_map = {
            "cat_01": "binary_choice_superlative",
            "cat_02": "phenomenon_psychology_cause",
            "cat_03": "analogical_mechanism",
            "cat_04": "cross_domain_dual_positive",
            "cat_05": "dynamic_term_growth",
        }
        imp_premise = (
            "当代社会把素不相识、家庭与认知落差极大的人拉进同一对话框，旧熟人圈默契失灵。"
            if fault != "echo_paraphrase"
            else f"{ctx['raw_prompt']} 这句话说明我们要这样做。"
        )
        if fault == "prompt_cliche":
            imp_premise = "这句话蕴含深刻哲理，体现了辩证统一与相辅相成的重要性，引发深入思考。"

        return {
            "categoryId": bp["categoryId"],
            "title": bp["title"],
            "exam": bp["exam"],
            "badge": bp["badge"],
            "isTeacherDemo": bp["isTeacherDemo"],
            "sourceDomain": bp["sourceDomain"],
            "atomicDeconstruction": {
                "archetype": arch_map.get(cat_id, "binary_choice_superlative"),
                "implicit_context_premise": imp_premise,
                "surface_locks": [
                    {
                        "surface_span": p0,
                        "lock_role": "time_space",
                        "rejected_naive_reading": "误以为只要态度诚恳就能化解一切摩擦，忽略了具体环境限制。",
                        "unpacked_premise": "字面背后限定了现实对话场景，脱离熟人圈旧默契就必须重新校准分寸。",
                    },
                    {
                        "surface_span": p1,
                        "lock_role": "actor_relation",
                        "rejected_naive_reading": "错把退让当成没有原则，或把坚持当成一味固执不肯沟通。",
                        "unpacked_premise": "要求分清日常合作与底线冲突的先后主次，绝非各打五十大板。",
                    },
                ],
                "concept_tensions": [
                    {
                        "everyday_term": p0,
                        "axis_primary": "维系协作与减损摩擦（占日常七成权重）",
                        "axis_secondary": "护住原则与底线尊严（占三成不可让渡区）",
                        "language_boundary_not_this": "不是毫无底线地一味讨好迁就，也不是随时把面子凌驾于合作之上。",
                    },
                    {
                        "everyday_term": p1,
                        "axis_primary": "从自身尺度出发校准是非",
                        "axis_secondary": "在具体情境里看清对方处境",
                        "language_boundary_not_this": "绝不等于闭门造车或拿个人偏见替代事实边界。",
                    },
                ],
                "predicted_traps": [
                    {
                        "band_range": "even_split_50_54",
                        "trap_pattern": "两面各写两段、平均分配笔墨，最后喊一句相辅相成。",
                        "why_capped": "未能回应题干里的优先级追问，发展等级被卡死在二类中游。",
                    },
                    {
                        "band_range": "off_topic_40_45",
                        "trap_pattern": "丢掉具体前提空喊品德口号，只背名人故事凑字数。",
                        "why_capped": "脱离了题目设定的现实条件限制，直接滑出核心议题。",
                    },
                ],
                "breakthrough": {
                    "primary_stance_or_focus": "先立现实处境前提，再排清七三主次并用具体让步划出底线边界。",
                    "weight_rule": "7:3 主次划界不骑墙",
                    "non_negotiable_boundary": "触及公平、诚信与人格尊严的底线处绝不可退让。",
                    "chosen_single_entity": "当今社会" if cat_id == "cat_03" else "不适用",
                    "expected_vs_actual_delta": "跨代接力产生的指数级放大增量" if cat_id == "cat_04" else "不适用",
                },
            },
            "promptLocks": s1a["promptLocks"],
            "hiddenPreconditions": s1a["hiddenPreconditions"],
            "thinkQuestions": s1a["thinkQuestions"],
            "switches": s1a["switches"],
            "realQuestion": bp["realQuestion"],
            "conceptAnalysis": bp["conceptAnalysis"],
            "deepDims": [s1a["deepDimFirst"], *bp["extraDeepDims"]],
            "selectedConceptIds": bp["selectedConceptIds"],
            "paragraphRoles": bp["paragraphRoles"],
            "transferSkeleton": bp["transferSkeleton"],
        }

    def _build_stage1b(self, ctx: dict) -> dict:
        raw_prompt = ctx["raw_prompt"]
        stage1a = ctx["stage1a"]
        cat_id = ctx["category_id"]
        locks = stage1a["promptLocks"]
        cat_concepts = self._concepts_by_cat.get(cat_id, self._all_concepts[:2])
        c1, c2 = cat_concepts[0], cat_concepts[1] if len(cat_concepts) > 1 else self._all_concepts[1]
        clean_phrases = [lk["phrase"] for lk in locks]
        while len(clean_phrases) < 2:
            clean_phrases.append(raw_prompt[:2])

        source_domain = c1.get("domainTag", "公共治理")
        return {
            "categoryId": cat_id,
            "title": ctx.get("title", "高分思辨拆解示例"),
            "exam": ctx.get("exam", "真题样板"),
            "badge": "1 号标杆卷 · 教研拆解",
            "isTeacherDemo": False,
            "sourceDomain": source_domain,
            "lockedLockRefinements": [
                {"phrase": lk["phrase"], "refinement_note": f"在总控设计中保留“{lk['phrase']}”并深化其与主立意的因果咬合。"}
                for lk in locks
            ],
            "realQuestion": "在具体现实条件约束下，我们应当如何在两股张力之间分清主次、划清边界并给出可行答案？",
            "conceptAnalysis": {
                "keyTerms": [
                    {
                        "term": clean_phrases[0],
                        "literal": "题干核心条件词",
                        "essence": f"“{clean_phrases[0]}”框定了讨论的真实出发点与场景限制。",
                        "example": "如同班级小组合作先看清任务急缓，再定分工先后。",
                        "notThis": "不是脱离情境的空洞贴词。",
                        "leadsTo": "决定第 1 至 3 段从哪里落笔立论。",
                    },
                    {
                        "term": clean_phrases[1],
                        "literal": "题干核心对象或动作",
                        "essence": f"“{clean_phrases[1]}”把问题拉回可验证的具体行为链条。",
                        "example": "好比日常学习里先看清卡壳原因，再对症调方法。",
                        "notThis": "不能只喊态度口号而省略中间动作。",
                        "leadsTo": "推动中后段让步与边界收束。",
                    },
                ],
                "relation": {
                    "type": "条件制约与动态平衡",
                    "explain": "先看清限定条件，再拆解动作机制，最后在特定例外处划出边界。",
                },
                "coreIssue": "为什么单靠表态站队撑不起议论文，必须借具体因果齿轮把判断立住？",
                "angles": [
                    {"level": "偏题", "text": "只摘出单个好词泛泛抒情", "verdict": "丢掉核心限制关系，游离材料之外。", "evidence": "", "isAuthorLevel": False},
                    {"level": "普通", "text": "承认两面都重要但平均用力", "verdict": "缺少主次秩序与边界限定，停在四十五分档。", "evidence": "", "isAuthorLevel": False},
                    {"level": "标杆思路", "text": "先立现实前提，再排清主次并借让步划界收回主立场", "verdict": "因果逐层咬合，既稳住主旨又避开绝对化。", "evidence": "紧贴前中后段逐层推进", "isAuthorLevel": True},
                ],
                "authorThesis": f"唯有立足“{clean_phrases[0]}”的真实条件，围绕“{clean_phrases[1]}”排清主次并划明底线边界，思辨才落得下去。",
                "blueprint": [
                    {"stage": "立靶定界", "element": "审题落笔", "detail": "先用一句话交代当下处境与核心矛盾，给出主结论。"},
                    {"stage": "逐环推演", "element": "中段展开", "detail": "按“前提 -> 中间动因 -> 结果”展开，并剪裁贴切材料印证。"},
                    {"stage": "让步收束", "element": "边界收口", "detail": "承认例外条件不可少，再用转折词把主立场稳稳拿回。"},
                ],
            },
            "extraDeepDims": [
                {
                    "dim": "第 2 步 · 区分主次与和稀泥",
                    "question": "遇到两股看似都成立的观点时，怎么避免写成两边都对的平庸套话？",
                    "options": [
                        {"key": "A", "text": "排清平时主立场，单独把另一面限定在特定边界内", "isDeep": True, "feedback": "准确，这才是分寸与秩序。"},
                        {"key": "B", "text": "干脆两边各写两段，末尾说相辅相成", "isDeep": False, "feedback": "平均用力会导致重心散落。"},
                    ],
                    "reveal": "主次分明再设边界，观点才会锐利而稳妥。",
                },
                {
                    "dim": "第 3 步 · 用真实细节代替空洞口号",
                    "question": "写完一个观点后，怎样让读者信服而不是觉得你在背口号？",
                    "options": [
                        {"key": "A", "text": "追问“凭什么前一句推出后一句”，补出人的真实顾虑或阻力", "isDeep": True, "feedback": "中间这步补上，道理才立得住。"},
                        {"key": "B", "text": "多用排比句式和四字成语盖过去", "isDeep": False, "feedback": "只靠排比不拆机制，阅卷一眼看出空心。"},
                    ],
                    "reveal": "把中间动作与真实顾虑讲明，比华丽词藻更有力。",
                },
            ],
            "selectedConceptIds": [c1["id"], c2["id"]],
            "paragraphRoles": ["破题立靶", "深层机制推演", "让步边界与总结升华"],
            "transferSkeleton": f"当外部效率或表象条件发生变动时，若不按“{c1['term']}”和“{c2['term']}”理清主客边界，行动便会偏离初衷。",
        }

    def _build_dissection_full(self, ctx: dict, fault: str | None) -> dict:
        sent_map: SentenceMap = ctx["sent_map"]
        paras = sent_map.essay_paragraphs
        if not paras:
            raise RuntimeError("full_reverse_verified requires non-empty essay paragraphs")

        buckets: list[list[Any]] = [[], [], []]
        for idx, p in enumerate(paras):
            buckets[min(idx, 2)].extend(p)
        if not buckets[1]:
            buckets[1] = buckets[0]
        if not buckets[2]:
            buckets[2] = buckets[1]

        forks = []
        knife_names = ctx.get("blueprint", {}).get("paragraphRoles", ["破题立靶", "因果展开", "让步收束"])
        for fi, group_sents in enumerate(buckets):
            sids = [s.sentence_id for s in group_sents]
            full_txt = "".join(s.text for s in group_sents)
            s0 = group_sents[0]
            s1 = group_sents[min(1, len(group_sents) - 1)]
            sp0 = s0.text[: min(14, len(s0.text))]
            sp1 = s1.text[: min(14, len(s1.text))]
            ev0 = s0.text[: min(8, len(s0.text))]
            ev1 = s1.text[: min(8, len(s1.text))]
            gloss_term = s0.text[min(2, len(s0.text) - 2) : min(6, len(s0.text))] if len(s0.text) >= 4 else sp0

            degraded = (
                full_txt[:10]
                if fault == "bad_ablation"
                else self._build_degraded_ablation(full_txt)
            )
            bad_sid = "p99_s99" if fault == "bad_sentence_id" else s1.sentence_id

            forks.append(
                {
                    "id": f"fork_{fi+1}",
                    "title": f"第 {fi+1} 处结构推演 · {knife_names[fi]}",
                    "leadIn": "先别急着看解析，思考作者这一处为什么要先落这一步。",
                    "question": "如果把这段开头第一句直接换成空喊正确结论，下面哪条判断更准确？",
                    "options": [
                        {"key": "A", "text": "少掉了限定条件与具体动作衔接，后文容易变成脱离材料的套话", "isAuthorChoice": True},
                        {"key": "B", "text": "只要结论正确，前因后果怎么过渡都可以省略", "isAuthorChoice": False},
                    ],
                    "sentence_ids": sids,
                    "glossary": [
                        {"term": gloss_term, "brief": f"原句关键切面“{gloss_term}”，用来扣紧上下文真实关系。", "collectable": False}
                    ],
                    "analysis": f"作者先借“{ev0}”锚定讨论前提，再顺势递进到“{ev1}”，让整段话像咬合紧实的链条。",
                    "microSteps": [
                        {
                            "label": "第一步 · 定住现实起点",
                            "sentence_id": s0.sentence_id,
                            "quoteSpan": sp0,
                            "removed_mechanism": "通过指出当前具体处境或矛盾前提，替后续推演定住靶心。",
                            "causal_before_after": f"保留时读者马上明白“为什么此刻讨论这件事”；抽走后后文就成了悬在半空的表态。",
                            "concrete_evidence_span": ev0,
                            "promptBridge": "作者开口没有直接下大道理，而是先把哪一个现实画面摆上了台面？",
                            "whyNext": f"借“{ev0}”定住场景范围，避免论述漫无边际。",
                            "ifSkipped": "一上来就喊口号，读者不知道你针对哪种现实情况而发。",
                            "badExample": "当今社会发展很快，我们每个人都要认真思考这个问题。",
                            "whyWorse": "空泛套话可以套进任何题目，完全没有把材料里的具体矛盾钉死。",
                            "isCoreReasoning": False,
                        },
                        {
                            "label": "第二步 · 补齐因果推动链",
                            "sentence_id": bad_sid,
                            "quoteSpan": sp1,
                            "removed_mechanism": "把抽象名词拆成具体的行为反应与后果变化，接通前后推导。",
                            "causal_before_after": f"有“{ev1}”这一步作桥梁，因果链自然闭合；抽掉这一环，前面与结论之间立刻出现断档。",
                            "concrete_evidence_span": ev1,
                            "promptBridge": "从上一句走到结论之间，这一步补上了哪一个“凭什么会这样”的环节？",
                            "whyNext": f"通过“{ev1}”展开具体推进，让结论由行为与条件自然长出来。",
                            "ifSkipped": "直接从前提跳到好坏评价，中间断了一大截过渡理由。",
                            "badExample": "所以这么做非常不对，我们必须改正并坚持正确方向。",
                            "whyWorse": "只剩态度结论，缺失中间凭什么成立的推演步骤。",
                            "isCoreReasoning": True,
                        },
                    ],
                    "ablation": {
                        "toggleLabel": "对比删掉关键过渡步骤后的退化效果",
                        "degradedLabel": "删去核心推演步骤的退化写法（卡在 45 分档）",
                        "strippedText": degraded,
                        "diagnosis": "表面句子依旧读得通顺，但被删掉中间推演后，前提与结论之间只靠口号硬连，读者一看就会追问“凭什么”。",
                    },
                    "bone": {"index": fi + 1, "knife": f"关键写法 {fi+1}", "text": f"先定住“{ev0}”的前提范围，再经由“{ev1}”把因果齿轮接紧。"},
                }
            )
        return {"mode": "full_reverse_verified", "forks": forks}

    def _build_dissection_bare(self, ctx: dict) -> dict:
        raw_prompt = ctx["raw_prompt"]
        topic_short = re.sub(r"\s+", "", raw_prompt)[:16] or "材料核心话题"
        s1_text = (
            f"面对“{topic_short}”这一现实处境，人们常把省时省力的快捷选项当作唯一标准，却没留意便捷选项正在悄悄改写日常判断习惯。"
            "当我们习惯直接接过现成结论而省去核实与权衡的麻烦，自己主动辨别是非的耐心便会一点点变薄；等到真正遇上复杂取舍时，手头已没有自己的标尺。"
        )
        s2_text = (
            "诚然，在需要快速应急的特定场合里，现成规则与高效工具确能帮人兜住底线、省出精力；但把目光放回更漫长的日常选择与个人能力培养，"
            "如果图省事而把取舍权全盘让给外界流程，看似一切井井有条，人却在反复绕开排查细节的过程中失去了独立核实的手感，一旦遇到陌生的变化就会在关键路口丧失主见。"
        )
        return {
            "mode": "bare_prompt_coach",
            "notice": "本题暂未检索到经核验的官方一类考场真卷，已切换为裸题破题与核心机制实验室（不生成假 800 字全文），仅提供 2 个机制切片演练因果删步。",
            "mechanismSlices": [
                {
                    "id": "slice_1",
                    "title": "机制切片一 · 从“贪图省力”到“判断力变薄”的因果链",
                    "sliceText": s1_text,
                    "microSteps": [
                        {
                            "label": "第一步 · 贴地切出贪图省力的日常诱因",
                            "quoteSpan": "省去核实与权衡的麻烦",
                            "removed_mechanism": "解释人为什么会放弃自主权衡——不是本性懒惰，而是便捷现成结论降低了当下阻力。",
                            "causal_before_after": "保留这一诱因时，读者觉得合情合理；删去后变成空骂“人们不爱思考”。",
                            "promptBridge": "为什么人们会在不知不觉间交出判断权？",
                            "whyNext": "用日常惯性解释动机起点，让后续结论顺理成章。",
                            "ifSkipped": "容易写成居高临下的指责，缺少共情说服力。",
                            "isCoreReasoning": False,
                        },
                        {
                            "label": "第二步 · 指出长期省略权衡后的反噬后果",
                            "quoteSpan": "主动辨别是非的耐心便会一点点变薄",
                            "removed_mechanism": "建立“反复省力 -> 能力与耐心钝化 -> 关键时刻失去标尺”的时间滞后因果。",
                            "causal_before_after": "留住这层滞后演化，才能说明小习惯怎么攒成大问题；删掉则成了空喊危机。",
                            "promptBridge": "只是偶尔省一次事，凭什么最后会遇到大困局？",
                            "whyNext": "讲明能力退化的累积过程，让推演严密闭合。",
                            "ifSkipped": "小前提直接跳到极端后果，读来像吓唬人。",
                            "isCoreReasoning": True,
                        },
                    ],
                    "ablation": {
                        "toggleLabel": "观察删掉中间因果切片后的空心退化段",
                        "degradedLabel": "抽掉中间机制后的空洞退化段",
                        "strippedText": self._build_degraded_ablation(s1_text),
                        "diagnosis": "虽然语句表面顺畅，但删掉“省去核实麻烦 -> 耐心变薄”两步后，第一句与最后一句之间直接断档。",
                    },
                },
                {
                    "id": "slice_2",
                    "title": "机制切片二 · 让步划界再把主立场稳稳拿回",
                    "sliceText": s2_text,
                    "microSteps": [
                        {
                            "label": "第一步 · 诚实让步承认特定场景价值",
                            "quoteSpan": "在需要快速应急的特定场合里",
                            "removed_mechanism": "用精确场景词把反方合理性框在局部范围，堵住反驳漏洞。",
                            "causal_before_after": "限定好“特定应急场合”，让步才不至于打倒自己的主立场。",
                            "promptBridge": "承认工具效率有用时，怎么确保不把自家立场让丢？",
                            "whyNext": "先画一个小圆圈承认反方，再为“但是”翻折蓄势。",
                            "ifSkipped": "不设条件直接说工具无用，立场会显得偏激失真。",
                            "isCoreReasoning": False,
                        },
                        {
                            "label": "第二步 · 翻折收回更长远的日常主体标准",
                            "quoteSpan": "把取舍权全盘让给外界流程",
                            "removed_mechanism": "指出日常全盘依赖与应急辅助的边界差，稳稳收回主体在场主张。",
                            "causal_before_after": "完成主次排序，让读者分清“平时靠谁、急时借谁”。",
                            "promptBridge": "“但是”后面凭什么能把重心拉回来？",
                            "whyNext": "对比“表面井然”和“实际丧失主见”的反差，有力收束本段。",
                            "ifSkipped": "会沦为“两者要结合”的中庸平庸结尾。",
                            "isCoreReasoning": True,
                        },
                    ],
                    "ablation": {
                        "toggleLabel": "观察丢掉让步边界后的和稀泥写法",
                        "degradedLabel": "删去范围限定后的平均用力段",
                        "strippedText": self._build_degraded_ablation(s2_text),
                        "diagnosis": "删去“全盘让出取舍权导致丧失主见”这一转折落差后，整段退回两边讨好的空话。",
                    },
                },
            ],
        }

    def _build_concepts(self, ctx: dict, fault: str | None) -> dict:
        cat_id = ctx["category_id"]
        bp = ctx["blueprint"]
        cids = bp["selectedConceptIds"]
        bank_map = {c["id"]: c for c in self._all_concepts}
        cards = []
        for idx, cid in enumerate(cids):
            b = bank_map[cid]
            good_logic = (
                f"如今社会变化太快，我们要学会{b['term']}，才能应对未来挑战。"
                if fault == "label_slapping"
                else b["goodExample"]
            )
            cards.append(
                {
                    "id": b["id"],
                    "term": b["term"],
                    "matchKeywords": [b["term"]],
                    "plain": b["essence"],
                    "usageSentence": b["goodExample"],
                    "scenarios": b["crossPrompts"][0]["topic"],
                    "pitfall": b["badExample"],
                    "lifePain": b["commonScene"],
                    "mechanism": b["essence"],
                    "whenNotToUse": b["whenNotToUse"],
                    "prerequisiteLadder": b["prerequisiteLadder"],
                    "labelVsLogic": {
                        "badLabel": b["badExample"],
                        "goodLogic": good_logic,
                    },
                    "crossPrompts": b["crossPrompts"],
                }
            )
        return {
            "intro": "概念按“生活直觉 -> 前置因果环节 -> 考场用句”三层搭梯子；先自己顺一遍，不懂再逐层往下点开。",
            "readOnlyReminder": f"当前分类（{cat_id}）重点沉淀 2 张跨题高频概念与 3 个精准动词。",
            "concepts": cards,
            "verbs": [
                {
                    "id": f"{ctx['sample_id']}_v1",
                    "term": "消解",
                    "matchKeywords": ["消解"],
                    "plain": "像糖化在水里一样，把原本坚硬的判断慢慢磨平",
                    "before": "让人失去了独立思考的耐心",
                    "after": "不断消解人主动辨别的耐心",
                    "example": "高密度剪辑内容不断消解年轻人读长文核查细节的耐心。",
                },
                {
                    "id": f"{ctx['sample_id']}_v2",
                    "term": "让渡",
                    "matchKeywords": ["让渡"],
                    "plain": "主动把手里的主导权交给对方或工具",
                    "before": "太依赖各种省事的软件了",
                    "after": "将取舍的标尺悄然让渡给算法",
                    "example": "若把买什么、信什么全都交给热搜榜单，人便等于让渡了自己的判断权。",
                },
                {
                    "id": f"{ctx['sample_id']}_v3",
                    "term": "划界",
                    "matchKeywords": ["划界", "边界"],
                    "plain": "用一条清晰门槛分清“什么时候可以、什么时候不行”",
                    "before": "我们要看具体情况辩证看待",
                    "after": "先按核心底线划界，再定平时主次",
                    "example": "真正的权衡不是两边都夸，而是在涉及原则的门槛处果断划界。",
                },
            ],
            "extendedTerms": [
                {
                    "id": f"{ctx['sample_id']}_ext1",
                    "term": "主体在场",
                    "matchKeywords": ["主体在场"],
                    "plain": "自己睁眼去看、亲手去核查，而不是只转述别人的结论",
                    "usageSentence": "唯有保持主体在场，人在面对海量现成观点时才不会沦为传声筒。",
                    "scenarios": "个人思考、媒介辨别与人工智能时代的学习方式",
                }
            ],
        }

    def _build_summary_practice(self, ctx: dict) -> dict:
        bp = ctx["blueprint"]
        locks = ctx["stage1a"]["promptLocks"]
        cids = bp["selectedConceptIds"]
        bank_map = {c["id"]: c for c in self._all_concepts}
        c1, c2 = bank_map[cids[0]], bank_map[cids[1]]

        return {
            "knives": ["抓限制定前提", "补中间因果链", "让步划界再收回"],
            "introNote": "把整篇拆出的审题前置前提、段落因果推演与境界差异合在同一张地图上。",
            "scoreNav": [
                {"band": "40-45 分", "focus": "审题前锁 + 第 1 处推演", "reason": "忽略题干限定词，开篇直接套万能口号。"},
                {"band": "46-52 分", "focus": "中段因果机制 + 概念三阶", "reason": "站了立场但缺少“凭什么”的中间推演环节，只堆空泛好词。"},
                {"band": "53 分以上", "focus": "让步划界 + 实词精准替换", "reason": "能否把另一面圈进合理边界再用转折拿回主立意。"},
            ],
            "step3": {
                "preWriteMap": {
                    "title": "动笔前 30 秒审题破锁图",
                    "subtitle": "从题干表层字眼倒推出隐藏的现实前提与主次关系：",
                    "locks": [
                        {
                            "step": f"锁 {idx+1}：{lk['groupLabel']}",
                            "group": lk["group"],
                            "signalWords": [lk["phrase"]],
                            "deduce": lk["unlock"],
                        }
                        for idx, lk in enumerate(locks[:3])
                    ]
                    if len(locks) >= 2
                    else [
                        {"step": "锁 1：限定前提", "group": "time", "signalWords": [ctx["raw_prompt"][:4]], "deduce": "先把核心场景框死，防空头泛论。"},
                        {"step": "锁 2：判断指向", "group": "result", "signalWords": [ctx["raw_prompt"][-4:]], "deduce": "给出鲜明主次结论与底线边界。"},
                    ],
                    "keyHighlights": [
                        "先在材料里圈出限定场景或时间条件，再决定站哪边。",
                        "遇到貌似对立的两面时，分清日常主盘与例外边界。",
                        "每个核心概念必须讲明生活痛点与中间动作，不可只挂名词。",
                        "结尾落点回到青年在真实生活中的可行选择。",
                    ],
                },
                "xrayTitle": "全篇推进骨相总览",
                "xrayRows": [
                    {"para": "起点段落", "summary": "依据限定词立住现实前提并亮明中心主旨", "bone": "写法 1"},
                    {"para": "展开段落", "summary": f"借“{c1['term']}”拆明中间为什么行不通或为什么能撑住", "bone": "写法 2"},
                    {"para": "收束段落", "summary": f"限定反面适用范围后，用“{c2['term']}”稳稳收回主判断", "bone": "写法 3"},
                ],
                "compareTitle": "考场 45 / 52 / 58+ 分数分水岭对照",
                "compareHeaders": ["分数档", "做法差异", "做对了什么", "还差哪一步"],
                "compareRows": [
                    ["45 分档", "脱离题干硬背材料套话", "立场没歪，格式齐全", "跳过了为什么成立的中间推演"],
                    ["52 分档", "两面都写但平均用力", "举得出日常案例", "没有划出主次比例与具体例外边界"],
                    ["58+ 档", "前置前提清楚 + 因果闭环 + 划界收回", "概念落回具体场景动作，动词克制精准", "注意结尾少用空泛口号，留出真实质感"],
                ],
                "transferChain": {
                    "title": "举一反三通用逻辑链",
                    "limitNote": "只在“效率工具与人的判断/相处边界发生摩擦”类题目上启用，纯抒情咏物题不要硬套。",
                    "formula": "真实处境限定 -> 惯性省略中间环节 -> 反噬主见或关系 -> 限定条件划界收回",
                    "transfers": [
                        {"topic": "人工智能辅助学习与独立思考", "apply": f"套入“{c1['term']}”拆明为什么一味照抄会消解个人判断尺度。"},
                        {"topic": "快节奏下的效率指标与人的温度", "apply": f"套入“{c2['term']}”限定效率适用区，再用转折守住人的尊严边界。"},
                    ],
                },
            },
            "step4": {
                "practicePrompt": "有人说，学习时直接用现成总结资料最省时间；也有人说，亲自走一遍容易卡壳的思考过程才算真学到。请明确观点写一段话。",
                "suggestedTerms": [c1["term"], "消解", "让渡"],
                "pathA": [
                    {"label": "① 落定前提", "bone": "写法 1", "template": "在信息满溢且讲究速成的当下，我认为＿＿＿＿应排在＿＿＿＿之前。"},
                    {"label": "② 接通因果", "bone": "写法 2", "template": "它固然先满足了＿＿＿＿的眼前便利，却也在反复省力中悄悄＿＿＿＿了原本的辨别能力。"},
                    {"label": "③ 让步划界", "bone": "写法 3", "template": "诚然，遇到＿＿＿＿的紧急节点可以借力辅助；但回到日常积累，＿＿＿＿仍是绕不开的底盘。"},
                ],
                "pathBPrompt": "请写出 100-150 字让步收回段：先承认省力工具在具体条件下的好处，再用“但是”拿回亲自思考的主位。",
                "stuckHelp": [
                    {"issue": "【一阶提示】不知道从哪里切入现状", "hint": "回想你昨晚刷错题本或看三分钟讲书短视频时的感受：看完觉得懂了，做题为什么又卡住了？"},
                    {"issue": "【二阶提示】不会写中间“凭什么”因果齿轮", "hint": "套用句式：反复直接跳过自己摸索的摩擦 -> 脑子失去自己排错的习惯 -> 一换题面就傻眼。"},
                    {"issue": "【三阶示范框架】让步段一写就滑回两者结合", "hint": "参考模子：诚然，考前最后二十分钟用浓缩清单急救很有必要；但回到平时夯实功底，靠现成结论替自己省下思考力气，最后只会让自己在陌生考题前手足无措。"},
                ],
                "halfStepContext": "同题同立场，对比右边怎样多走了半步：",
                "halfStepLeft": "总结资料很好，亲自思考也很重要，我们要把两者结合起来，才能学得更快更好。",
                "halfStepRight": "诚然，临考前夜快速过一遍浓缩笔记能兜住底线；但回到平时漫长的打基础阶段，如果习惯把每一次自己摸索的力气都让渡给现成结论，长久下来只会消解自己排错的耐心——所以多数时候，慢一步的亲自推演才是撑住长远发挥的底盘。",
                "halfStepQuestion": "右边如何用一个“诚然……但……”加上“让渡 / 消解”两个动词就把主次稳稳拉回来？",
                "halfStepAnswer": "它没有说两者缺一不可，而是把现成笔记限定在“临考前夜”的局部应急区，用具体动作对比守住了平时自主思考的主位。",
            },
            "step5": {
                "title": "本篇还需留意的细节与避坑",
                "intro": "即使是高分结构，也必须把材料客观瑕疵与行文惯性挑出来对比自查：",
                "flaws": [
                    {"tag": "写作自查", "title": "提防末尾段落滑向空喊口号", "detail": "前文已借现实切面讲透因果时，收尾只需落回具体的选择行动，避免连续排比空喊远大口号。"},
                    {"tag": "史实名言", "title": "未经查核的网传名人语录宁可不用", "detail": "不能只凭模糊印象套用“某某曾说”，缺少明确出处时改为立足生活原貌的平实推理更稳妥。"},
                ],
            },
            "pillars": [
                {"id": "p1", "name": "审题立意", "principle": "先追题干隐藏前提，再定主次与核心冲突", "pages": ["step1", "summary"], "primaryOn": ["step1"], "concepts": [c1["term"]], "how": "从题干限制词倒推现实语境，拒绝脱离条件表态。", "where": "审题 -> 总结", "jumpTo": "step1"},
                {"id": "p2", "name": "中心论点", "principle": "主次分明且明确站位，拒绝五五骑墙", "pages": ["step1", "summary"], "primaryOn": ["step1"], "concepts": [c1["term"]], "how": "立靶阶段直接点明谁为主盘、谁守例外边界。", "where": "立意分档", "jumpTo": "step1"},
                {"id": "p3", "name": "纲举目张", "principle": "立靶 -> 展因果 -> 让步划界三段成网", "pages": ["step2", "summary"], "primaryOn": ["summary"], "concepts": [c1["term"], c2["term"]], "how": "上承审题锁、中接机制拆解、下收于真实抉择。", "where": "全文总结", "jumpTo": "summary"},
                {"id": "p4", "name": "论证过程", "principle": "填满“凭什么”中间齿轮，禁止跳步滑坡", "pages": ["step2", "step4"], "primaryOn": ["step2"], "concepts": [c2["term"]], "how": "用人的日常顾虑与行为反应连接前提与后果。", "where": "逐段推演", "jumpTo": "step2"},
                {"id": "p5", "name": "精准论据", "principle": "只剪最贴因果齿轮的两三个具体动作", "pages": ["step2"], "primaryOn": ["step2"], "concepts": [c2["term"]], "how": "丢掉长篇人物生平复述，用可查生活细节定桩。", "where": "推演对照", "jumpTo": "step2"},
                {"id": "p6", "name": "价值落点", "principle": "回落具体生活尊严与可实践的选择边界", "pages": ["step3", "step6"], "primaryOn": ["step6"], "concepts": [c1["term"], c2["term"]], "how": "把抽象思考还原为日常可执行的判断标尺。", "where": "积累与迁移", "jumpTo": "step6"},
            ],
            "sourceMeta": [
                {"label": "样本组装来源", "detail": "EssayMind 两波并行流水线自动拆解与红线验证产出；不代表考场实考改卷最终定分。"}
            ],
        }

    def _build_transfer(self, ctx: dict) -> dict:
        src_domain = ctx["blueprint"]["sourceDomain"]
        cids = ctx["blueprint"]["selectedConceptIds"]
        bank_map = {c["id"]: c for c in self._all_concepts}
        c1 = bank_map[cids[0]]

        # Choose a strictly distinct far domain for Day-7 transfer
        far_candidates = ["历史", "体育", "艺术", "生态", "教育", "公共治理", "科技"]
        target_domain = next(d for d in far_candidates if d != src_domain)

        # Ensure Day-7 prompt shares < 0.15 CJK content-bigram Jaccard with raw_prompt and contains zero concept names.
        day7_by_domain = {
            "体育": "学校长跑社团引入自动配速电子手环后，队员每跑一百米就低头盯一次心率数字，跑完只记住是否达标却再难感受风吹草木的轻快。请自拟立意写一段思考。",
            "历史": "考古队整理古代驿道文书时发现，某州郡官吏虽严格按律令上报每匹驿马里程，却因唯恐扣罚而在冬雪天仍硬催快马致使马匹倒毙。请谈谈你的看法。",
            "艺术": "画室推行统考高分构图模板后，学生画出来的静物果盘透视无误，却连同一届三十多张卷子像出自同一个模子。请据此展开思辨。",
            "生态": "某湿地公园为了打造整齐景观，人工清除了浅滩杂草并统一铺上水泥护坡，两年后水鸟与泥鳅却悄悄绝迹。请分析这一变化给人的启示。",
            "教育": "古琴练习室里，一位初学者放弃照搬曲谱上的手势标注，先花整周盲听指尖敲击琴弦后的余韵差。请写下你对这一举动的思考。",
            "公共治理": "老街菜场翻新后加装了全套整洁金属摊位与电子屏价牌，逛菜场的街坊却总觉得少了从前隔摊挑菜问价的热乎劲。请谈谈你的思考。",
            "科技": "某手工作坊引进全自动雕刻机后日产量翻番，但老师傅摸着打磨均匀的木匣，反而叮嘱徒弟每周留一天纯手工刨木。请分析其中的道理。",
        }
        day7_prompt = day7_by_domain[target_domain]
        # Strip any accidental overlap if target prompt overlaps raw_prompt tokens
        if any(tok in day7_prompt for tok in ("配速", "手环") if tok in ctx["raw_prompt"]):
            day7_prompt = day7_by_domain["艺术"]
            target_domain = "艺术"

        return {
            "targetDay7Domain": target_domain,
            "warmup": [
                {
                    "kind": "诊断缺齿轮",
                    "plain": "某同学写完题目前提后直接下结论说：只要大家端正态度、努力改善，问题自然就能解决。",
                    "hint": "这句话少了“凭什么改变能发生”的具体中间环节，看看哪个改写真正把因果齿轮接上：",
                    "isBoundaryCounterExample": False,
                    "options": [
                        {"key": "A", "text": "因此我们全社会都要提高觉悟，携手迎难而上，共创光明未来。", "isBest": False},
                        {"key": "B", "text": "先点明原本省力的做法如何悄悄削弱了独立核实习惯，再写出重新划定使用边界后怎样守住判断主动权。", "isBest": True},
                    ],
                    "answer": "A 仍停在重复口号；B 把中间“为什么会变弱”和“划边界后怎么扭转”接了起来。",
                },
                {
                    "kind": "概念适用边界辨析（反例微题）",
                    "plain": f"考题：消防员火场救援时必须严格服从统一指挥指令，不得擅自更改路线。下列关于能否套用“{c1['term']}”的判断，哪一项准确？",
                    "hint": "回想积累本里的“什么时候禁止硬套”边界条款，分辨紧急公共规范与日常自主权衡的区别：",
                    "isBoundaryCounterExample": True,
                    "options": [
                        {"key": "A", "text": "可以直接硬套，反正只要提上高级概念名词就能显得论证有文化。", "isBest": False},
                        {"key": "B", "text": "不宜硬套：紧急火场救援靠刚性统一规程保障生命安全，应先尊重规则底线。", "isBest": True},
                    ],
                    "answer": "这是刻意设置的边界反例：好概念不是万能贴纸，必须看清具体场景是否越出了概念的管辖范围。",
                },
            ],
            "day3": "某中学将全套作业错题交由软件自动生成分类与每日固定时长清单，半学期后部分学生打卡率高达九成，月考遇上陌生变式题却无从下手。请写出你的分析。",
            "day3Guide": {
                "coreLens": "从“工具替人省下了试错与梳理的麻烦”切入，先立日常辅助前提，再拆清被动打卡如何磨钝迁移力（DOK 3 策略思辨）。",
                "steps": [
                    "先用 1 句话肯定工具整理错题的起步效率，别一棍子打死。",
                    "紧接着点出中间断层：软件替你跳过了亲自翻找错因的摩擦，脑子就没记住思路拐点。",
                    "末尾限定范围：软件仅管归档，真正做题前仍得亲手复述一遍审题卡点。",
                ],
                "pitfall": "不要只喊“软件不好、不能依赖手机”，必须拆清打卡率高却不会做新题的反差怎么产生。",
                "selfChecks": [
                    "我写出了省力便利带来的真实副作用环节吗？",
                    "我划清了工具该干什么、人自己必须亲手干什么的边界吗？",
                ],
            },
            "day7": day7_prompt,
            "day7Guide": {
                "coreLens": f"本道远迁移题跨入「{target_domain}」全新故事外壳，全程不提示任何积累本词条名，检验你能否脱离原题外壳自主重建因果结构（DOK 4 · 关联与拓展结构）。",
                "steps": [
                    "先剥开眼前具体行当的外壳，认出它考的同样是“表层便捷或统一标准如何掩盖了真实目的”。",
                    "把冲突两边各自成立的账本摆出来：一边图省心达标，一边要守住真实感知与主动把关。",
                    "最后写出越界后的反噬结果，并清晰标出这套做法在何种边界下必须及时收手。",
                ],
                "pitfall": "忌全程就事论事写流水账，也忌生硬往新题里塞与材料画面无关的旧案例名词。",
                "selfChecks": [
                    "通篇不搬原题任何字面词，仍能把两重矛盾说透吗？",
                    "在关联各因素之后，我有没有主动划出不能越过的适用边界？",
                ],
            },
            "selfCheck": [
                "我是否先把题干隐藏的前提条件推清楚，再下主次结论？",
                "我的中段论证是否把中间“凭什么”填实，而没有直接跳到结局？",
                "我引用的概念是否带了具体动作或处境反差，而不是干贴名词？",
                "让步时是否用具体范围词把另一面框住，再用转折拿回主立意？",
            ],
        }

    async def generate(
        self,
        *,
        module_id: str,
        system_prefix: str,
        user_prompt: str,
        model: str,
        max_tokens: int,
        temperature: float,
        disable_thinking: bool,
        context_hint: dict[str, Any] | None = None,
    ) -> LLMCallResult:
        ctx = dict(context_hint or {})
        prefix_sha = hashlib.sha256(system_prefix.encode("utf-8")).hexdigest()
        call_key = f"{ctx.get('run_id', '')}:{module_id}"
        attempt = self._attempt_counts.get(call_key, 0) + 1
        self._attempt_counts[call_key] = attempt

        prompt_tokens = self._approx_tokens(system_prefix) + self._approx_tokens(user_prompt)
        cache_key = (model.strip().lower(), prefix_sha)
        if cache_key in self._warm_prefixes:
            cached_tokens = int(self._approx_tokens(system_prefix) * 0.94)
        else:
            cached_tokens = 0
            self._warm_prefixes.add(cache_key)

        fault = self.inject_faults.get(module_id) if attempt == 1 else None
        if fault == "length_truncation":
            await asyncio.sleep(0.01)
            return LLMCallResult(
                raw_text='{"mode": "full_reverse_verified", "forks": [',
                finish_reason="length",
                prompt_tokens=prompt_tokens,
                cached_tokens=cached_tokens,
                completion_tokens=4096,
                reasoning_tokens=0,
                latency_ms=12.0,
                model=model,
                prefix_sha256=prefix_sha,
            )

        if module_id == "fast_pool_warmup_ping":
            await asyncio.sleep(0.005)
            return LLMCallResult(
                raw_text="ok",
                finish_reason="stop",
                prompt_tokens=prompt_tokens,
                cached_tokens=cached_tokens,
                completion_tokens=1,
                reasoning_tokens=0,
                latency_ms=5.0,
                model=model,
                prefix_sha256=prefix_sha,
            )

        reasoning = "先用自然语言理清前置条件、因果链条与学生防卡壳阶梯，再输出规范结构。"
        if module_id == "stage1_truth":
            obj = self._build_stage1_truth(ctx, fault)
        elif module_id == "stage1a":
            obj = self._build_stage1a(ctx)
        elif module_id == "stage1b_blueprint":
            obj = self._build_stage1b(ctx)
            if fault == "lock_override" and obj.get("lockedLockRefinements"):
                obj["lockedLockRefinements"][0]["phrase"] = "篡改词条"
        elif module_id == "w2_dissection_full":
            obj = self._build_dissection_full(ctx, fault)
        elif module_id == "w2_dissection_bare":
            obj = self._build_dissection_bare(ctx)
        elif module_id == "w2_concepts":
            obj = self._build_concepts(ctx, fault)
            if fault == "quote_fabrication":
                obj["intro"] = '爱因斯坦曾经说过："凡是不能测量的东西都不存在"——这是绝对的真理。'
        elif module_id == "w2_summary_practice":
            obj = self._build_summary_practice(ctx)
        elif module_id == "w2_transfer":
            obj = self._build_transfer(ctx)
            if fault == "day7_leak":
                obj["day7"] = f"{ctx['raw_prompt']}（直接考查{ctx['concept_terms'][0]}）"
                obj["targetDay7Domain"] = ctx["source_domain"]
        elif module_id == "stage3_audit":
            if fault == "bad_patch_path":
                obj = {
                    "verdict": "PATCHED",
                    "patches": [{"op": "replace", "path": "/user/quota", "value": 999}],
                    "notes": "Malicious path injection",
                }
            elif fault == "lock_patch":
                obj = {
                    "verdict": "PATCHED",
                    "patches": [{"op": "replace", "path": "/modules/step1_locks/thinkQuestions/0", "value": "被篡改"}],
                    "notes": "Attempted lock mutation",
                }
            elif fault == "valid_patch":
                obj = {
                    "verdict": "PATCHED",
                    "patches": [
                        {
                            "op": "replace",
                            "path": "/modules/step1_blueprint/lockedLockRefinements/0/refinement_note",
                            "value": "Stage 3 复核微调：强化首锁与中心论点的因果呼应。",
                        }
                    ],
                    "notes": "合法的 /modules/step1_blueprint/*/refinement_note 四点咬合微调。",
                    "four_point_checks": {"P1": True, "P2": True, "P3": True, "P4": True},
                }
            else:
                obj = {
                    "verdict": "PASS",
                    "patches": [],
                    "notes": "四点自洽锚点与红线检查全部吻合。",
                    "four_point_checks": {"P1": True, "P2": True, "P3": True, "P4": True},
                }
        elif module_id == "baseline_monolithic":
            ctx["stage1a"] = self._build_stage1a(ctx)
            ctx["blueprint"] = self._build_stage1b(ctx)
            full_or_bare = self._build_dissection_full(ctx, None) if ctx["sent_map"].has_essay else self._build_dissection_bare(ctx)
            obj = {
                "stage1a": ctx["stage1a"],
                "blueprint": ctx["blueprint"],
                "dissection": full_or_bare,
                "concepts": self._build_concepts(ctx, None),
                "summary_practice": self._build_summary_practice(ctx),
                "transfer": self._build_transfer(ctx),
            }
        else:
            raise ValueError(f"Unknown mock module_id: {module_id}")

        await asyncio.sleep(0.015)
        raw_text = f"<reasoning>\n{reasoning}\n</reasoning>\n```json\n{json.dumps(obj, ensure_ascii=False, indent=2)}\n```"
        return LLMCallResult(
            raw_text=raw_text,
            finish_reason="stop",
            prompt_tokens=prompt_tokens,
            cached_tokens=cached_tokens,
            completion_tokens=self._approx_tokens(raw_text),
            reasoning_tokens=0 if disable_thinking else 420,
            latency_ms=15.0,
            model=model,
            prefix_sha256=prefix_sha,
        )
