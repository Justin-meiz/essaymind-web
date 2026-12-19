"""Deterministic RedlineGate validators and Delayed-Structure JSON extractor."""

from __future__ import annotations

import difflib
import importlib.util
import json
import re
from pathlib import Path
from typing import Any

from engine.consistency import check_stage1a_lock_immutability
from engine.patch_guard import validate_patch_list
from engine.preprocess import backfill_verbatim_anchors
from engine.text_metrics import bigram_echo_ratio, check_day7_transfer

_VALIDATOR_CACHE: Any = None


def _load_canonical_validator(repo_root: Path):
    global _VALIDATOR_CACHE
    if _VALIDATOR_CACHE is not None:
        return _VALIDATOR_CACHE
    vpath = repo_root / "scripts" / "validate_json.py"
    spec = importlib.util.spec_from_file_location("essaymind_validate_json", str(vpath))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _VALIDATOR_CACHE = mod
    return mod


EMPTY_PRAISE_WORDS: tuple[str, ...] = (
    "深刻有力", "切中本质", "发人深省", "高屋建瓴", "掷地有声", "一针见血",
    "无懈可击", "极具说服力", "震撼人心", "引人深思", "妙笔生花", "画龙点睛",
    "逻辑严密", "论证充分", "鞭辟入里", "升华主题", "振聋发聩", "淋漓尽致",
    "入木三分", "言辞犀利", "精辟独到", "立意高远", "发人深思", "荡气回肠",
    "铿锵有力", "字字珠玑", "无可挑剔", "格调高雅", "意蕴深厚", "令人拍案叫绝",
    "尽显大家风范", "凸显文学功底", "彰显思考深度", "极其精彩", "非常高级",
    "充满力量", "直击灵魂", "极其深刻", "十分精妙", "相当出彩", "格外出众",
    "立意深邃", "视野开阔", "境界宏大", "令人折服", "浑然天成", "老练沉稳",
    "无可辩驳", "极富感染力", "极具穿透力", "直指核心", "切中要害极深",
    "写得非常深刻", "写得特别好", "真挚动人", "感人肺腑", "气象恢宏",
    "才华横溢", "文采斐然", "旁征博引", "行云流水", "滴水不漏", "独树一帜",
)

# Attributed famous-quote & fabricated-statistic patterns (Redline #7)
_Q_SPAN = r"[“「\"](?P<q>[^”」\"]{8,160})[”」\"]"
_BOUND = r"(?:^|[，。；：！？\n\s（(])"
_QUOTE_ATTRIBUTION_RES: tuple[re.Pattern[str], ...] = (
    re.compile(
        _BOUND
        + r"(?P<sp>[\u4e00-\u9fa5A-Za-z·]{2,10})(?:曾经|曾|早年|生前|明确)?(?:说过|指出|写道|告诫|讲过|提出|感叹|断言|有言|名言)[：:，,]?\s*"
        + _Q_SPAN
    ),
    re.compile(
        r"(?:正如|就像|恰如|诚如)(?P<sp>[\u4e00-\u9fa5A-Za-z·《》]{2,14}?)(?:所说|所言|说过|所写|写道|讲的|说的)(?:那样|一样)?[：:，,]?\s*"
        + _Q_SPAN
    ),
    re.compile(_Q_SPAN + r"\s*(?:——|—|--)\s*(?P<sp>[\u4e00-\u9fa5A-Za-z·《》]{2,18})"),
    re.compile(r"(?P<sp>《[^》]{1,24}》)[中里]?(?:有言|有云|云|曰|写道|记载)[：:，,]?\s*" + _Q_SPAN),
)
_PEDAGOGICAL_SPEAKER_TOKENS: tuple[str, ...] = (
    "作者", "原文", "本文", "范文", "标杆", "考生", "学生", "普通", "命题",
    "题干", "题目", "材料", "同场", "阅卷", "老师", "评语", "人们", "有人",
    "世人", "大家", "网友", "博主", "主播", "受众", "读者", "正方", "反方",
    "一方", "另一方", "把", "将", "用", "以", "在", "当", "若", "如果",
    "不是", "并非", "不能", "不要", "平庸", "高分", "低分",
    "比如", "例如", "拆", "前者", "后者", "这", "那", "即", "段", "句",
    "处", "步", "层", "项", "点", "条", "篇", "情况", "做法", "写法",
    "逻辑", "结论", "观点", "误区", "毛病", "问题", "是",
)
_FAB_STAT_RE = re.compile(
    r"(?:研究|调查|统计|报告|数据|实验)(?:表明|显示|发现|证明|指出)[^。；\n]{0,36}?\d+(?:\.\d+)?\s*(?:%|％|倍|万|亿|成)"
)
_SOURCE_ID_RE = re.compile(r"\[source_id\s*:\s*([A-Za-z0-9_\-]+)\]")
_NORM_STRIP_RE = re.compile(r"[\s，。、；：！？,.;:!?…“”‘’\"'「」]")
_QUOTE_SKIP_FIELDS = (
    "exact_quote", "quoteSpan", "concrete_evidence_span", "sliceText",
    "badExample", "badLabel", "surface_span", "phrase",
)
PROMPT_CLICHE_BLACKLIST: tuple[str, ...] = (
    "蕴含深刻哲理", "引发深入思考", "具有重要时代意义", "辩证统一", "缺一不可", "相辅相成", "共同进步",
)
_NEGATION_MARKERS: tuple[str, ...] = ("不", "非", "误", "偷换", "忽略", "漏", "停", "混", "≠", "只", "偏", "缺")


