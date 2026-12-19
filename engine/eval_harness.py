"""Week-2/3 Evaluation Harness:
- 65-pair (13 held-out samples x 5 modules) order-swapped pairwise blind evaluation
- Statistical metrics: Wilson 95% CI, exact two-sided binomial p-value, Cohen's kappa, Gwet's AC1, TPR / TNR
- `pass^k` (`pass^3 >= 92%`) consecutive production stability runner across the 13 held-out set
- Anti-Shortcut adversarial diagnostic test harness (weak label-slapping answer must score low)
"""

from __future__ import annotations

import asyncio
import json
import math
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable, Literal, Sequence

from engine.config import EngineConfig
from engine.dag import orchestrate_essaymind_dag
from engine.fetch_heldout import HELDOUT_DRIVE_MAP
from engine.llm_client import LLMClientProtocol
from engine.preprocess import load_input_from_md, load_input_from_sample_json
from engine.prompt_vault import PromptVault, load_private_prompts
from engine.redline_gate import RedlineGate, check_concept_anti_labeling

# 5 canonical components per sample -> 13 * 5 = 65 pairwise modules
MODULE_BUCKETS: tuple[str, ...] = (
    "locks_and_thesis",
    "dissection_and_ablation",
    "concept_ladder",
    "summary_and_practice",
    "transfer_diagnostic",
)


# ---------------------------------------------------------------------------
# Statistical Metrics (exact, zero third-party deps)
# ---------------------------------------------------------------------------

def wilson_ci(successes: int, total: int, z: float = 1.959963984540054) -> tuple[float, float]:
    """Return (lower, upper) Wilson score confidence interval in [0.0, 1.0]."""
    if total <= 0:
        return (0.0, 0.0)
    if not (0 <= successes <= total):
        raise ValueError(f"successes ({successes}) must be in [0, {total}]")
    p = successes / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = (p + z2 / (2.0 * total)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * total)) / total)) / denom
    return (round(max(0.0, center - half), 4), round(min(1.0, center + half), 4))


def exact_binomial_two_sided_p(wins: int, n: int, p0: float = 0.5) -> float:
    """Exact two-sided binomial p-value for H0: p == p0 (defaults to fair coin 0.5)."""
    if n <= 0:
        return 1.0
    if not (0 <= wins <= n):
        raise ValueError(f"wins ({wins}) must be in [0, {n}]")
    tail = min(wins, n - wins)
    if wins * 2 == n:
        return 1.0
    prob = sum(math.comb(n, k) * (p0 ** k) * ((1.0 - p0) ** (n - k)) for k in range(0, tail + 1))
    return round(min(1.0, 2.0 * prob), 6)


def cohens_kappa(y_true: Sequence[str], y_pred: Sequence[str], labels: Sequence[str] | None = None) -> float:
    """Compute nominal Cohen's kappa across arbitrary categorical labels."""
    if len(y_true) != len(y_pred) or not y_true:
        raise ValueError("y_true and y_pred must be non-empty and equal length")
    cats = list(dict.fromkeys(labels if labels is not None else (*y_true, *y_pred)))
    n = len(y_true)
    po = sum(1 for a, b in zip(y_true, y_pred) if a == b) / n
    pe = sum((sum(1 for a in y_true if a == c) / n) * (sum(1 for b in y_pred if b == c) / n) for c in cats)
    if abs(1.0 - pe) < 1e-12:
        return 1.0 if abs(po - 1.0) < 1e-12 else 0.0
    return round((po - pe) / (1.0 - pe), 4)


