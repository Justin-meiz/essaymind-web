"""Unit & integration tests for EssayMind Week-1 Hybrid Two-Wave DAG prototype."""

from __future__ import annotations

import asyncio
import importlib.util
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from engine.config import load_config
from engine.dag import orchestrate_essaymind_dag
from engine.llm_client import MockDeterministicClient
from engine.preprocess import (
    build_immutable_static_prefix,
    load_input_from_sample_json,
    split_into_sentences,
)
from engine.redline_gate import (
    RedlineGate,
    check_ablation_similarity,
    check_clean_text,
    check_concept_anti_labeling,
    check_day7_transfer,
    check_stage1a_lock_preservation,
    extract_delayed_json,
)
from engine.schemas import ConsistencyAuditOutput, ParagraphDissectionBare

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_validate_sample():
    vpath = REPO_ROOT / "scripts" / "validate_json.py"
    spec = importlib.util.spec_from_file_location("test_validate_json_mod", str(vpath))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.validate_sample


def test_concept_bank_v1_1_invariants():
    bank = json.loads((REPO_ROOT / "data" / "concept_bank.json").read_text(encoding="utf-8"))
    assert bank["version"] == "v1.1"
    concepts = bank["concepts"]
    assert len(concepts) == 10
    valid_domains = {"科技", "教育", "艺术", "历史", "生态", "体育", "公共治理"}

    clean_issues = check_clean_text(bank, REPO_ROOT, allow_shunjian=False)
    assert clean_issues == [], f"concept_bank clean issues: {clean_issues}"

    for c in concepts:
        assert c["domainTag"] in valid_domains
        ladder = c["prerequisiteLadder"]
        assert len(ladder["l0_lifeAnchor"]) >= 10
        assert len(ladder["l1_gears"]) == 3
        assert len(ladder["l2_examUsage"]) >= 10
        assert len(c["whenNotToUse"]) >= 10
        kws = c["mechanismKeywords"]
        assert len(kws) >= 5
        hits = [kw for kw in kws if kw in c["goodExample"]]
        assert len(hits) >= 2, f"{c['id']} goodExample only matched {hits}"


def test_sentence_split_and_zero_drift_backfill_all_5_golden():
    for fname in ("sample_02.json", "sample_03.json", "sample_07.json", "sample_09.json", "sample_18.json"):
        inp = load_input_from_sample_json(REPO_ROOT / "data" / "samples" / fname)
        smap = split_into_sentences(inp["raw_prompt"], inp["raw_essay"])
        assert smap.has_essay
        reconstructed = "\n".join("".join(s.text for s in para) for para in smap.essay_paragraphs)
        assert reconstructed == inp["raw_essay"], f"Sentence split drift in {fname}"


def test_immutable_static_prefix_single_golden_and_stable_hash():
    prefix1, sha1 = build_immutable_static_prefix("cat_01", REPO_ROOT)
    prefix2, sha2 = build_immutable_static_prefix("cat_01", REPO_ROOT)
    assert sha1 == sha2
    assert "sample_02" in prefix1
    assert '"id": "sample_03"' not in prefix1
    assert '"id": "sample_07"' not in prefix1


def test_delayed_structure_parser():
    sample_fenced = "<reasoning>先推理前提条件</reasoning>\n```json\n{\"a\": 1, \"b\": \"ok\"}\n```"
    reason, obj = extract_delayed_json(sample_fenced)
    assert "先推理" in reason
    assert obj == {"a": 1, "b": "ok"}

    sample_trailing = "这里是自由思考过程 {带花括号的干扰说明}\n\n{\"x\": 42, \"y\": [1, 2]}"
    reason2, obj2 = extract_delayed_json(sample_trailing)
    assert "自由思考" in reason2
    assert obj2 == {"x": 42, "y": [1, 2]}