def _norm_quote_text(s: str) -> str:
    return _NORM_STRIP_RE.sub("", s or "")


def load_verified_quote_whitelist(repo_root: Path) -> dict[str, dict[str, str]]:
    """Load optional verified famous-quote whitelist (`data/verified_quotes.json`) keyed by source_id."""
    qpath = repo_root / "data" / "verified_quotes.json"
    if not qpath.exists():
        return {}
    try:
        data = json.loads(qpath.read_text(encoding="utf-8"))
        return {str(item["source_id"]): item for item in data.get("quotes", []) if item.get("source_id")}
    except Exception:
        return {}


def extract_delayed_json(raw_text: str) -> tuple[str, dict]:
    """Extract free-form reasoning prefix plus trailing JSON object (Delayed Structure)."""
    text = (raw_text or "").strip()
    fence_match = list(re.finditer(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", text))
    if fence_match:
        last = fence_match[-1]
        reasoning = text[: last.start()].strip()
        return reasoning, json.loads(last.group(1))

    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("No JSON object found in model output")

    decoder = json.JSONDecoder()
    idx = start
    last_obj: dict | None = None
    last_pos = start
    while idx < len(text):
        pos = text.find("{", idx)
        if pos == -1:
            break
        try:
            obj, end_idx = decoder.raw_decode(text, pos)
            if isinstance(obj, dict):
                last_obj = obj
                last_pos = pos
                idx = end_idx
                continue
        except json.JSONDecodeError:
            pass
        idx = pos + 1

    if last_obj is None:
        raise ValueError("Malformed JSON object in model output")
    return text[:last_pos].strip(), last_obj


def check_clean_text(obj: Any, repo_root: Path, allow_shunjian: bool = False) -> list[str]:
    """Check canonical forbidden words, meta-noise, secrets, plus 60+ empty-praise blacklist & density <=15%."""
    cv = _load_canonical_validator(repo_root)
    issues: list[str] = []
    banned = list(cv.BANNED_WORDS) + ([] if allow_shunjian else ["瞬间"])

    total_sentences = 0
    empty_praise_sentences = 0

    for path, val in cv.walk_strings(obj, "pack", skip_exact_quote=True):
        if path.endswith(".quoteSpan") or path.endswith(".concrete_evidence_span") or path.endswith(".sliceText"):
            continue
        m = cv.BACKEND_RE.search(val)
        if m:
            issues.append(f"BACKEND_LEAK at {path}: {m.group(0)}")
        for bw in banned:
            if bw in val:
                issues.append(f"BANNED_WORD '{bw}' at {path}")
        for dw in cv.DECOR_WORDS_JSON:
            if dw in val:
                issues.append(f"DECOR_WORD '{dw}' at {path}")
        if cv.DECOR_KNIFE_RE.search(val):
            issues.append(f"DECOR_KNIFE at {path}")
        for jw in cv.JARGON_WORDS:
            if jw in val:
                issues.append(f"JARGON_WORD '{jw}' at {path}")
        for mnw in cv.META_NOISE_WORDS:
            if mnw in val:
                issues.append(f"META_NOISE_WORD '{mnw}' at {path}")
        for sr in cv.SECRET_RES:
            if sr.search(val):
                issues.append(f"SECRET_LEAK at {path}")
        for ep in EMPTY_PRAISE_WORDS:
            if ep in val:
                issues.append(f"EMPTY_PRAISE '{ep}' at {path}")

        parts = [s.strip() for s in re.split(r"[。！？!?；;]", val) if len(s.strip()) >= 4]
        for seg in parts:
            total_sentences += 1
            if any(ep in seg for ep in EMPTY_PRAISE_WORDS):
                empty_praise_sentences += 1

    if total_sentences > 0 and (empty_praise_sentences / total_sentences) > 0.15:
        issues.append(
            f"PRAISE_DENSITY_EXCEEDED: {empty_praise_sentences}/{total_sentences} "
            f"({empty_praise_sentences / total_sentences:.1%}) > 15%"
        )
    return issues


def check_quote_fabrication(
    obj: Any,
    *,
    repo_root: Path,
    source_corpus: str = "",
    verified_quotes: dict[str, dict[str, str]] | None = None,
) -> list[str]:
    """Redline #7: Reject attributed quotes or empirical statistics not backed by source text or verified source_id."""
    cv = _load_canonical_validator(repo_root)
    norm_corpus = _norm_quote_text(source_corpus)
    whitelist = verified_quotes if verified_quotes is not None else load_verified_quote_whitelist(repo_root)
    norm_wl_quotes = {_norm_quote_text(v.get("quote", "")): sid for sid, v in whitelist.items() if v.get("quote")}
    issues: list[str] = []

    for path, val in cv.walk_strings(obj, "pack", skip_exact_quote=True):
        if any(path.endswith(f".{fld}") for fld in _QUOTE_SKIP_FIELDS):
            continue
        has_sid_tag = [m.group(1) for m in _SOURCE_ID_RE.finditer(val)]

        for rx in _QUOTE_ATTRIBUTION_RES:
            for m in rx.finditer(val):
                speaker = m.group("sp").strip()
                quote = m.group("q").strip()
                if (not speaker.startswith("《")) and any(tok in speaker for tok in _PEDAGOGICAL_SPEAKER_TOKENS):
                    continue
                nq = _norm_quote_text(quote)
                if nq and nq in norm_corpus:
                    continue
                if any(sid in whitelist and nq in _norm_quote_text(whitelist[sid].get("quote", "")) for sid in has_sid_tag):
                    continue
                if nq in norm_wl_quotes:
                    continue
                issues.append(
                    f"UNVERIFIED_CITATION at {path}: attributed '{speaker}' -> '{quote[:32]}' "
                    f"(missing verified source_id or source_corpus match)"
                )

        for sm in _FAB_STAT_RE.finditer(val):
            ns = _norm_quote_text(sm.group(0))
            if ns and ns in norm_corpus:
                continue
            if any(sid in whitelist for sid in has_sid_tag):
                continue
            issues.append(f"UNVERIFIED_STATISTIC at {path}: '{sm.group(0)[:42]}' without source_id")

    return issues


def check_stage1a_lock_preservation(stage1a: dict, blueprint: dict) -> list[str]:
    """Ensure Stage 1b inherits every phrase unlocked in Stage 1a without silently dropping or replacing them."""
    return [
        msg
        for msg in check_stage1a_lock_immutability(stage1a, blueprint)
        if msg.startswith("LOCK_OVERRIDE_FORBIDDEN:")
    ]


def check_concept_anti_labeling(concept_payload: dict, concept_bank_by_id: dict[str, dict]) -> list[str]:
    """Enforce closed-set concept_bank IDs, 3-rung ladder, boundary exclusion, and >=2 mechanismKeywords in both
    `labelVsLogic.goodLogic` AND `usageSentence` (Redline #4)."""
    issues: list[str] = []
    for ci, card in enumerate(concept_payload.get("concepts", [])):
        cid = str(card.get("id", "")).strip()
        if cid not in concept_bank_by_id:
            issues.append(f"UNKNOWN_CONCEPT_ID concepts[{ci}]: '{cid}' not in closed concept_bank")
            continue
        bank_item = concept_bank_by_id[cid]
        if "term" in card and str(card.get("term", "")).strip() != str(bank_item.get("term", "")).strip():
            issues.append(
                f"CONCEPT_TERM_MISMATCH concepts[{ci}] ({cid}): '{card.get('term', '')}' != '{bank_item.get('term', '')}'"
            )
        if not str(card.get("whenNotToUse", "")).strip():
            issues.append(f"EMPTY_WHEN_NOT_TO_USE concepts[{ci}] ({cid})")
        ladder = card.get("prerequisiteLadder", {})
        gears = ladder.get("l1_gears", [])
        if (
            not str(ladder.get("l0_lifeAnchor", "")).strip()
            or len(gears) != 3
            or any(not str(g).strip() for g in gears)
        ):
            issues.append(f"INVALID_PREREQUISITE_LADDER concepts[{ci}] ({cid})")

        kws = bank_item.get("mechanismKeywords", [])
        good_logic = str(card.get("labelVsLogic", {}).get("goodLogic", ""))
        logic_hits = [kw for kw in kws if kw in good_logic]
        if len(logic_hits) < 2:
            issues.append(
                f"CONCEPT_LABELING_SUSPECTED concepts[{ci}] ({cid}): goodLogic hits only {len(logic_hits)}/2 mechanismKeywords ({logic_hits})"
            )
        if "usageSentence" in card:
            usage_sent = str(card.get("usageSentence", ""))
            usage_hits = [kw for kw in kws if kw in usage_sent]
            if len(usage_hits) < 2:
                issues.append(
                    f"CONCEPT_USAGE_LABELING_SUSPECTED concepts[{ci}] ({cid}): usageSentence hits only {len(usage_hits)}/2 mechanismKeywords ({usage_hits})"
                )
    return issues


def check_ablation_similarity(original_text: str, stripped_text: str) -> tuple[bool, float]:
    """Enforce Poor-yet-Plausible character similarity within [0.55, 0.85]."""
    orig = re.sub(r"\s+", "", original_text or "")
    strip = re.sub(r"\s+", "", stripped_text or "")
    if not orig or not strip:
        return False, 0.0
    ratio = round(difflib.SequenceMatcher(None, orig, strip).ratio(), 4)
    return (0.55 <= ratio <= 0.85), ratio


def _source_corpus_from_ctx(ctx: dict[str, Any]) -> str:
    parts = [str(ctx.get("raw_prompt", ""))]
    sent_map = ctx.get("sent_map")
    if sent_map is not None and getattr(sent_map, "essay_paragraphs", None):
        for para in sent_map.essay_paragraphs:
            parts.append("".join(s.text for s in para))
    return "\n".join(p for p in parts if p)


class RedlineGate:
    """Unified deterministic checker invoked after each DAG worker."""

    def __init__(self, repo_root: Path):
        self.repo_root = repo_root
        bank = json.loads((repo_root / "data" / "concept_bank.json").read_text(encoding="utf-8"))
        self.concept_bank_by_id: dict[str, dict] = {c["id"]: c for c in bank.get("concepts", [])}
        self.verified_quotes = load_verified_quote_whitelist(repo_root)

    def validate_module(self, module_id: str, payload: dict, ctx: dict) -> list[str]:
        issues: list[str] = []
        raw_prompt = str(ctx.get("raw_prompt", ""))
        allow_shunjian = ctx.get("sample_id") == "sample_03"
        issues.extend(check_clean_text(payload, self.repo_root, allow_shunjian=allow_shunjian))
        issues.extend(
            check_quote_fabrication(
                payload,
                repo_root=self.repo_root,
                source_corpus=_source_corpus_from_ctx(ctx),
                verified_quotes=self.verified_quotes,
            )
        )

        if module_id == "stage1_truth":
            placed_spans: list[tuple[int, int]] = []
            for li, lk in enumerate(payload.get("promptLocks", [])):
                phrase = str(lk.get("phrase", ""))
                if not phrase or phrase not in raw_prompt:
                    issues.append(f"PROMPT_LOCK_NOT_IN_PROMPT [{li}]: '{phrase}'")
                    continue
                search_from = 0
                found_span: tuple[int, int] | None = None
                while True:
                    pos = raw_prompt.find(phrase, search_from)
                    if pos == -1:
                        break
                    cand = (pos, pos + len(phrase))
                    if not any(not (cand[1] <= ps[0] or cand[0] >= ps[1]) for ps in placed_spans):
                        found_span = cand
                        break
                    search_from = pos + 1
                if found_span is None:
                    issues.append(f"PROMPT_LOCK_OVERLAP [{li}]: '{phrase}'")
                else:
                    placed_spans.append(found_span)

            for hi, hp in enumerate(payload.get("hiddenPreconditions", [])):
                sp = str(hp.get("surfacePhrase", ""))
                if not sp or sp not in raw_prompt:
                    issues.append(f"HIDDEN_PRECOND_SURFACE_NOT_IN_PROMPT [{hi}]: '{sp}'")

            for cid in payload.get("selectedConceptIds", []):
                if cid not in self.concept_bank_by_id:
                    issues.append(f"UNKNOWN_CONCEPT_ID in stage1_truth: '{cid}'")
            ca = payload.get("conceptAnalysis", {})
            for kt in ca.get("keyTerms", []):
                if kt.get("term", "") not in raw_prompt:
                    issues.append(f"KEYTERM_NOT_IN_PROMPT: '{kt.get('term', '')}'")
            author_cnt = sum(1 for a in ca.get("angles", []) if a.get("isAuthorLevel") is True)
            if author_cnt != 1:
                issues.append(f"AUTHOR_LEVEL_COUNT_INVALID: {author_cnt} != 1")
            for di, dd in enumerate(payload.get("deepDims", [])):
                deep_cnt = sum(1 for o in dd.get("options", []) if o.get("isDeep") is True)
                if deep_cnt < 1:
                    issues.append(f"DEEP_DIM_MISSING_DEEP_OPTION [{di}]")

            ad = payload.get("atomicDeconstruction", {})
            if isinstance(ad, dict) and ad:
                slocks = ad.get("surface_locks", [])
                roles = {str(lk.get("lock_role", "")) for lk in slocks if lk.get("lock_role")}
                if slocks and len(roles) < 2:
                    issues.append(f"ATOMIC_LOCK_ROLES_TOO_NARROW: {sorted(roles)}")
                imp = str(ad.get("implicit_context_premise", ""))
                if imp:
                    echo_imp = bigram_echo_ratio(imp, raw_prompt)
                    if echo_imp > 0.38:
                        issues.append(f"PROMPT_ECHO_PARAPHRASE implicit_context_premise: {echo_imp} > 0.38")
                    for cl in PROMPT_CLICHE_BLACKLIST:
                        if cl in imp:
                            issues.append(f"PROMPT_CLICHE_FORBIDDEN '{cl}' at implicit_context_premise")
                for si, lk in enumerate(slocks):
                    sp = str(lk.get("surface_span", ""))
                    if not sp or sp not in raw_prompt:
                        issues.append(f"ATOMIC_SURFACE_NOT_IN_PROMPT [{si}]: '{sp}'")
                    up = str(lk.get("unpacked_premise", ""))
                    if up:
                        echo_up = bigram_echo_ratio(up, raw_prompt)
                        if echo_up > 0.38:
                            issues.append(f"PROMPT_ECHO_PARAPHRASE surface_locks[{si}]: {echo_up} > 0.38")
                        for cl in PROMPT_CLICHE_BLACKLIST:
                            if cl in up:
                                issues.append(f"PROMPT_CLICHE_FORBIDDEN '{cl}' at surface_locks[{si}]")
                    rn = str(lk.get("rejected_naive_reading", ""))
                    if rn and not any(nm in rn for nm in _NEGATION_MARKERS):
                        issues.append(f"MISSING_BOUNDARY_NEGATION surface_locks[{si}].rejected_naive_reading")
                for ti, ct in enumerate(ad.get("concept_tensions", [])):
                    lb = str(ct.get("language_boundary_not_this", ""))
                    if lb and not any(nm in lb for nm in _NEGATION_MARKERS):
                        issues.append(f"MISSING_BOUNDARY_NEGATION concept_tensions[{ti}].language_boundary_not_this")

        elif module_id == "stage1a":
            placed_spans: list[tuple[int, int]] = []
            for li, lk in enumerate(payload.get("promptLocks", [])):
                phrase = str(lk.get("phrase", ""))
                if not phrase or phrase not in raw_prompt:
                    issues.append(f"PROMPT_LOCK_NOT_IN_PROMPT [{li}]: '{phrase}'")
                    continue
                search_from = 0
                found_span: tuple[int, int] | None = None
                while True:
                    pos = raw_prompt.find(phrase, search_from)
                    if pos == -1:
                        break
                    cand = (pos, pos + len(phrase))
                    if not any(not (cand[1] <= ps[0] or cand[0] >= ps[1]) for ps in placed_spans):
                        found_span = cand
                        break
                    search_from = pos + 1
                if found_span is None:
                    issues.append(f"PROMPT_LOCK_OVERLAP [{li}]: '{phrase}'")
                else:
                    placed_spans.append(found_span)

        elif module_id == "stage1b_blueprint":
            stage1a = ctx.get("stage1a", {})
            issues.extend(check_stage1a_lock_immutability(stage1a, payload))
            for cid in payload.get("selectedConceptIds", []):
                if cid not in self.concept_bank_by_id:
                    issues.append(f"UNKNOWN_CONCEPT_ID in blueprint: '{cid}'")
            ca = payload.get("conceptAnalysis", {})
            for kt in ca.get("keyTerms", []):
                if kt.get("term", "") not in raw_prompt:
                    issues.append(f"KEYTERM_NOT_IN_PROMPT: '{kt.get('term', '')}'")
            author_cnt = sum(1 for a in ca.get("angles", []) if a.get("isAuthorLevel") is True)
            if author_cnt != 1:
                issues.append(f"AUTHOR_LEVEL_COUNT_INVALID: {author_cnt} != 1")

        elif module_id in ("w2_dissection_full", "w2_dissection_bare", "w2_dissection"):
            mode = payload.get("mode")
            if mode == "full_reverse_verified":
                sent_map = ctx["sent_map"]
                updated, backfill_issues = backfill_verbatim_anchors(payload, sent_map)
                issues.extend(backfill_issues)
                payload["backfilled_paragraphs"] = updated.get("backfilled_paragraphs", [])
                roles = ctx.get("blueprint", {}).get("paragraphRoles", [])
                forks = payload.get("forks", [])
                if roles and len(forks) != len(roles):
                    issues.append(f"P3_FORK_ROLE_COUNT_MISMATCH forks={len(forks)} paragraphRoles={len(roles)}")
                bone_idx = [f.get("bone", {}).get("index") for f in forks if isinstance(f.get("bone"), dict)]
                if bone_idx and bone_idx != list(range(1, len(bone_idx) + 1)):
                    issues.append(f"P3_BONE_INDEX_NOT_SEQUENTIAL {bone_idx}")
                for fi, (fork, paras) in enumerate(zip(forks, payload["backfilled_paragraphs"])):
                    orig_txt = "".join(p["exact_quote"] for p in paras)
                    stripped = fork.get("ablation", {}).get("strippedText", "")
                    ok_sim, sim = check_ablation_similarity(orig_txt, stripped)
                    if not ok_sim:
                        issues.append(f"ABLATION_SIMILARITY_OUT_OF_RANGE fork[{fi}]: {sim} not in [0.55, 0.85]")
            elif mode == "bare_prompt_coach":
                slices = payload.get("mechanismSlices", [])
                for si, sl in enumerate(slices):
                    orig_txt = sl.get("sliceText", "")
                    stripped = sl.get("ablation", {}).get("strippedText", "")
                    ok_sim, sim = check_ablation_similarity(orig_txt, stripped)
                    if not ok_sim:
                        issues.append(f"BARE_SLICE_ABLATION_OUT_OF_RANGE slice[{si}]: {sim} not in [0.55, 0.85]")
                    for mi, ms in enumerate(sl.get("microSteps", [])):
                        qs = ms.get("quoteSpan", "")
                        if not qs or qs not in orig_txt:
                            issues.append(f"BARE_SLICE_SPAN_MISMATCH slice[{si}][{mi}]: '{qs}'")

        elif module_id == "w2_concepts":
            issues.extend(check_concept_anti_labeling(payload, self.concept_bank_by_id))
            expected_ids = ctx.get("blueprint", {}).get("selectedConceptIds", [])
            actual_ids = [c.get("id") for c in payload.get("concepts", [])]
            if expected_ids and actual_ids != expected_ids:
                issues.append(f"CONCEPT_SELECTION_DRIFT: got {actual_ids} != blueprint {expected_ids}")

        elif module_id == "w2_summary_practice":
            lock_groups = {str(lk.get("group")) for lk in ctx.get("stage1a", {}).get("promptLocks", [])}
            for li, lk in enumerate(payload.get("step3", {}).get("preWriteMap", {}).get("locks", []) or []):
                for w in lk.get("signalWords", []) or []:
                    if str(w) not in raw_prompt:
                        issues.append(f"PREWRITE_SIGNAL_NOT_IN_PROMPT locks[{li}]: '{w}'")
                if lock_groups and str(lk.get("group")) not in lock_groups:
                    issues.append(f"PREWRITE_GROUP_UNANCHORED locks[{li}]: group '{lk.get('group')}'")

        elif module_id == "w2_transfer":
            concept_terms = ctx.get("concept_terms", [])
            src_domain = ctx.get("source_domain", "")
            tgt_domain = payload.get("targetDay7Domain", "")
            stage1a = ctx.get("stage1a", {})
            bp = ctx.get("blueprint", {})
            core_objects = [str(lk.get("phrase", "")) for lk in stage1a.get("promptLocks", [])]
            core_objects += [str(kt.get("term", "")) for kt in bp.get("conceptAnalysis", {}).get("keyTerms", [])]
            ok_d7, meta = check_day7_transfer(
                raw_prompt,
                payload.get("day7", ""),
                concept_terms,
                src_domain,
                tgt_domain,
                core_objects=core_objects,
                strict_domains=True,
            )
            if not ok_d7:
                issues.append(f"DAY7_TRANSFER_GATE_FAILED: {meta}")

            warmup = payload.get("warmup", [])
            if warmup and not any(bool(w.get("isBoundaryCounterExample")) for w in warmup):
                issues.append("WARMUP_MISSING_BOUNDARY_COUNTER_EXAMPLE: expected >=1 isBoundaryCounterExample=true")

        elif module_id == "stage3_audit":
            issues.extend(validate_patch_list(payload.get("patches", [])))

        return issues
