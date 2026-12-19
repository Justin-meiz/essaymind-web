"""Stage 0 deterministic preprocessing: sentence splitting, verbatim backfill, immutable prefix, routing."""

from __future__ import annotations

import difflib
import hashlib
import json
import re
from pathlib import Path

from engine.schemas import SentenceEntry, SentenceMap

GOLDEN_BY_CATEGORY: dict[str, str] = {
    "cat_01": "data/samples/sample_02.json",
    "cat_02": "data/samples/sample_03.json",
    "cat_03": "data/samples/sample_07.json",
    "cat_04": "data/samples/sample_09.json",
    "cat_05": "data/samples/sample_18.json",
}

_SENT_CHUNK_RE = re.compile(r"[^。！？!?；;]*(?:[。！？!?；;]+[”’\"'\）\)]*|$)")


def _split_paragraph_lossless(text: str) -> list[str]:
    """Split a paragraph into sentences such that ''.join(parts) == text."""
    if not text:
        return []
    parts = [p for p in _SENT_CHUNK_RE.findall(text) if p]
    return parts if parts else [text]


def split_into_sentences(raw_prompt: str, raw_essay: str | None) -> SentenceMap:
    """Assign immutable physical IDs (q_s1..., p1_s1...) preserving 100% of characters."""
    by_id: dict[str, str] = {}
    prompt_sentences: list[SentenceEntry] = []
    q_idx = 1
    for para in raw_prompt.splitlines():
        if not para.strip():
            continue
        for chunk in _split_paragraph_lossless(para):
            sid = f"q_s{q_idx}"
            q_idx += 1
            prompt_sentences.append(SentenceEntry(sentence_id=sid, paragraph_index=0, sentence_index=q_idx - 1, text=chunk))
            by_id[sid] = chunk

    essay_paragraphs: list[list[SentenceEntry]] = []
    if raw_essay and raw_essay.strip():
        p_idx = 1
        for para in raw_essay.splitlines():
            clean_p = para.strip()
            if not clean_p:
                continue
            entries: list[SentenceEntry] = []
            for s_idx, chunk in enumerate(_split_paragraph_lossless(clean_p), start=1):
                sid = f"p{p_idx}_s{s_idx}"
                entries.append(SentenceEntry(sentence_id=sid, paragraph_index=p_idx, sentence_index=s_idx, text=chunk))
                by_id[sid] = chunk
            essay_paragraphs.append(entries)
            p_idx += 1

    return SentenceMap(prompt_sentences=prompt_sentences, essay_paragraphs=essay_paragraphs, by_id=by_id)


def backfill_verbatim_anchors(dissection: dict, sent_map: SentenceMap) -> tuple[dict, list[str]]:
    """Deterministically reconstruct exact_quote from sentence_ids and check substring spans."""
    if dissection.get("mode") != "full_reverse_verified":
        return dissection, []

    issues: list[str] = []
    forks = dissection.get("forks", [])
    backfilled_all: list[list[dict[str, str]]] = []

    for fi, fork in enumerate(forks):
        sids = fork.get("sentence_ids", [])
        if not sids:
            issues.append(f"fork[{fi}] has empty sentence_ids")
            continue

        grouped: dict[int, list[str]] = {}
        for sid in sids:
            if sid not in sent_map.by_id:
                issues.append(f"fork[{fi}] references unknown sentence_id '{sid}'")
                continue
            m = re.match(r"^p(\d+)_s\d+$", sid)
            p_num = int(m.group(1)) if m else 1
            grouped.setdefault(p_num, []).append(sent_map.by_id[sid])

        fork_paras: list[dict[str, str]] = []
        for idx, p_num in enumerate(sorted(grouped.keys()), start=1):
            label = f"第 {p_num} 段" if len(grouped) > 1 or p_num > 1 else f"第 {fi + idx} 段"
            fork_paras.append({"label": label, "exact_quote": "".join(grouped[p_num])})
        backfilled_all.append(fork_paras)

        full_fork_text = "".join(p["exact_quote"] for p in fork_paras)
        for gi, gloss in enumerate(fork.get("glossary", [])):
            term = gloss.get("term", "")
            if not term or term not in full_fork_text:
                issues.append(f"fork[{fi}].glossary[{gi}] term not in verbatim backfill: '{term}'")

        for mi, ms in enumerate(fork.get("microSteps", [])):
            ms_sid = ms.get("sentence_id", "")
            qspan = ms.get("quoteSpan", "")
            ev_span = ms.get("concrete_evidence_span", "")
            if ms_sid not in sent_map.by_id:
                issues.append(f"fork[{fi}].microSteps[{mi}] unknown sentence_id '{ms_sid}'")
            elif qspan and qspan not in sent_map.by_id[ms_sid] and qspan not in full_fork_text:
                issues.append(f"fork[{fi}].microSteps[{mi}] quoteSpan not in backfill: '{qspan[:40]}'")
            if not qspan or qspan not in full_fork_text:
                issues.append(f"fork[{fi}].microSteps[{mi}] quoteSpan drift: '{qspan[:40]}'")
            if not ev_span or ev_span not in full_fork_text:
                issues.append(f"fork[{fi}].microSteps[{mi}] concrete_evidence_span drift: '{ev_span[:40]}'")

    updated = dict(dissection)
    updated["backfilled_paragraphs"] = backfilled_all
    return updated, issues