def test_bare_prompt_discriminated_union_isolation():
    base_slice = {
        "id": "s1",
        "title": "切片一",
        "sliceText": "面对如今人人追逐省时工具的现象，我们常误把快捷结果当成自己真实拥有了能力，久而久之便在遇到无提示考题时无从下笔，只有把思考过程亲手走稳，才会在陌生变化中站稳脚跟。" * 2,
        "microSteps": [
            {
                "label": "第一步",
                "quoteSpan": "误把快捷结果当成自己真实拥有了能力",
                "removed_mechanism": "区分表面拿到答案与内心建好回路。",
                "causal_before_after": "不点明这点，后面就解释不了为什么打卡高分却考不出来。",
                "promptBridge": "为什么看似省了力却在考场卡住？",
                "whyNext": "补出能力钝化诱因。",
                "ifSkipped": "只剩空喊态度问题。",
                "isCoreReasoning": False,
            },
            {
                "label": "第二步",
                "quoteSpan": "把思考过程亲手走稳",
                "removed_mechanism": "说明亲自走稳排查阻力如何养成独立尺度。",
                "causal_before_after": "接上前后逻辑。",
                "promptBridge": "怎样补回这层力气？",
                "whyNext": "回落具体可操作做法。",
                "ifSkipped": "缺少收敛方向。",
                "isCoreReasoning": True,
            },
        ],
        "ablation": {
            "toggleLabel": "对比",
            "degradedLabel": "退化",
            "strippedText": "面对省时工具现象，我们只有把过程走稳，才会在变化中站稳脚跟。",
            "diagnosis": "删去中间机制后只剩首尾句硬拼。",
        },
    }
    bare = ParagraphDissectionBare(
        mode="bare_prompt_coach",
        notice="裸题模式",
        mechanismSlices=[base_slice, {**base_slice, "id": "s2"}],
    )
    assert len(bare.mechanismSlices) == 2

    with pytest.raises(ValidationError):
        ParagraphDissectionBare(
            mode="bare_prompt_coach",
            notice="裸题模式",
            mechanismSlices=[base_slice, {**base_slice, "id": "s2"}],
            reference_essay_text="AI瞎编假800字作文",  # type: ignore[call-arg]
        )


def test_redline_gate_rules():
    gate = RedlineGate(REPO_ROOT)

    # Empty praise guard
    praise_issues = check_clean_text({"text": "这段文字写得深刻有力、一针见血、高屋建瓴。"}, REPO_ROOT)
    assert any("EMPTY_PRAISE" in i for i in praise_issues)
    assert any("PRAISE_DENSITY_EXCEEDED" in i for i in praise_issues)

    # Concept anti-labeling
    bad_concepts = {
        "concepts": [
            {
                "id": "s02_c1",
                "whenNotToUse": "不适用于个人独处题。",
                "prerequisiteLadder": {"l0_lifeAnchor": "锚点", "l1_gears": ["a", "b", "c"], "l2_examUsage": "用句"},
                "labelVsLogic": {"badLabel": "空喊", "goodLogic": "我们要好好坚持这个道理，社会就会变好。"},
            }
        ]
    }
    assert any("CONCEPT_LABELING_SUSPECTED" in i for i in check_concept_anti_labeling(bad_concepts, gate.concept_bank_by_id))

    good_concepts = {
        "concepts": [
            {
                "id": "s02_c1",
                "whenNotToUse": "不适用于个人独处题。",
                "prerequisiteLadder": {"l0_lifeAnchor": "锚点", "l1_gears": ["a", "b", "c"], "l2_examUsage": "用句"},
                "labelVsLogic": {"badLabel": "空喊", "goodLogic": "从熟人环境进入陌生网络后，处境落差放大导致误解。"},
            }
        ]
    }
    assert check_concept_anti_labeling(good_concepts, gate.concept_bank_by_id) == []

    # Ablation similarity bounds
    orig = "当人们过于迷恋便捷结论而省下亲手推演的步骤时，大脑处理陌生矛盾的能力就会慢慢钝化，一旦考场换了外壳，便再也唤不起隐藏在背后的因果链。"
    assert check_ablation_similarity(orig, orig[: len(orig) - 2])[0] is False
    assert check_ablation_similarity(orig, orig[:12])[0] is False
    assert check_ablation_similarity(orig, orig[:45] + orig[68:])[0] is True

    # Day-7 transfer anti-leak & Jaccard
    src = "人工智能时代，信息茧房越来越严重，我们如何守住自我主体性？"
    ok_bad, _ = check_day7_transfer(src, "人工智能让信息茧房越来越严重，自我主体性很重要。", ["自我主体性"], "科技", "科技")
    assert ok_bad is False
    ok_good, meta = check_day7_transfer(
        src,
        "老街菜场翻新成统一不锈钢摊位后，邻里隔摊挑菜问价的熟络劲反而不见了，请谈谈你的思考。",
        ["自我主体性"],
        "科技",
        "公共治理",
    )
    assert ok_good is True, meta

    # Stage 1a lock preservation
    lock_err = check_stage1a_lock_preservation(
        {"promptLocks": [{"phrase": "相处之道"}]},
        {"lockedLockRefinements": [{"phrase": "另一个词", "refinement_note": "注"}]},
    )
    assert len(lock_err) == 1