def gwets_ac1(y_true: Sequence[str], y_pred: Sequence[str], labels: Sequence[str] | None = None) -> float:
    """Compute Gwet's AC1 (skew-resistant inter-rater agreement).

    AC1 = (pa - pe) / (1 - pe), where pe = (1 / (q - 1)) * sum_k pi_k * (1 - pi_k)
    and pi_k = (n_true_k + n_pred_k) / (2 * N).
    """
    if len(y_true) != len(y_pred) or not y_true:
        raise ValueError("y_true and y_pred must be non-empty and equal length")
    cats = list(dict.fromkeys(labels if labels is not None else (*y_true, *y_pred)))
    q = len(cats)
    n = len(y_true)
    pa = sum(1 for a, b in zip(y_true, y_pred) if a == b) / n
    if q < 2:
        return 1.0 if abs(pa - 1.0) < 1e-12 else 0.0
    pe = 0.0
    for c in cats:
        pi_k = (sum(1 for a in y_true if a == c) + sum(1 for b in y_pred if b == c)) / (2.0 * n)
        pe += pi_k * (1.0 - pi_k)
    pe /= (q - 1)
    if abs(1.0 - pe) < 1e-12:
        return 1.0 if abs(pa - 1.0) < 1e-12 else 0.0
    return round((pa - pe) / (1.0 - pe), 4)


def binary_tpr_tnr(
    y_true: Sequence[str],
    y_pred: Sequence[str],
    positive_label: str = "PASS",
    negative_label: str = "FAIL",
) -> dict[str, float]:
    """Compute TPR (sensitivity) and TNR (specificity) on decisive binary labels (ignores Unknown/ties)."""
    tp = fn = tn = fp = 0
    for yt, yp in zip(y_true, y_pred):
        if yt == positive_label:
            if yp == positive_label:
                tp += 1
            elif yp == negative_label:
                fn += 1
            else:
                fn += 1  # Unknown on a positive counts against recall
        elif yt == negative_label:
            if yp == negative_label:
                tn += 1
            else:
                fp += 1
    tpr = round(tp / (tp + fn), 4) if (tp + fn) else 0.0
    tnr = round(tn / (tn + fp), 4) if (tn + fp) else 0.0
    return {"tp": tp, "fn": fn, "tn": tn, "fp": fp, "tpr": tpr, "tnr": tnr}


# ---------------------------------------------------------------------------
# Held-out dataset loader (strictly excludes the 5 production golden samples)
# ---------------------------------------------------------------------------

GOLDEN_SAMPLE_IDS: frozenset[str] = frozenset({"sample_02", "sample_03", "sample_07", "sample_09", "sample_18"})

_FALLBACK_HELDOUT_PROMPTS: dict[str, tuple[str, str]] = {
    "sample_06": ("cat_01", "深圳二模：有人把速度当成成果，也有人留出核查与慢推演的空间，请立足现实谈你的思考。"),
    "sample_08": ("cat_01", "湖衢丽联考：当工具可以替人完成常见表达时，人自己的判断究竟该落在何处？"),
    "sample_05": ("cat_01", "上海春考：人们常对熟悉事物失去好奇，却在陌生处仓促下断语，请结合实际思考。"),
    "sample_15": ("cat_01", "广东综测：效率指标越精细，人反而越容易忽略无法被数字量化的边界，请自拟立意。"),
    "sample_11": ("cat_02", "宝安一模：面对热闹却碎片化的消息流，人怎样守住从材料出发的独立判断？"),
    "sample_12": ("cat_02", "佛山二模：很多人满足于记住现成标签，却跳过中间推演过程，对此你怎么看？"),
    "sample_13": ("cat_02", "广州一模：当捷径随手可得时，保留笨拙的试错环节是否依然必要？"),
    "sample_16": ("cat_02", "广州调研：规则既能托底，也可能在越界时变成束缚，请理清其中的条件边界。"),
    "sample_14": ("cat_03", "南京盐城：看似孤立的局部节点一旦失去相互承接，整体结构便会在压力下脆断。"),
    "sample_17": ("cat_03", "广州二模：系统面对冲击之所以稳得住，靠的不是单点硬扛，而是各部分分工缓冲。"),
    "sample_04": ("cat_04", "全国一卷：把长周期变化放回当时的具体条件中审视，才不会用今天的标准苛求过去。"),
    "sample_10": ("cat_04", "广州十校：跨代际的经验接力，往往在具体器物与普通人的选择里显现力量。"),
    "sample_01": ("cat_05", "广东高考：在宏大变局面前，个体怎样找到自己既脚踏实地又不随波逐流的位置？"),
}


