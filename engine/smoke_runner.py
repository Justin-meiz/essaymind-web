"""Week-1 Smoke Runner: runs Baseline vs Two-Wave Hybrid DAG + bare prompt coach + HTML report."""

from __future__ import annotations

import argparse
import asyncio
import html
import importlib.util
import json
from pathlib import Path
from typing import Any

from engine.config import load_config
from engine.dag import orchestrate_essaymind_dag, run_monolithic_baseline
from engine.eval_harness import (
    build_65_pairwise_items,
    build_human_baseline_from_pack,
    deterministic_rubric_judge,
    evaluate_pass_k_stability,
    load_heldout_dataset,
    report_to_dict,
    run_anti_shortcut_harness,
    run_order_swapped_pairwise_eval,
)
from engine.fetch_heldout import HELDOUT_DRIVE_MAP
from engine.llm_client import MockDeterministicClient, OpenAICompatibleClient
from engine.preprocess import load_input_from_md, load_input_from_sample_json
from engine.redline_gate import RedlineGate


def _load_validate_sample(repo_root: Path):
    vpath = repo_root / "scripts" / "validate_json.py"
    spec = importlib.util.spec_from_file_location("essaymind_validate_json_runner", str(vpath))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.validate_sample


def _select_smoke_inputs(repo_root: Path, count: int) -> tuple[list[dict[str, Any]], str]:
    heldout_dir = repo_root / "data" / "heldout_md"
    inputs: list[dict[str, Any]] = []
    if heldout_dir.exists():
        for sid, (cat_id, _, _) in HELDOUT_DRIVE_MAP.items():
            md_path = heldout_dir / f"{sid}.md"
            if md_path.exists() and md_path.stat().st_size > 200:
                inputs.append(load_input_from_md(md_path, sid, cat_id))
                if len(inputs) >= count:
                    return inputs, "heldout_md"

    for fname in ("sample_02.json", "sample_03.json", "sample_07.json", "sample_09.json", "sample_18.json"):
        p = repo_root / "data" / "samples" / fname
        if p.exists():
            inputs.append(load_input_from_sample_json(p))
            if len(inputs) >= count:
                break
    return inputs, "repo_golden_smoke"