def normalize_ablation_text(orig_txt: str, stripped_txt: str, core_spans: list[str] | None = None) -> str:
    """Ensure ablation strippedText sits cleanly inside [0.55, 0.85] SequenceMatcher ratio."""
    orig_clean = re.sub(r"\s+", "", orig_txt or "")
    strip_clean = re.sub(r"\s+", "", stripped_txt or "")
    if not orig_clean:
        return stripped_txt
    if strip_clean:
        ratio = difflib.SequenceMatcher(None, orig_clean, strip_clean).ratio()
        if 0.55 <= ratio <= 0.85:
            return stripped_txt
    clauses = [c for c in re.findall(r"[^，。！？；,.;!?]+[，。！？；,.;!?]*", orig_txt) if c.strip()]
    best_cand = ""
    best_score = 999.0
    spans = [s for s in (core_spans or []) if s]
    if len(clauses) >= 3:
        for i in range(1, len(clauses) - 1):
            for j in range(i + 1, len(clauses)):
                cand = "".join(clauses[:i] + clauses[j:])
                c_clean = re.sub(r"\s+", "", cand)
                if not c_clean:
                    continue
                r = difflib.SequenceMatcher(None, orig_clean, c_clean).ratio()
                if 0.58 <= r <= 0.82:
                    removed = "".join(clauses[i:j])
                    bonus = -0.05 if any(sp in removed for sp in spans) else 0.0
                    dist = abs(r - 0.70) + bonus
                    if dist < best_score:
                        best_score = dist
                        best_cand = cand
    if best_cand:
        return best_cand
    n = len(orig_txt)
    fallback = orig_txt[: int(n * 0.28)] + orig_txt[int(n * 0.72) :]
    return fallback if len(fallback) >= 12 else orig_txt[: max(10, int(n * 0.56))]


def normalize_dissection_ablations(dissection: dict) -> dict:
    """Deterministically calibrate out-of-range ablation.strippedText across full or bare dissection."""
    mode = dissection.get("mode")
    updated = json.loads(json.dumps(dissection, ensure_ascii=False))
    if mode == "full_reverse_verified":
        bf_all = updated.get("backfilled_paragraphs", [])
        for fi, fork in enumerate(updated.get("forks", [])):
            if fi < len(bf_all) and "ablation" in fork:
                orig_txt = "".join(p.get("exact_quote", "") for p in bf_all[fi])
                core_spans = [ms.get("quoteSpan", "") for ms in fork.get("microSteps", []) if ms.get("isCoreReasoning")]
                fork["ablation"]["strippedText"] = normalize_ablation_text(
                    orig_txt, fork["ablation"].get("strippedText", ""), core_spans
                )
    elif mode == "bare_prompt_coach":
        for sl in updated.get("mechanismSlices", []):
            if "ablation" in sl:
                orig_txt = sl.get("sliceText", "")
                core_spans = [ms.get("quoteSpan", "") for ms in sl.get("microSteps", []) if ms.get("isCoreReasoning")]
                sl["ablation"]["strippedText"] = normalize_ablation_text(
                    orig_txt, sl["ablation"].get("strippedText", ""), core_spans
                )
    return updated