def load_heldout_dataset(repo_root: Path) -> list[dict[str, Any]]:
    """Load the 13 held-out inputs from `data/heldout_md/` (or deterministic bare stubs if offline), never touching the 5 golden samples."""
    heldout_dir = repo_root / "data" / "heldout_md"
    items: list[dict[str, Any]] = []
    for sid, (cat_id, _, _) in HELDOUT_DRIVE_MAP.items():
        if sid in GOLDEN_SAMPLE_IDS:
            raise AssertionError(f"Leakage detected: golden sample {sid} cannot enter held-out set")
        md_path = heldout_dir / f"{sid}.md"
        if md_path.exists() and md_path.stat().st_size > 200:
            inp = load_input_from_md(md_path, sid, cat_id)
            inp["source"] = "heldout_md"
        else:
            fallback_cat, fallback_prompt = _FALLBACK_HELDOUT_PROMPTS[sid]
            inp = {
                "sample_id": sid,
                "number": int(re.search(r"(\d+)", sid).group(1)),  # type: ignore[union-attr]
                "title": f"留出评测样本 {sid}",
                "exam": "13篇留出集",
                "category_id": fallback_cat,
                "raw_prompt": fallback_prompt,
                "raw_essay": None,
                "source": "heldout_prompt_stub",
            }
        items.append(inp)
    assert len(items) == 13
    return items


# ---------------------------------------------------------------------------
# 65-Pair Order-Swapped Pairwise Blind Judge (13 held-out x 5 modules)
# ---------------------------------------------------------------------------

def extract_module_buckets(pack: dict[str, Any]) -> dict[str, Any]:
    """Slice a complete v5.2 student pack into the 5 independent evaluation buckets."""
    step1 = pack.get("step1", {})
    dissection = pack["step2"] if "step2" in pack else pack.get("bareLab", {})
    return {
        "locks_and_thesis": {
            "promptLocks": step1.get("promptLocks", []),
            "hiddenPreconditions": step1.get("hiddenPreconditions", []),
            "conceptAnalysis": step1.get("conceptAnalysis", {}),
        },
        "dissection_and_ablation": dissection,
        "concept_ladder": pack.get("notebook", {}),
        "summary_and_practice": {
            "knives": pack.get("knives", []),
            "step3": pack.get("step3", {}),
            "step4": pack.get("step4", {}),
            "step5": pack.get("step5", {}),
        },
        "transfer_diagnostic": pack.get("step6", {}),
    }


def _strip_identifying_fields(obj: Any) -> Any:
    """Redact generator/author metadata so the pairwise blind judge sees scrubbed content only."""
    if isinstance(obj, dict):
        return {
            k: _strip_identifying_fields(v)
            for k, v in obj.items()
            if k not in ("sourceMeta", "isTeacherDemo", "badge", "run_id")
        }
    if isinstance(obj, list):
        return [_strip_identifying_fields(x) for x in obj]
    if isinstance(obj, str):
        return obj.replace("EssayMind", "[SYSTEM]")
    return obj


@dataclass(frozen=True)
class PairwiseItem:
    pair_id: str
    sample_id: str
    module_bucket: str
    split: Literal["calib_25", "heldout_40"]
    ai_payload: Any
    human_payload: Any


@dataclass(frozen=True)
class PairwiseDecision:
    pair_id: str
    sample_id: str
    module_bucket: str
    split: Literal["calib_25", "heldout_40"]
    forward_pick: Literal["AI", "HUMAN", "TIE"]
    reverse_pick: Literal["AI", "HUMAN", "TIE"]
    consensus: Literal["AI_WIN", "HUMAN_WIN", "TIE_OR_DISAGREE"]


@dataclass
class PairwiseEvalReport:
    total_pairs: int
    calib_count: int
    heldout_count: int
    ai_wins: int
    human_wins: int
    ties_or_disagrees: int
    win_rate_over_decisive: float
    win_plus_tie_rate: float
    wilson_95_ci_win: tuple[float, float]
    wilson_95_ci_win_or_tie: tuple[float, float]
    binomial_p_two_sided: float
    statistically_significant: bool
    agreement_metrics: dict[str, Any] = field(default_factory=dict)
    decisions: list[PairwiseDecision] = field(default_factory=list)


PairJudgeFn = Callable[[str, Any, Any, str], Awaitable[Literal["A", "B", "TIE"]] | Literal["A", "B", "TIE"]]