def _render_compare_html(rows: list[dict[str, Any]], summary: dict[str, Any]) -> str:
    row_html = []
    for r in rows:
        row_html.append(
            f"<tr>"
            f"<td>{html.escape(r['sample_id'])}<br><small>{html.escape(r['mode'])}</small></td>"
            f"<td>{html.escape(r['category_id'])}</td>"
            f"<td>{'PASS' if r['dag_success'] else 'FAIL'}<br><small>validate_json: {html.escape(r['validate_status'])}</small></td>"
            f"<td>{r['baseline_latency_ms']} ms / CNY {r['baseline_cost_cny']:.4f}</td>"
            f"<td>{r['dag_latency_ms']} ms / CNY {r['dag_cost_cny']:.4f}</td>"
            f"<td>{r['wave2_cache_hit_rate']:.1%}</td>"
            f"<td>{r['localized_retry_recovered']} recovered<br><small>length={r['finish_reason_length_count']}, drift={r['verbatim_drift_count']}</small></td>"
            f"</tr>"
        )
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>EssayMind Week-1 Smoke Comparison Report</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; margin: 24px; background: #f8fafc; color: #0f172a; }}
  h1 {{ font-size: 20px; margin-bottom: 6px; }}
  .kpi-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 12px; margin: 16px 0; }}
  .kpi {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 12px; }}
  .kpi .label {{ font-size: 12px; color: #64748b; }}
  .kpi .val {{ font-size: 20px; font-weight: 700; margin-top: 4px; }}
  table {{ width: 100%; border-collapse: collapse; background: #fff; border: 1px solid #e2e8f0; }}
  th, td {{ border-bottom: 1px solid #e2e8f0; padding: 10px; text-align: left; font-size: 13px; }}
  th {{ background: #f1f5f9; }}
</style>
</head>
<body>
  <h1>EssayMind Week-1 Two-Wave Hybrid DAG vs Baseline Comparison</h1>
  <p>Run Mode: <strong>{html.escape(summary['run_mode'])}</strong> | Source: <strong>{html.escape(summary['input_source'])}</strong></p>
  <div class="kpi-grid">
    <div class="kpi"><div class="label">DAG Success</div><div class="val">{summary['dag_pass_count']}/{summary['total_runs']}</div></div>
    <div class="kpi"><div class="label">Silent Truncation (length)</div><div class="val">{summary['finish_reason_length_count']}</div></div>
    <div class="kpi"><div class="label">Verbatim Drift Rate</div><div class="val">{summary['verbatim_drift_rate']:.1%}</div></div>
    <div class="kpi"><div class="label">Wave-2 Prefix Cache Hit</div><div class="val">{summary['avg_wave2_cache_hit_rate']:.1%}</div></div>
    <div class="kpi"><div class="label">validate_json Full Packs</div><div class="val">{summary['validate_json_pass_count']}/{summary['full_pack_count']} PASS</div></div>
    <div class="kpi"><div class="label">Bare Coach Isolation</div><div class="val">{'PASS' if summary['bare_mode_isolated'] else 'FAIL'}</div></div>
  </div>
  <table>
    <thead>
      <tr>
        <th>Sample / Mode</th><th>Category</th><th>Gate & Schema</th>
        <th>Baseline (Single-Shot)</th><th>Two-Wave DAG</th><th>Wave-2 Cache Hit</th><th>Localized Retry & Redlines</th>
      </tr>
    </thead>
    <tbody>
      {"".join(row_html)}
    </tbody>
  </table>
</body>
</html>"""


async def run_smoke(repo_root: Path, mode: str, sample_count: int, out_dir: Path, *, skip_baseline: bool = False) -> dict[str, Any]:
    cfg = load_config(repo_root, mode=mode)
    out_dir.mkdir(parents=True, exist_ok=True)
    packs_dir = out_dir / "packs"
    packs_dir.mkdir(parents=True, exist_ok=True)

    full_inputs, source_kind = _select_smoke_inputs(repo_root, sample_count)
    bare_input = {
        "sample_id": "sample_bare_01",
        "number": 99,
        "title": "人工智能时代是否还需要保留繁琐的手写慢读练习",
        "exam": "裸题实测",
        "category_id": "cat_01",
        "raw_prompt": "如今学习工具几秒就能总结万字长文，有人认为应当拥抱高效速读；也有人认为保留慢读才能筑牢思维根基。请明确立场观点，写一篇文章。",
        "raw_essay": None,
    }
    all_inputs = full_inputs + [bare_input]

    gate = RedlineGate(repo_root)
    validate_sample_fn = _load_validate_sample(repo_root)

    if cfg.mode == "mock":
        client = MockDeterministicClient(repo_root, inject_faults={"w2_concepts": "label_slapping"})
    else:
        client = OpenAICompatibleClient(cfg.fast_base_url, cfg.fast_api_key)

    trace_lines: list[str] = []
    comparison_rows: list[dict[str, Any]] = []
    val_pass_count = 0
    full_pack_count = 0
    bare_isolated = False

    for idx, inp in enumerate(all_inputs):
        run_id = f"wk1_{inp['sample_id']}_{idx}"
        if skip_baseline:
            baseline = {"latency_ms": 0.0, "estimated_cost_cny": 0.0}
        else:
            baseline = await run_monolithic_baseline(run_id=run_id, essay_input=inp, config=cfg, client=client)
        pack, report = await orchestrate_essaymind_dag(
            run_id=run_id,
            essay_input=inp,
            config=cfg,
            client=client,
            redline_gate=gate,
        )
        for t in report.traces:
            trace_lines.append(json.dumps(t.model_dump(), ensure_ascii=False))
        (out_dir / "trace.jsonl").write_text("\n".join(trace_lines) + ("\n" if trace_lines else ""), encoding="utf-8")

        validate_status = "N/A"
        if pack is not None:
            pack_file = packs_dir / f"{inp['sample_id']}.json"
            pack_file.write_text(json.dumps(pack, ensure_ascii=False, indent=2), encoding="utf-8")
            if report.mode == "full_reverse_verified":
                full_pack_count += 1
                _, _, _, issues = validate_sample_fn(str(pack_file))
                if not issues:
                    val_pass_count += 1
                    validate_status = "PASS"
                else:
                    validate_status = f"FAIL({len(issues)}): {issues[0]}"
            else:
                has_no_full = ("step2" not in pack) and ("reference_essay_text" not in pack) and (len(pack.get("bareLab", {}).get("mechanismSlices", [])) == 2)
                bare_isolated = has_no_full
                validate_status = "BARE_ISOLATED_PASS" if has_no_full else "BARE_LEAK_FAIL"

        comparison_rows.append(
            {
                "sample_id": inp["sample_id"],
                "mode": report.mode,
                "category_id": report.category_id,
                "dag_success": report.success,
                "validate_status": validate_status,
                "baseline_latency_ms": baseline["latency_ms"],
                "baseline_cost_cny": baseline["estimated_cost_cny"],
                "dag_latency_ms": report.total_latency_ms,
                "dag_cost_cny": report.total_cost_cny,
                "wave2_cache_hit_rate": report.wave2_cache_hit_rate,
                "localized_retry_recovered": report.localized_retry_recovered,
                "finish_reason_length_count": report.finish_reason_length_count,
                "verbatim_drift_count": report.verbatim_drift_count,
            }
        )
        print(
            f"[PROGRESS] {inp['sample_id']} ({report.mode}) -> success={report.success}, "
            f"validate={validate_status}, cache_hit={report.wave2_cache_hit_rate:.1%}, "
            f"retries_recovered={report.localized_retry_recovered}, lat={report.total_latency_ms}ms",
            flush=True,
        )

    final_length_cnt = sum(r["finish_reason_length_count"] for r in comparison_rows if not r["dag_success"])
    avg_w2_hit = round(sum(r["wave2_cache_hit_rate"] for r in comparison_rows) / max(1, len(comparison_rows)), 4)
    total_drift = sum(r["verbatim_drift_count"] for r in comparison_rows)

    summary = {
        "run_mode": cfg.mode,
        "input_source": source_kind,
        "total_runs": len(comparison_rows),
        "dag_pass_count": sum(1 for r in comparison_rows if r["dag_success"]),
        "full_pack_count": full_pack_count,
        "validate_json_pass_count": val_pass_count,
        "bare_mode_isolated": bare_isolated,
        "finish_reason_length_count": final_length_cnt,
        "verbatim_drift_rate": 0.0 if total_drift == 0 else round(total_drift / max(1, len(comparison_rows)), 4),
        "avg_wave2_cache_hit_rate": avg_w2_hit,
        "total_localized_retry_recoveries": sum(r["localized_retry_recovered"] for r in comparison_rows),
        "rows": comparison_rows,
    }

    (out_dir / "trace.jsonl").write_text("\n".join(trace_lines) + "\n", encoding="utf-8")
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "compare_report.html").write_text(_render_compare_html(comparison_rows, summary), encoding="utf-8")
    return summary


async def run_week2_eval_smoke(repo_root: Path, mode: str, out_dir: Path) -> dict[str, Any]:
    """Run Week-2 13-heldout pass^3 stability, 65-pair blind eval, and Anti-Shortcut harness."""
    cfg = load_config(repo_root, mode=mode)
    out_dir.mkdir(parents=True, exist_ok=True)
    gate = RedlineGate(repo_root)
    heldout = load_heldout_dataset(repo_root)

    def _make_client(_round_idx: int):
        if cfg.mode == "mock":
            return MockDeterministicClient(repo_root)
        return OpenAICompatibleClient(cfg.fast_base_url, cfg.fast_api_key)

    pass3_report = await evaluate_pass_k_stability(
        samples=heldout,
        config=cfg,
        client_factory=_make_client,
        redline_gate=gate,
        k=3,
    )

    ai_packs: dict[str, dict[str, Any]] = {}
    human_packs: dict[str, dict[str, Any]] = {}
    client = _make_client(0)
    for s in heldout:
        pack, _ = await orchestrate_essaymind_dag(
            run_id=f"wk2_pair_{s['sample_id']}",
            essay_input=s,
            config=cfg,
            client=client,
            redline_gate=gate,
        )
        assert pack is not None
        ai_packs[s["sample_id"]] = pack
        human_packs[s["sample_id"]] = build_human_baseline_from_pack(pack, weaken_fields=True)

    pairs = build_65_pairwise_items(ai_packs, human_packs)
    pairwise_report = await run_order_swapped_pairwise_eval(
        pairs,
        lambda pid, a, b, bkt: deterministic_rubric_judge(pid, a, b, bkt, gate.concept_bank_by_id),
    )
    shortcut_report = run_anti_shortcut_harness(repo_root)

    week2_summary = {
        "run_mode": cfg.mode,
        "heldout_count": len(heldout),
        "pass3": report_to_dict(pass3_report),
        "pairwise_65": {k: v for k, v in report_to_dict(pairwise_report).items() if k != "decisions"},
        "anti_shortcut": {k: v for k, v in report_to_dict(shortcut_report).items() if k != "details"},
    }
    (out_dir / "week2_eval_summary.json").write_text(
        json.dumps(week2_summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return week2_summary


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Week-1/Week-2 EssayMind Baseline vs Hybrid DAG smoke benchmark.")
    parser.add_argument("--mode", choices=["auto", "mock", "live"], default="mock")
    parser.add_argument("--mock", action="store_true", help="Alias for --mode mock")
    parser.add_argument("--samples", type=int, default=3)
    parser.add_argument("--out-dir", default="engine/runs/week1_smoke")
    parser.add_argument("--week2-eval", action="store_true", help="Also run 13-heldout pass^3 + 65-pair + Anti-Shortcut suite")
    parser.add_argument("--skip-baseline", action="store_true", help="Skip monolithic baseline call to save live quota/time")
    args = parser.parse_args()
    if args.mock:
        args.mode = "mock"

    repo_root = Path(__file__).resolve().parent.parent
    out_dir = Path(args.out_dir)
    if not out_dir.is_absolute():
        out_dir = repo_root / out_dir

    summary = asyncio.run(run_smoke(repo_root, args.mode, args.samples, out_dir, skip_baseline=args.skip_baseline))
    print(f"[PASS] Smoke finished (mode={summary['run_mode']}, source={summary['input_source']})")
    print(f"   - DAG success: {summary['dag_pass_count']}/{summary['total_runs']}")
    print(f"   - validate_json full packs: {summary['validate_json_pass_count']}/{summary['full_pack_count']} PASS")
    print(f"   - bare_mode_isolated: {summary['bare_mode_isolated']}")
    print(f"   - finish_reason=='length' final count: {summary['finish_reason_length_count']}")
    print(f"   - verbatim drift rate: {summary['verbatim_drift_rate']:.1%}")
    print(f"   - avg Wave-2 cache hit rate: {summary['avg_wave2_cache_hit_rate']:.1%}")
    print(f"   - localized retry recoveries: {summary['total_localized_retry_recoveries']}")
    print(f"   - artifacts: {out_dir / 'summary.json'}, {out_dir / 'trace.jsonl'}, {out_dir / 'compare_report.html'}")

    ok = (
        summary["dag_pass_count"] == summary["total_runs"]
        and summary["validate_json_pass_count"] == summary["full_pack_count"]
        and summary["bare_mode_isolated"]
        and summary["finish_reason_length_count"] == 0
        and summary["verbatim_drift_rate"] == 0.0
        and summary["avg_wave2_cache_hit_rate"] >= 0.80
    )

    if args.week2_eval:
        wk2 = asyncio.run(run_week2_eval_smoke(repo_root, args.mode, out_dir))
        p3 = wk2["pass3"]
        pw = wk2["pairwise_65"]
        sc = wk2["anti_shortcut"]
        print(f"   - Week-2 pass^3: {p3['all_k_passed']}/{p3['total_samples']} ({p3['pass_at_k_rate']:.1%}, CI={p3['wilson_95_ci']})")
        print(f"   - Week-2 65-pair: {pw['ai_wins']}/{pw['total_pairs']} AI wins (p={pw['binomial_p_two_sided']}, CI={pw['wilson_95_ci_win']})")
        print(f"   - Week-2 Anti-Shortcut: {sc['caught_shortcuts']}/{sc['total_shortcuts']} caught, kappa={sc['cohens_kappa']}, AC1={sc['gwets_ac1']}")
        ok = ok and p3["meets_92_gate"] and pw["total_pairs"] == 65 and sc["all_passed"]

    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