def build_immutable_static_prefix(category_id: str, repo_root: Path) -> tuple[str, str]:
    """Build byte-identical cacheable system prefix with ONLY 1 golden sample for category_id."""
    if category_id not in GOLDEN_BY_CATEGORY:
        raise ValueError(f"Unknown category_id: {category_id}")

    rules_text = (repo_root / ".agents" / "rules" / "essaymind-first-principles.md").read_text(encoding="utf-8")
    concept_bank_text = (repo_root / "data" / "concept_bank.json").read_text(encoding="utf-8")
    golden_path = repo_root / GOLDEN_BY_CATEGORY[category_id]
    golden_text = golden_path.read_text(encoding="utf-8")

    prefix_text = "\n\n".join(
        [
            "=== ESSAYMIND IMMUTABLE TEACHING CHARTER ===",
            rules_text.strip(),
            f"=== CONCEPT BANK v1.1 (CLOSED SET) ===\n{concept_bank_text.strip()}",
            f"=== SINGLE CATEGORY GOLDEN REFERENCE ({category_id}) ===\n{golden_text.strip()}",
        ]
    )
    sha = hashlib.sha256(prefix_text.encode("utf-8")).hexdigest()
    return prefix_text, sha


def build_slim_strong_prefix(repo_root: Path) -> tuple[str, str]:
    """Build a slim cacheable prefix (~85% smaller) for heterogeneous strong-reasoning nodes (Stage 1b/3)."""
    rules_text = (repo_root / ".agents" / "rules" / "essaymind-first-principles.md").read_text(encoding="utf-8")
    concept_bank_text = (repo_root / "data" / "concept_bank.json").read_text(encoding="utf-8")
    prefix_text = "\n\n".join(
        [
            "=== ESSAYMIND IMMUTABLE TEACHING CHARTER ===",
            rules_text.strip(),
            f"=== CONCEPT BANK v1.1 (CLOSED SET) ===\n{concept_bank_text.strip()}",
        ]
    )
    sha = hashlib.sha256(prefix_text.encode("utf-8")).hexdigest()
    return prefix_text, sha


def classify_essay_type_heuristic(raw_prompt: str) -> tuple[str, float]:
    """Route a prompt deterministically to one of cat_01..cat_05 with confidence."""
    text = raw_prompt.strip()
    if any(k in text for k in ("也有人说", "更重要", "哪一个", "站在对方的立场", "守住自己的立场")):
        return "cat_01", 0.90
    if re.search(r"(材料一|材料二|19\d\d年.*20\d\d年)", text):
        return "cat_04", 0.86
    if any(k in text for k in ("节点", "木桶", "扁担", "井底", "动物园", "结构", "容器")):
        return "cat_03", 0.85
    if any(k in text for k in ("个人", "成长", "我", "自我", "内心", "世界")):
        return "cat_05", 0.82
    return "cat_02", 0.84


def load_input_from_sample_json(json_path: Path) -> dict:
    """Extract raw_prompt + verbatim raw_essay from an existing sample JSON."""
    data = json.loads(json_path.read_text(encoding="utf-8"))
    raw_prompt = str(data.get("step1", {}).get("prompt", "")).strip()
    paras: list[str] = []
    for fork in data.get("step2", []):
        for p in fork.get("paragraphs", []):
            txt = str(p.get("exact_quote", "")).strip()
            if txt and (not paras or paras[-1] != txt):
                paras.append(txt)
    return {
        "sample_id": data["id"],
        "number": int(data["number"]),
        "title": data["title"],
        "exam": data["exam"],
        "category_id": data["categoryId"],
        "raw_prompt": raw_prompt,
        "raw_essay": "\n".join(paras),
    }


def load_input_from_md(md_path: Path, sample_id: str, category_id: str) -> dict:
    """Parse student markdown draft into raw_prompt and raw_essay."""
    text = md_path.read_text(encoding="utf-8")
    lines = text.splitlines()
    title = md_path.stem
    for line in lines[:20]:
        if line.startswith("# "):
            title = line[2:].strip()
            break

    prompt_match = re.search(r"##+.*?(?:原题|真题题干|审题).*?\n+([\s\S]*?)(?:\n##|\Z)", text)
    raw_prompt = re.sub(r"^>\s*", "", prompt_match.group(1), flags=re.MULTILINE).strip() if prompt_match else text[:300]

    quotes = re.findall(r"(?:^|\n)>\s*([^\n]{80,})", text)
    raw_essay = "\n".join(q.strip() for q in quotes if len(q.strip()) >= 80)
    num_match = re.search(r"(\d+)", sample_id)
    return {
        "sample_id": sample_id,
        "number": int(num_match.group(1)) if num_match else 99,
        "title": title,
        "exam": "真题样本",
        "category_id": category_id,
        "raw_prompt": raw_prompt,
        "raw_essay": raw_essay if len(raw_essay) >= 200 else None,
    }