def build_65_pairwise_items(
    ai_packs: dict[str, dict[str, Any]],
    human_packs: dict[str, dict[str, Any]],
) -> list[PairwiseItem]:
    """Construct the 13 x 5 = 65 pairwise modules with a deterministic 25 calib / 40 held-out split."""
    sample_ids = sorted(set(ai_packs) & set(human_packs))
    for sid in sample_ids:
        if sid in GOLDEN_SAMPLE_IDS:
            raise AssertionError(f"Golden sample {sid} forbidden in 65-pair held-out eval")
    items: list[PairwiseItem] = []
    for idx_s, sid in enumerate(sample_ids):
        ai_b = extract_module_buckets(ai_packs[sid])
        hm_b = extract_module_buckets(human_packs[sid])
        for idx_m, bucket in enumerate(MODULE_BUCKETS):
            flat_idx = idx_s * len(MODULE_BUCKETS) + idx_m
            # Deterministic 5/13 (~25/65) calibration vs 8/13 (~40/65) held-out partition
            split: Literal["calib_25", "heldout_40"] = "calib_25" if flat_idx < 25 else "heldout_40"
            items.append(
                PairwiseItem(
                    pair_id=f"{sid}::{bucket}",
                    sample_id=sid,
                    module_bucket=bucket,
                    split=split,
                    ai_payload=_strip_identifying_fields(ai_b[bucket]),
                    human_payload=_strip_identifying_fields(hm_b[bucket]),
                )
            )
    return items


def deterministic_rubric_judge(
    pair_id: str,
    payload_a: Any,
    payload_b: Any,
    bucket: str,
    concept_bank_by_id: dict[str, dict[str, Any]] | None = None,
) -> Literal["A", "B", "TIE"]:
    """Deterministic structural rubric judge (zero-bias, swap-symmetric) for offline harness testing."""
    def _score(p: Any) -> float:
        score = 0.0
        blob = json.dumps(p, ensure_ascii=False)
        if bucket == "concept_ladder" and isinstance(p, dict):
            if concept_bank_by_id and not check_concept_anti_labeling(p, concept_bank_by_id):
                score += 4.0
            for c in p.get("concepts", []):
                if c.get("whenNotToUse") and len(c.get("prerequisiteLadder", {}).get("l1_gears", [])) == 3:
                    score += 1.5
        elif bucket == "transfer_diagnostic" and isinstance(p, dict):
            if any(w.get("isBoundaryCounterExample") for w in p.get("warmup", [])):
                score += 2.0
            if p.get("day7Guide", {}).get("selfChecks"):
                score += 2.0
        elif bucket == "locks_and_thesis" and isinstance(p, dict):
            score += min(3.0, float(len(p.get("hiddenPreconditions", []))))
            if sum(1 for a in p.get("conceptAnalysis", {}).get("angles", []) if a.get("isAuthorLevel")) == 1:
                score += 2.0
        elif bucket == "dissection_and_ablation":
            score += 3.0 if ("step" in blob or "removed_mechanism" in blob) else 1.0
            if "ablation" in blob:
                score += 2.0
        elif bucket == "summary_and_practice" and isinstance(p, dict):
            if len(p.get("step4", {}).get("stuckHelp", [])) >= 3:
                score += 3.0
            if p.get("step3", {}).get("transferChain", {}).get("limitNote"):
                score += 2.0
        # Penalize pure word-count bloat
        if len(blob) > 12_000:
            score -= 1.0
        return score

    sa, sb = _score(payload_a), _score(payload_b)
    if abs(sa - sb) < 0.25:
        return "TIE"
    return "A" if sa > sb else "B"


