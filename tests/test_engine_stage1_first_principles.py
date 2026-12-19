"""First-principles Stage 1 strong-reasoning tests, quote regex precision, and async fast-pool warmup."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

from engine.config import load_config
from engine.dag import orchestrate_essaymind_dag
from engine.llm_client import MockDeterministicClient
from engine.preprocess import load_input_from_sample_json
from engine.redline_gate import RedlineGate, check_quote_fabrication

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_quote_fabrication_zero_false_positives_on_pedagogical_quotes():
    pedagogical = {
        "a": '题目已经明说："人们被谣言蒙蔽、缺乏科学常识"，并非无知。',
        "b": '同场4号卷指出："哪一个最好 / 最重要"，所以不能五五平分。',
        "c": '把漫长过程说成"三天逆袭秘籍"是偷换概念。',
        "d": '斜杆把三角形彼此连成协同网络，并非指出"各自为政互不理睬"。',
    }
    assert check_quote_fabrication(pedagogical, repo_root=REPO_ROOT, source_corpus="原题干。") == []

    fabricated = {
        "bad_quote": '鲁迅曾经说过："世上本没有效率，走的人多了便成了捷径。"',
        "bad_stat": "调查显示92.4%的高中生都存在这个问题。",
    }
    errs = check_quote_fabrication(fabricated, repo_root=REPO_ROOT, source_corpus="原题干。")
    assert any("UNVERIFIED_CITATION" in e for e in errs)
    assert any("UNVERIFIED_STATISTIC" in e for e in errs)


def test_atomic_prompt_deconstruction_echo_and_cliche_gates():
    cfg = load_config(REPO_ROOT, mode="mock")
    gate = RedlineGate(REPO_ROOT)
    inp = load_input_from_sample_json(REPO_ROOT / "data" / "samples" / "sample_02.json")

    for fault_name in ("echo_paraphrase", "prompt_cliche"):
        client = MockDeterministicClient(REPO_ROOT, inject_faults={"stage1_truth": fault_name})
        pack, report = asyncio.run(
            orchestrate_essaymind_dag(
                run_id=f"fp_{fault_name}",
                essay_input=inp,
                config=cfg,
                client=client,
                redline_gate=gate,
            )
        )
        assert pack is not None
        assert report.success is True
        assert report.localized_retry_recovered >= 1
        assert "atomicDeconstruction" in pack["step1"]


def test_unified_stage1_strong_reasoning_0ms_stage0_and_async_fast_warmup():
    base_cfg = load_config(REPO_ROOT, mode="mock")
    cfg = replace(base_cfg, strong_model="qwen4-max", fast_model="qwen3.8-flash", unified_stage1=True, fast_pool_warmup=True)
    gate = RedlineGate(REPO_ROOT)
    client = MockDeterministicClient(REPO_ROOT)
    inp = load_input_from_sample_json(REPO_ROOT / "data" / "samples" / "sample_02.json")
    events: list[dict] = []

    pack, report = asyncio.run(
        orchestrate_essaymind_dag(
            run_id="fp_unified_01",
            essay_input=inp,
            config=cfg,
            client=client,
            redline_gate=gate,
            event_callback=lambda ev: events.append(ev),
        )
    )
    assert pack is not None and report.success is True
    assert report.stage1_truth_sha256
    assert events[0]["path"] == "/modules/stage0_prompt"
    assert len(events[0]["value"]["prompt_sentences"]) >= 1
    assert not any(t.module_id == "stage1a" for t in report.traces)
    assert any(t.module_id == "fast_pool_warmup_ping" and t.completion_tokens == 1 for t in report.traces)
    w2 = [t for t in report.traces if t.stage == "Stage 2"]
    assert len(w2) == 4 and all(t.cached_tokens > 0 for t in w2)
    assert report.wave2_cache_hit_rate >= 0.80