def test_dag_localized_retry_and_length_truncation_recovery(tmp_path: Path):
    cfg = load_config(REPO_ROOT, mode="mock")
    gate = RedlineGate(REPO_ROOT)
    client = MockDeterministicClient(
        REPO_ROOT,
        inject_faults={
            "w2_dissection_full": "length_truncation",
            "w2_concepts": "label_slapping",
        },
    )
    inp = load_input_from_sample_json(REPO_ROOT / "data" / "samples" / "sample_02.json")
    events: list[dict] = []

    pack, report = asyncio.run(
        orchestrate_essaymind_dag(
            run_id="test_retry_01",
            essay_input=inp,
            config=cfg,
            client=client,
            redline_gate=gate,
            event_callback=lambda ev: events.append(ev),
        )
    )
    assert report.success is True
    assert pack is not None
    assert report.localized_retry_count >= 2
    assert report.localized_retry_recovered >= 2
    assert report.wave2_cache_hit_rate >= 0.80
    assert report.verbatim_drift_count == 0
    assert any(ev["path"] == "/modules/step1_locks" for ev in events)

    # Fast pool (Stage 0 Warmup / Stage 1a + Wave 2) and Strong pool (Stage 1 / Stage 1b + Stage 3) maintain invariant prefix SHA256
    fast_shas = {t.prefix_sha256 for t in report.traces if t.stage in ("Stage 0 Warmup", "Stage 1a", "Stage 2")}
    strong_shas = {t.prefix_sha256 for t in report.traces if t.stage in ("Stage 1", "Stage 1b", "Stage 3")}
    assert len(fast_shas) == 1
    assert len(strong_shas) == 1

    # Validate assembled pack using existing production scripts/validate_json.py
    out_file = tmp_path / "sample_02.json"
    out_file.write_text(json.dumps(pack, ensure_ascii=False, indent=2), encoding="utf-8")
    validate_sample_fn = _load_validate_sample()
    _, _, _, issues = validate_sample_fn(str(out_file))
    assert issues == [], f"validate_json issues: {issues}"


def test_dag_bare_prompt_coach_end_to_end():
    cfg = load_config(REPO_ROOT, mode="mock")
    gate = RedlineGate(REPO_ROOT)
    client = MockDeterministicClient(REPO_ROOT)
    bare_inp = {
        "sample_id": "sample_bare_test",
        "number": 88,
        "title": "快节奏与慢思考",
        "exam": "校级联考裸题",
        "category_id": "cat_02",
        "raw_prompt": "当下很多人习惯用三分钟速读代替整本精读，也有人坚持留出不被打扰的慢思考时间。请结合材料谈谈你的理解。",
        "raw_essay": None,
    }
    pack, report = asyncio.run(
        orchestrate_essaymind_dag(
            run_id="test_bare_01",
            essay_input=bare_inp,
            config=cfg,
            client=client,
            redline_gate=gate,
        )
    )
    assert report.success is True
    assert report.mode == "bare_prompt_coach"
    assert pack is not None
    assert "step2" not in pack
    assert "reference_essay_text" not in pack
    assert len(pack["bareLab"]["mechanismSlices"]) == 2

    # AG-UI whitelist rejection test
    with pytest.raises(ValidationError):
        ConsistencyAuditOutput(
            verdict="PATCHED",
            patches=[{"op": "replace", "path": "/user/quota", "value": 999}],
        )


def test_central_vault_loading_and_fallback_model(tmp_path: Path, monkeypatch):
    vault_file = tmp_path / "secrets.env"
    vault_file.write_text(
        "LLM_BASE_URL=https://open.bigmodel.cn/api/paas/v4\n"
        "LLM_API_KEY=dummy_test_value_12345\n"
        "LLM_MODELS=glm-4.7-flash,glm-4.5-flash\n",
        encoding="utf-8",
    )
    for var in (
        "ESSAYMIND_STRONG_BASE_URL",
        "ESSAYMIND_STRONG_API_KEY",
        "ESSAYMIND_STRONG_MODEL",
        "ESSAYMIND_FAST_BASE_URL",
        "ESSAYMIND_FAST_API_KEY",
        "ESSAYMIND_FAST_MODEL",
        "LLM_BASE_URL",
        "LLM_API_KEY",
        "LLM_MODELS",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("ESSAYMIND_SECRETS_FILE", str(vault_file))

    cfg = load_config(REPO_ROOT, mode="auto")
    assert cfg.mode == "live"
    assert cfg.strong_base_url == "https://open.bigmodel.cn/api/paas/v4"
    assert cfg.strong_model == "glm-4.7-flash"
    assert cfg.fast_model == "glm-4.7-flash"
    assert cfg.strong_api_key == "dummy_test_value_12345"

    ls_path = REPO_ROOT / "scripts" / "local_server.py"
    spec = importlib.util.spec_from_file_location("test_local_server_mod", str(ls_path))
    assert spec and spec.loader
    ls_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ls_mod)
    ls_cfg = ls_mod.load_env(tmp_path / "missing.env")
    assert ls_cfg["LLM_BASE_URL"] == "https://open.bigmodel.cn/api/paas/v4"
    assert ls_cfg["LLM_API_KEY"] == "dummy_test_value_12345"