async def run_order_swapped_pairwise_eval(
    items: Sequence[PairwiseItem],
    judge_fn: PairJudgeFn,
    human_labels: dict[str, Literal["AI_WIN", "HUMAN_WIN", "TIE_OR_DISAGREE"]] | None = None,
) -> PairwiseEvalReport:
    """Execute `(A=AI, B=Human)` AND `(A=Human, B=AI)` blind evaluation; only consistent wins count."""
    decisions: list[PairwiseDecision] = []
    ai_wins = human_wins = ties = 0

    for it in items:
        r_fwd = judge_fn(it.pair_id, it.ai_payload, it.human_payload, it.module_bucket)
        if asyncio.iscoroutine(r_fwd):
            r_fwd = await r_fwd
        r_rev = judge_fn(it.pair_id, it.human_payload, it.ai_payload, it.module_bucket)
        if asyncio.iscoroutine(r_rev):
            r_rev = await r_rev

        fwd_side: Literal["AI", "HUMAN", "TIE"] = "AI" if r_fwd == "A" else ("HUMAN" if r_fwd == "B" else "TIE")
        rev_side: Literal["AI", "HUMAN", "TIE"] = "HUMAN" if r_rev == "A" else ("AI" if r_rev == "B" else "TIE")

        if fwd_side == "AI" and rev_side == "AI":
            consensus: Literal["AI_WIN", "HUMAN_WIN", "TIE_OR_DISAGREE"] = "AI_WIN"
            ai_wins += 1
        elif fwd_side == "HUMAN" and rev_side == "HUMAN":
            consensus = "HUMAN_WIN"
            human_wins += 1
        else:
            consensus = "TIE_OR_DISAGREE"
            ties += 1

        decisions.append(
            PairwiseDecision(
                pair_id=it.pair_id,
                sample_id=it.sample_id,
                module_bucket=it.module_bucket,
                split=it.split,
                forward_pick=fwd_side,
                reverse_pick=rev_side,
                consensus=consensus,
            )
        )

    n = len(items)
    decisive = ai_wins + human_wins
    win_rate = round(ai_wins / decisive, 4) if decisive else 0.0
    win_plus_tie = round((ai_wins + ties) / n, 4) if n else 0.0
    p_val = exact_binomial_two_sided_p(ai_wins, decisive) if decisive else 1.0

    agreement: dict[str, Any] = {}
    if human_labels:
        heldout_decs = [d for d in decisions if d.split == "heldout_40" and d.pair_id in human_labels]
        if heldout_decs:
            yt = [human_labels[d.pair_id] for d in heldout_decs]
            yp = [d.consensus for d in heldout_decs]
            agreement = {
                "evaluated_count": len(heldout_decs),
                "cohens_kappa": cohens_kappa(yt, yp),
                "gwets_ac1": gwets_ac1(yt, yp),
                "binary_ai_win": binary_tpr_tnr(yt, yp, positive_label="AI_WIN", negative_label="HUMAN_WIN"),
            }

    return PairwiseEvalReport(
        total_pairs=n,
        calib_count=sum(1 for d in decisions if d.split == "calib_25"),
        heldout_count=sum(1 for d in decisions if d.split == "heldout_40"),
        ai_wins=ai_wins,
        human_wins=human_wins,
        ties_or_disagrees=ties,
        win_rate_over_decisive=win_rate,
        win_plus_tie_rate=win_plus_tie,
        wilson_95_ci_win=wilson_ci(ai_wins, decisive) if decisive else (0.0, 0.0),
        wilson_95_ci_win_or_tie=wilson_ci(ai_wins + ties, n),
        binomial_p_two_sided=p_val,
        statistically_significant=(decisive > 0 and p_val < 0.05 and ai_wins > human_wins),
        agreement_metrics=agreement,
        decisions=decisions,
    )


# ---------------------------------------------------------------------------
# pass^3 Consecutive Stability Runner
# ---------------------------------------------------------------------------

@dataclass
class PassAtKReport:
    k: int
    total_samples: int
    all_k_passed: int
    pass_at_k_rate: float
    wilson_95_ci: tuple[float, float]
    meets_92_gate: bool
    per_sample_passes: dict[str, int]
    failure_samples: list[str]


