"""Week-2/3 Harness tests: lock immutability, Stage 3 4-point audit, /modules/* patch guard,
hardened RedlineGate (anti-labeling, quote fabrication, Day-7 transfer), pass^3, 65-pair blind eval,
statistical metrics (Wilson CI, Cohen's kappa, Gwet's AC1), Anti-Shortcut harness, and private prompt vault.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from engine.config import load_config
from engine.consistency import (
    LockMutationError,
    assert_lock_integrity,
    check_stage1a_lock_immutability,
    freeze_stage1a,
    run_four_point_consistency_audit,
)
from engine.dag import orchestrate_essaymind_dag
from engine.eval_harness import (
    AdversarialCase,
    binary_tpr_tnr,
    build_65_pairwise_items,
    build_human_baseline_from_pack,
    cohens_kappa,
    deterministic_rubric_judge,
    evaluate_pass_k_stability,
    exact_binomial_two_sided_p,
    gwets_ac1,
    load_heldout_dataset,
    run_anti_shortcut_harness,
    run_order_swapped_pairwise_eval,
    wilson_ci,
)
from engine.llm_client import MockDeterministicClient
from engine.patch_guard import PatchRejected, apply_json_patch, validate_patch_list, validate_patch_path
from engine.preprocess import load_input_from_sample_json
from engine.prompt_vault import load_private_prompts
from engine.redline_gate import RedlineGate, check_concept_anti_labeling, check_quote_fabrication
from engine.schemas import ConsistencyAuditOutput
from engine.text_metrics import check_day7_transfer, concept_term_parts

REPO_ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# 1. Stage 1a -> 1b Lock Immutability & /modules/* JSON Patch Whitelist
# ---------------------------------------------------------------------------

def test_stage1a_lock_immutability_and_freeze():
    stage1a = {
        "promptLocks": [
            {"phrase": "乡土社会", "group": "time", "groupLabel": "限定前提", "unlock": "说明前提"},
            {"phrase": "弱关系", "group": "actor", "groupLabel": "对象视角", "unlock": "说明对象"},
        ]
    }
    frozen, fp = freeze_stage1a(stage1a)
    assert_lock_integrity(frozen, fp, "unit")

    # Mutating frozen payload raises LockMutationError
    tampered = json.loads(json.dumps(frozen, ensure_ascii=False))
    tampered["promptLocks"][0]["phrase"] = "篡改"
    with pytest.raises(LockMutationError):
        assert_lock_integrity(tampered, fp, "unit_tampered")

    # Dropping, swapping, injecting, or blank notes in Stage 1b are all caught
    assert check_stage1a_lock_immutability(
        stage1a,
        {
            "lockedLockRefinements": [
                {"phrase": "乡土社会", "refinement_note": "注1"},
                {"phrase": "弱关系", "refinement_note": "注2"},
            ]
        },
    ) == []
    errs_inject = check_stage1a_lock_immutability(
        stage1a,
        {
            "lockedLockRefinements": [
                {"phrase": "乡土社会", "refinement_note": "注1"},
                {"phrase": "弱关系", "refinement_note": "注2"},
                {"phrase": "新造词", "refinement_note": "注3"},
            ]
        },
    )
    assert any("LOCK_INJECTION_FORBIDDEN" in e for e in errs_inject)


def test_agui_patch_guard_strict_whitelist():
    assert validate_patch_path("/modules/step1_blueprint/lockedLockRefinements/0/refinement_note").startswith("/modules/")
    assert validate_patch_path("/modules/summary_practice/step4/stuckHelp/0/hint").startswith("/modules/")

    bad_paths = [
        "/user/quota",
        "/membership/tier",
        "/modules/../user/quota",
        "/modules/%2e%2e/user/quota",
        "/modules/notebook/__proto__/polluted",
        "/modules/step1_locks/promptLocks/0/phrase",  # Stage 1a immutable
        "/modules/step1_blueprint/lockedLockRefinements/0/phrase",  # Lock phrase immutable
        "/modules/step2_dissection/forks/0/sentence_ids",  # Verbatim anchor protected
        "/modules/step1_blueprint/selectedConceptIds/0",  # Closed-set bank ID protected
        "/modules/unknown_module/foo",
        "/modules/notebook",  # Whole-module overwrite forbidden
    ]
    for bp in bad_paths:
        with pytest.raises(PatchRejected):
            validate_patch_path(bp)
        with pytest.raises(ValidationError):
            ConsistencyAuditOutput(verdict="PATCHED", patches=[{"op": "replace", "path": bp, "value": "x"}])

    # Atomic apply_json_patch on valid path + rollback on error
    doc = {"modules": {"step1_blueprint": {"lockedLockRefinements": [{"phrase": "A", "refinement_note": "old"}]}}}
    patched = apply_json_patch(
        doc,
        [{"op": "replace", "path": "/modules/step1_blueprint/lockedLockRefinements/0/refinement_note", "value": "new"}],
    )
    assert patched["modules"]["step1_blueprint"]["lockedLockRefinements"][0]["refinement_note"] == "new"
    assert doc["modules"]["step1_blueprint"]["lockedLockRefinements"][0]["refinement_note"] == "old"
    assert validate_patch_list([{"op": "remove", "path": "/modules/notebook/intro", "value": "x"}])


def test_dag_stage3_valid_patch_and_fault_recovery():
    cfg = load_config(REPO_ROOT, mode="mock")
    gate = RedlineGate(REPO_ROOT)
    inp = load_input_from_sample_json(REPO_ROOT / "data" / "samples" / "sample_02.json")

    # 1. Valid Stage 3 patch is applied & reflected in report and assembled pack
    events: list[dict] = []
    client_valid = MockDeterministicClient(REPO_ROOT, inject_faults={"stage3_audit": "valid_patch"})
    pack, report = asyncio.run(
        orchestrate_essaymind_dag(
            run_id="wk2_s3_valid",
            essay_input=inp,
            config=cfg,
            client=client_valid,
            redline_gate=gate,
            event_callback=lambda ev: events.append(ev),
        )
    )
    assert report.success is True
    assert report.audit_verdict == "PATCHED"
    assert report.audit_patch_count == 1
    assert report.consistency_violations == []
    assert any(ev.get("path") == "/modules/step1_blueprint/lockedLockRefinements/0/refinement_note" for ev in events)

    # 2. Malicious /modules/step1_locks patch triggers Stage 3 retry & recovers cleanly (also tests legacy Stage 1a->1b lock_override)
    client_bad = MockDeterministicClient(
        REPO_ROOT,
        inject_faults={
            "stage1b_blueprint": "lock_override",
            "stage3_audit": "lock_patch",
        },
    )
    pack2, report2 = asyncio.run(
        orchestrate_essaymind_dag(
            run_id="wk2_s3_recover",
            essay_input=inp,
            config=replace(cfg, unified_stage1=False),
            client=client_bad,
            redline_gate=gate,
        )
    )
    assert report2.success is True
    assert report2.localized_retry_recovered >= 2


def test_four_point_consistency_audit_catches_cross_module_drift():
    cfg = load_config(REPO_ROOT, mode="mock")
    gate = RedlineGate(REPO_ROOT)
    inp = load_input_from_sample_json(REPO_ROOT / "data" / "samples" / "sample_02.json")

    # Capture real modules via event callback
    captured: dict[str, dict] = {}
    asyncio.run(
        orchestrate_essaymind_dag(
            run_id="wk2_audit_probe",
            essay_input=inp,
            config=cfg,
            client=MockDeterministicClient(REPO_ROOT),
            redline_gate=gate,
            event_callback=lambda ev: captured.__setitem__(ev["path"].split("/")[2], ev["value"])
            if ev["path"].startswith("/modules/") and len(ev["path"].split("/")) == 3
            else None,
        )
    )
    assert run_four_point_consistency_audit(
        captured, raw_prompt=inp["raw_prompt"], mode="full_reverse_verified", concept_bank_by_id=gate.concept_bank_by_id
    ) == []

    # Break P2 (practice term not in notebook) + P3 (fork count mismatch)
    broken = json.loads(json.dumps(captured, ensure_ascii=False))
    broken["summary_practice"]["step4"]["suggestedTerms"].append("莫须有概念")
    broken["step2_dissection"]["forks"].pop()
    errs = run_four_point_consistency_audit(
        broken, raw_prompt=inp["raw_prompt"], mode="full_reverse_verified", concept_bank_by_id=gate.concept_bank_by_id
    )
    assert any(e.startswith("P2_PRACTICE_TERM_NOT_IN_NOTEBOOK") for e in errs)
    assert any(e.startswith("P3_FORK_ROLE_COUNT_MISMATCH") for e in errs)


# ---------------------------------------------------------------------------
# 2. Hardened RedlineGate: Anti-Labeling, Quote Fabrication, Day-7 Compound Split
# ---------------------------------------------------------------------------

def test_hardened_redline_gate_quote_anti_labeling_and_day7():
    gate = RedlineGate(REPO_ROOT)

    # 2a. Quote fabrication & fabricated statistic check
    fake_quote_errs = check_quote_fabrication(
        {
            "analysis": '鲁迅曾经说过："世上本没有效率，走的人多了便成了捷径。"',
            "note": "调查显示92.4%的高中生都存在这个问题。",
        },
        repo_root=REPO_ROOT,
        source_corpus="原题材料里没有任何调查数据。",
    )
    assert any("UNVERIFIED_CITATION" in e for e in fake_quote_errs)
    assert any("UNVERIFIED_STATISTIC" in e for e in fake_quote_errs)

    # Verified against source_corpus passes with zero issues
    grounded_errs = check_quote_fabrication(
        {"analysis": '作者写道："熟人社会里的默契正在消逝。"'},
        repo_root=REPO_ROOT,
        source_corpus="正文中明确写道：熟人社会里的默契正在消逝。",
    )
    assert grounded_errs == []

    # 2b. Concept anti-labeling requires >=2 mechanismKeywords in BOTH goodLogic AND usageSentence
    usage_only_label = {
        "concepts": [
            {
                "id": "s02_c1",
                "term": "乡土社会 vs 弱关系社会",
                "whenNotToUse": "不适用于纯自然物理题。",
                "prerequisiteLadder": {"l0_lifeAnchor": "锚点", "l1_gears": ["a", "b", "c"], "l2_examUsage": "用句"},
                "labelVsLogic": {"badLabel": "空喊", "goodLogic": "熟人与陌生人之间的处境落差放大导致误解。"},
                "usageSentence": "我们要学会运用这个高级概念来写作文。",
            }
        ]
    }
    errs = check_concept_anti_labeling(usage_only_label, gate.concept_bank_by_id)
    assert any("CONCEPT_USAGE_LABELING_SUSPECTED" in e for e in errs)

    # 2c. Compound concept split fixes Week-1 `vs` bug: "弱关系社会" must be caught as leak!
    parts = concept_term_parts("乡土社会 vs 弱关系社会")
    assert "乡土社会" in parts and "弱关系社会" in parts
    ok_leak, meta_leak = check_day7_transfer(
        "熟人社区遇到陌生访客怎么办？",
        "某校园音乐节允许学生自由组队演出，但在弱关系社会里大家反而怯场。",
        ["乡土社会 vs 弱关系社会"],
        "公共治理",
        "艺术",
        strict_domains=True,
    )
    assert ok_leak is False
    assert "弱关系社会" in meta_leak["concept_leaks"]

    # DAG retry recovers from injected quote_fabrication and day7_leak faults
    cfg = load_config(REPO_ROOT, mode="mock")
    inp = load_input_from_sample_json(REPO_ROOT / "data" / "samples" / "sample_02.json")
    client = MockDeterministicClient(
        REPO_ROOT,
        inject_faults={"w2_concepts": "quote_fabrication", "w2_transfer": "day7_leak"},
    )
    pack, report = asyncio.run(
        orchestrate_essaymind_dag(run_id="wk2_hard_retry", essay_input=inp, config=cfg, client=client, redline_gate=gate)
    )
    assert report.success is True
    assert report.localized_retry_recovered >= 2


# ---------------------------------------------------------------------------
# 3. Week-2 65-Pair Blind Eval, Metrics, pass^3, Anti-Shortcut & Prompt Vault
# ---------------------------------------------------------------------------

def test_statistical_metrics_exactness():
    # Spec baseline: 42/65 -> 64.6%, two-sided binomial p = 0.0248
    p_65 = exact_binomial_two_sided_p(42, 65)
    assert 0.024 <= p_65 <= 0.026
    lo, hi = wilson_ci(42, 65)
    assert 0.50 < lo < 0.6462 < hi < 0.78

    # Skewed prevalence: Gwet's AC1 remains stable while Cohen's kappa drops under paradox
    yt = ["PASS"] * 18 + ["FAIL", "FAIL"]
    yp = ["PASS"] * 17 + ["FAIL", "PASS", "FAIL"]
    k = cohens_kappa(yt, yp, labels=["PASS", "FAIL"])
    ac1 = gwets_ac1(yt, yp, labels=["PASS", "FAIL"])
    assert ac1 > k and ac1 >= 0.80
    stats = binary_tpr_tnr(yt, yp)
    assert stats["tpr"] > 0.90


def test_week2_65_pair_eval_pass3_and_anti_shortcut(tmp_path: Path):
    cfg = load_config(REPO_ROOT, mode="mock")
    gate = RedlineGate(REPO_ROOT)
    heldout = load_heldout_dataset(REPO_ROOT)
    assert len(heldout) == 13
    assert all(h["sample_id"] not in {"sample_02", "sample_03", "sample_07", "sample_09", "sample_18"} for h in heldout)

    # pass^3 across all 13 held-out samples
    p3 = asyncio.run(
        evaluate_pass_k_stability(
            samples=heldout,
            config=cfg,
            client_factory=lambda _r: MockDeterministicClient(REPO_ROOT),
            redline_gate=gate,
            k=3,
        )
    )
    assert p3.total_samples == 13
    assert p3.all_k_passed == 13
    assert p3.meets_92_gate is True

    # 65-pair order-swapped blind eval (13 x 5 = 65; 25 calib + 40 heldout)
    client = MockDeterministicClient(REPO_ROOT)
    ai_packs: dict[str, dict] = {}
    human_packs: dict[str, dict] = {}
    for h in heldout:
        pack, _ = asyncio.run(
            orchestrate_essaymind_dag(run_id=f"p65_{h['sample_id']}", essay_input=h, config=cfg, client=client, redline_gate=gate)
        )
        assert pack is not None
        ai_packs[h["sample_id"]] = pack
        human_packs[h["sample_id"]] = build_human_baseline_from_pack(pack, weaken_fields=True)

    pairs = build_65_pairwise_items(ai_packs, human_packs)
    assert len(pairs) == 65
    human_labels = {p.pair_id: "AI_WIN" for p in pairs if p.split == "heldout_40"}
    pw_report = asyncio.run(
        run_order_swapped_pairwise_eval(
            pairs,
            lambda pid, a, b, bkt: deterministic_rubric_judge(pid, a, b, bkt, gate.concept_bank_by_id),
            human_labels=human_labels,  # type: ignore[arg-type]
        )
    )
    assert pw_report.total_pairs == 65
    assert pw_report.calib_count == 25
    assert pw_report.heldout_count == 40
    assert pw_report.ai_wins >= 42
    assert pw_report.statistically_significant is True
    assert pw_report.agreement_metrics["gwets_ac1"] >= 0.75

    # Anti-Shortcut adversarial harness with custom temporary private vault
    fake_vault = tmp_path / "prompts.json"
    fake_vault.write_text(
        json.dumps({"generate": "vault_gen_prompt", "diagnose": "vault_diag_prompt"}),
        encoding="utf-8",
    )
    sc = run_anti_shortcut_harness(repo_root=REPO_ROOT, prompts_path=fake_vault)
    assert sc.prompt_vault_loaded is True
    assert sc.all_passed is True
    assert sc.tnr_shortcut_rejection == 1.0
    assert sc.tpr_pass_detection == 1.0
    assert sc.cohens_kappa == 1.0
    assert sc.gwets_ac1 == 1.0


def test_private_prompt_vault_env_and_fallback(tmp_path: Path, monkeypatch):
    vault_file = tmp_path / "vault_prompts.json"
    vault_file.write_text(
        json.dumps({"generate": "CUSTOM_GEN_RULE", "diagnose": "CUSTOM_DIAG_RULE"}),
        encoding="utf-8",
    )
    monkeypatch.setenv("ESSAYMIND_PROMPTS_FILE", str(vault_file))
    v = load_private_prompts()
    assert v.loaded_from_vault is True
    assert v.get("generate") == "CUSTOM_GEN_RULE"
    assert v.get("diagnose") == "CUSTOM_DIAG_RULE"

    # Missing vault falls back safely to minimal schema-only instruction (no proprietary IP in repo)
    monkeypatch.setenv("ESSAYMIND_PROMPTS_FILE", str(tmp_path / "nonexistent.json"))
    v_missing = load_private_prompts()
    assert v_missing.loaded_from_vault is False
    assert "JSON" in v_missing.get("generate")


def test_heterogeneous_model_cache_isolation_and_dual_pool_warmup():
    base_cfg = load_config(REPO_ROOT, mode="mock")
    cfg = replace(base_cfg, strong_model="qwen4-max", fast_model="qwen3.8-flash")
    gate = RedlineGate(REPO_ROOT)
    client = MockDeterministicClient(REPO_ROOT)
    inp = load_input_from_sample_json(REPO_ROOT / "data" / "samples" / "sample_02.json")

    pack, report = asyncio.run(
        orchestrate_essaymind_dag(
            run_id="wk2_dual_pool",
            essay_input=inp,
            config=cfg,
            client=client,
            redline_gate=gate,
        )
    )
    assert pack is not None and report.success is True

    s1 = [t for t in report.traces if t.stage in ("Stage 1", "Stage 1b")]
    w2 = [t for t in report.traces if t.stage == "Stage 2"]
    s3 = [t for t in report.traces if t.stage == "Stage 3"]
    assert s1 and w2 and s3

    # 1. Strong model (Stage 1) cannot share fast model's KV cache -> 0 cache hit on first strong call
    assert s1[0].cached_tokens == 0
    # 2. Fast-pool warmup (or Stage 1a) warmed fast_model's own KV cache pool -> all 4 Wave 2 workers hit >= 80%
    assert report.wave2_cache_hit_rate >= 0.80
    assert all(t.cached_tokens > 0 for t in w2)
    # 3. Stage 1 warmed strong_model's own slim KV cache pool -> Stage 3 hits cache, and slim prefix saves >=50% tokens
    assert s3[0].cached_tokens > 0
    assert s1[0].prompt_tokens < w2[0].prompt_tokens * 0.5