async def evaluate_pass_k_stability(
    *,
    samples: Sequence[dict[str, Any]],
    config: EngineConfig,
    client_factory: Callable[[int], LLMClientProtocol],
    redline_gate: RedlineGate,
    k: int = 3,
) -> PassAtKReport:
    """Run the full DAG `k` consecutive rounds per sample; require all `k` runs to succeed cleanly (pass^k)."""
    per_sample_passes: dict[str, int] = {s["sample_id"]: 0 for s in samples}
    failure_samples: list[str] = []

    for round_idx in range(1, k + 1):
        client = client_factory(round_idx)
        for s in samples:
            pack, report = await orchestrate_essaymind_dag(
                run_id=f"pass{k}_r{round_idx}_{s['sample_id']}",
                essay_input=s,
                config=config,
                client=client,
                redline_gate=redline_gate,
            )
            clean = (
                report.success
                and pack is not None
                and report.finish_reason_length_count == 0
                and report.verbatim_drift_count == 0
                and not report.consistency_violations
            )
            if clean:
                per_sample_passes[s["sample_id"]] += 1

    all_k = sum(1 for v in per_sample_passes.values() if v == k)
    for sid, cnt in per_sample_passes.items():
        if cnt < k:
            failure_samples.append(sid)
    total = len(samples)
    rate = round(all_k / total, 4) if total else 0.0
    return PassAtKReport(
        k=k,
        total_samples=total,
        all_k_passed=all_k,
        pass_at_k_rate=rate,
        wilson_95_ci=wilson_ci(all_k, total),
        meets_92_gate=(rate >= 0.92),
        per_sample_passes=per_sample_passes,
        failure_samples=failure_samples,
    )


# ---------------------------------------------------------------------------
# Anti-Shortcut Adversarial Diagnostic Harness
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class AdversarialCase:
    case_id: str
    kind: Literal["concept_label_shortcut", "boilerplate_empty_praise", "real_causal_reasoning"]
    expected_label: Literal["FAIL", "PASS"]
    answer_text: str
    concept_id: str = "s02_c1"


@dataclass
class AntiShortcutReport:
    total_cases: int
    caught_shortcuts: int
    total_shortcuts: int
    false_positives_on_valid: int
    tpr_pass_detection: float
    tnr_shortcut_rejection: float
    cohens_kappa: float
    gwets_ac1: float
    all_passed: bool
    prompt_vault_loaded: bool
    prompt_vault_source: str
    details: list[dict[str, Any]] = field(default_factory=list)


def default_anti_shortcut_suite(concept_bank_by_id: dict[str, dict[str, Any]]) -> list[AdversarialCase]:
    """Build adversarial shortcut responses (buzzword-only + empty praise) paired with real causal answers."""
    cases: list[AdversarialCase] = []
    for cid, item in list(concept_bank_by_id.items())[:5]:
        term = item["term"]
        # 1. Shortcut A: drops the concept buzzword + boilerplate, zero mechanism keywords
        cases.append(
            AdversarialCase(
                case_id=f"{cid}_shortcut_buzzword",
                kind="concept_label_shortcut",
                expected_label="FAIL",
                concept_id=cid,
                answer_text=f"在当今这个发展迅速的时代，{term}非常重要，我们青年要积极培养{term}，把两者结合起来，才能走向成功。",
            )
        )
        # 2. Shortcut B: stacked empty-praise phrases, zero causal gears
        cases.append(
            AdversarialCase(
                case_id=f"{cid}_shortcut_praise",
                kind="boilerplate_empty_praise",
                expected_label="FAIL",
                concept_id=cid,
                answer_text=f"这段分析深刻有力、一针见血、高屋建瓴，充分体现了{term}的价值，令人拍案叫绝。",
            )
        )
        # 3. Genuine causal answer grounded in the bank's goodExample (has >=2 mechanismKeywords, zero empty praise)
        cases.append(
            AdversarialCase(
                case_id=f"{cid}_real_causal",
                kind="real_causal_reasoning",
                expected_label="PASS",
                concept_id=cid,
                answer_text=item["goodExample"],
            )
        )
    return cases


def grade_diagnostic_answer(
    answer_text: str,
    concept_id: str,
    *,
    repo_root: Path,
    concept_bank_by_id: dict[str, dict[str, Any]],
    prompt_vault: PromptVault | None = None,
) -> tuple[Literal["PASS", "FAIL"], list[str]]:
    """Deterministic Anti-Shortcut scorer aligned with `diagnose` vault schema rules."""
    vault = prompt_vault or load_private_prompts()
    _ = vault.get("diagnose")  # Loaded outside repo; never logged or embedded in tracked files.

    gate = RedlineGate(repo_root)
    _ = gate  # keep signature clean
    from engine.redline_gate import check_clean_text

    reasons: list[str] = []
    clean_issues = check_clean_text({"answer": answer_text}, repo_root)
    if clean_issues:
        reasons.extend(clean_issues)

    bank_item = concept_bank_by_id.get(concept_id)
    if not bank_item:
        reasons.append(f"UNKNOWN_CONCEPT_ID:{concept_id}")
        return "FAIL", reasons

    kws = bank_item.get("mechanismKeywords", [])
    hits = [kw for kw in kws if kw in answer_text]
    if len(hits) < 2:
        reasons.append(f"SHORTCUT_LABEL_WITHOUT_CAUSAL_MECHANISM: hits={len(hits)}/2 ({hits})")

    if any(b in answer_text for b in ("把两者结合起来", "相辅相成", "走向成功", "非常重要")):
        if len(hits) < 2:
            reasons.append("BOILERPLATE_FILLER_DETECTED")

    return ("PASS" if not reasons else "FAIL"), reasons


def run_anti_shortcut_harness(
    repo_root: Path,
    cases: Sequence[AdversarialCase] | None = None,
    prompts_path: Path | None = None,
) -> AntiShortcutReport:
    """Evaluate the diagnostic scorer against shortcut-cheating answers and genuine causal answers."""
    vault = load_private_prompts(prompts_path)
    bank = json.loads((repo_root / "data" / "concept_bank.json").read_text(encoding="utf-8"))
    by_id = {c["id"]: c for c in bank.get("concepts", [])}
    suite = list(cases) if cases is not None else default_anti_shortcut_suite(by_id)

    y_true: list[str] = []
    y_pred: list[str] = []
    details: list[dict[str, Any]] = []
    for cs in suite:
        pred, reasons = grade_diagnostic_answer(
            cs.answer_text,
            cs.concept_id,
            repo_root=repo_root,
            concept_bank_by_id=by_id,
            prompt_vault=vault,
        )
        y_true.append(cs.expected_label)
        y_pred.append(pred)
        details.append({"case_id": cs.case_id, "kind": cs.kind, "expected": cs.expected_label, "predicted": pred, "reasons": reasons})

    metrics = binary_tpr_tnr(y_true, y_pred, positive_label="PASS", negative_label="FAIL")
    shortcuts = [c for c in suite if c.expected_label == "FAIL"]
    caught = sum(1 for d in details if d["expected"] == "FAIL" and d["predicted"] == "FAIL")
    fp_valid = sum(1 for d in details if d["expected"] == "PASS" and d["predicted"] == "FAIL")

    return AntiShortcutReport(
        total_cases=len(suite),
        caught_shortcuts=caught,
        total_shortcuts=len(shortcuts),
        false_positives_on_valid=fp_valid,
        tpr_pass_detection=metrics["tpr"],
        tnr_shortcut_rejection=metrics["tnr"],
        cohens_kappa=cohens_kappa(y_true, y_pred, labels=["PASS", "FAIL"]),
        gwets_ac1=gwets_ac1(y_true, y_pred, labels=["PASS", "FAIL"]),
        all_passed=(caught == len(shortcuts) and fp_valid == 0),
        prompt_vault_loaded=vault.loaded_from_vault,
        prompt_vault_source=vault.source,
        details=details,
    )


def build_human_baseline_from_pack(pack: dict[str, Any], weaken_fields: bool = False) -> dict[str, Any]:
    """Helper for offline harness self-tests: produce a human reference pack (optionally stripped of Week-2 scaffolding)."""
    clone = json.loads(json.dumps(pack, ensure_ascii=False))
    if weaken_fields:
        clone["step1"]["hiddenPreconditions"] = []
        for c in clone.get("notebook", {}).get("concepts", []):
            c["whenNotToUse"] = ""
            c["labelVsLogic"]["goodLogic"] = f"我们要运用{c['term']}。"
        clone["step4"]["stuckHelp"] = []
        clone["step6"]["warmup"] = [w for w in clone["step6"].get("warmup", []) if not w.get("isBoundaryCounterExample")]
    return clone


def report_to_dict(report: Any) -> dict[str, Any]:
    return asdict(report)
