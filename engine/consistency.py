"""Stage 1a -> 1b lock immutability + Stage 3 cross-module 4-point consistency audit (deterministic, 0 LLM cost).

Four-point interlock (四点咬合), re-run *after* any Stage 3 patch is applied so an LLM patch can never re-break
an invariant that the Wave-2 module gates already verified:

    P1 审题锁锚  Stage 1a lock phrases == Stage 1b refinement phrases; Step-3 pre-write signal words come from the prompt.
    P2 概念锚    notebook concept IDs == blueprint.selectedConceptIds (closed bank, same order, bank term);
                 Step-4 suggestedTerms and pillar concepts only use words the student actually has in the notebook.
    P3 结构锚    full mode: one dissection fork per blueprint paragraphRole, bone indices 1..n;
                 bare mode: exactly 2 mechanism slices and no full-essay fields anywhere.
    P4 迁移锚    Day-7 domain != source domain, bigram Jaccard < 0.15, zero concept-name / core-object leak.
"""

from __future__ import annotations

import copy
import hashlib
import json
from typing import Any

from engine.text_metrics import check_day7_transfer


class LockMutationError(RuntimeError):
    """Raised when the frozen Stage 1a payload changes after it was streamed to the first screen."""


def canonical_sha256(obj: Any) -> str:
    blob = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def freeze_stage1a(stage1a: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Deep-copy the Stage 1a output and return (frozen_copy, fingerprint)."""
    frozen = copy.deepcopy(stage1a)
    return frozen, canonical_sha256(frozen)


def assert_lock_integrity(stage1a: dict[str, Any], expected_sha: str, where: str) -> None:
    actual = canonical_sha256(stage1a)
    if actual != expected_sha:
        raise LockMutationError(f"STAGE1A_LOCK_MUTATED at {where}: {expected_sha[:12]} -> {actual[:12]}")


freeze_stage1_truth = freeze_stage1a
assert_truth_integrity = assert_lock_integrity


def check_stage1a_lock_immutability(stage1a: dict[str, Any], blueprint: dict[str, Any]) -> list[str]:
    """Stage 1b may only *annotate* Stage 1a locks: same phrase set, no drops, no swaps, no injected extras."""
    issues: list[str] = []
    locked = [str(i.get("phrase", "")).strip() for i in stage1a.get("promptLocks", []) if str(i.get("phrase", "")).strip()]
    refined_list = [
        str(i.get("phrase", "")).strip() for i in blueprint.get("lockedLockRefinements", []) if str(i.get("phrase", "")).strip()
    ]
    refined = set(refined_list)
    for phrase in locked:
        if phrase not in refined:
            issues.append(f"LOCK_OVERRIDE_FORBIDDEN: Stage 1a phrase '{phrase}' missing in Stage 1b lockedLockRefinements")
    for phrase in refined_list:
        if phrase not in locked:
            issues.append(f"LOCK_INJECTION_FORBIDDEN: Stage 1b introduced new lock phrase '{phrase}' not unlocked in Stage 1a")
    dups = sorted({p for p in refined_list if refined_list.count(p) > 1})
    if dups:
        issues.append(f"LOCK_REFINEMENT_DUPLICATED: {dups}")
    for i, item in enumerate(blueprint.get("lockedLockRefinements", [])):
        if not str(item.get("refinement_note", "")).strip():
            issues.append(f"LOCK_REFINEMENT_EMPTY_NOTE [{i}] '{item.get('phrase', '')}'")
    return issues


def _notebook_vocabulary(notebook: dict[str, Any]) -> set[str]:
    vocab: set[str] = set()
    for key in ("concepts", "verbs", "extendedTerms"):
        for card in notebook.get(key, []) or []:
            term = str(card.get("term", "")).strip()
            if term:
                vocab.add(term)
            for kw in card.get("matchKeywords", []) or []:
                if str(kw).strip():
                    vocab.add(str(kw).strip())
    return vocab


def run_four_point_consistency_audit(
    modules: dict[str, Any],
    *,
    raw_prompt: str,
    mode: str,
    concept_bank_by_id: dict[str, dict[str, Any]],
) -> list[str]:
    """Return cross-module violations (empty == all four points interlock)."""
    issues: list[str] = []
    locks = modules.get("step1_locks", {}) or {}
    bp = modules.get("step1_blueprint", {}) or {}
    diss = modules.get("step2_dissection", {}) or {}
    nb = modules.get("notebook", {}) or {}
    sp = modules.get("summary_practice", {}) or {}
    tr = modules.get("step6_transfer", {}) or {}

    # P1 lock anchor
    issues.extend(f"P1_{v}" for v in check_stage1a_lock_immutability(locks, bp))
    lock_groups = {str(lk.get("group")) for lk in locks.get("promptLocks", [])}
    for li, lk in enumerate(sp.get("step3", {}).get("preWriteMap", {}).get("locks", []) or []):
        for w in lk.get("signalWords", []) or []:
            if str(w) not in raw_prompt:
                issues.append(f"P1_PREWRITE_SIGNAL_NOT_IN_PROMPT step3.preWriteMap.locks[{li}]: '{w}'")
        if lock_groups and str(lk.get("group")) not in lock_groups:
            issues.append(f"P1_PREWRITE_GROUP_UNANCHORED step3.preWriteMap.locks[{li}]: group '{lk.get('group')}'")

    # P2 concept anchor
    selected = list(bp.get("selectedConceptIds", []) or [])
    nb_ids = [str(c.get("id", "")) for c in nb.get("concepts", []) or []]
    if nb_ids != selected:
        issues.append(f"P2_CONCEPT_ID_MISMATCH notebook={nb_ids} blueprint={selected}")
    for ci, card in enumerate(nb.get("concepts", []) or []):
        bank = concept_bank_by_id.get(str(card.get("id", "")))
        if bank is None:
            issues.append(f"P2_UNKNOWN_CONCEPT notebook.concepts[{ci}]: '{card.get('id')}'")
        elif str(card.get("term", "")).strip() != str(bank.get("term", "")).strip():
            issues.append(f"P2_CONCEPT_TERM_SWAPPED notebook.concepts[{ci}]: '{card.get('term')}' != bank '{bank.get('term')}'")
    vocab = _notebook_vocabulary(nb)
    for t in sp.get("step4", {}).get("suggestedTerms", []) or []:
        if str(t).strip() not in vocab:
            issues.append(f"P2_PRACTICE_TERM_NOT_IN_NOTEBOOK step4.suggestedTerms: '{t}'")
    for pi, pillar in enumerate(sp.get("pillars", []) or []):
        for t in pillar.get("concepts", []) or []:
            if str(t).strip() not in vocab:
                issues.append(f"P2_PILLAR_CONCEPT_NOT_IN_NOTEBOOK pillars[{pi}]: '{t}'")

    # P3 structure anchor
    if mode == "full_reverse_verified":
        forks = diss.get("forks", []) or []
        roles = bp.get("paragraphRoles", []) or []
        if len(forks) != len(roles):
            issues.append(f"P3_FORK_ROLE_COUNT_MISMATCH forks={len(forks)} paragraphRoles={len(roles)}")
        bone_idx = [f.get("bone", {}).get("index") for f in forks if isinstance(f.get("bone"), dict)]
        if bone_idx and bone_idx != list(range(1, len(bone_idx) + 1)):
            issues.append(f"P3_BONE_INDEX_NOT_SEQUENTIAL {bone_idx}")
        if "mechanismSlices" in diss:
            issues.append("P3_MODE_CONTAMINATION full mode carries mechanismSlices")
    else:
        if len(diss.get("mechanismSlices", []) or []) != 2:
            issues.append(f"P3_BARE_SLICE_COUNT {len(diss.get('mechanismSlices', []) or [])} != 2")
        for forbidden in ("forks", "paragraphs", "reference_essay_text", "backfilled_paragraphs"):
            if forbidden in diss:
                issues.append(f"P3_BARE_ISOLATION_BREACH step2_dissection.{forbidden}")

    # P4 transfer anchor
    concept_terms = [str(concept_bank_by_id[c]["term"]) for c in selected if c in concept_bank_by_id]
    core_objects = [str(lk.get("phrase", "")) for lk in locks.get("promptLocks", [])]
    core_objects += [str(kt.get("term", "")) for kt in bp.get("conceptAnalysis", {}).get("keyTerms", [])]
    ok, meta = check_day7_transfer(
        raw_prompt,
        str(tr.get("day7", "")),
        concept_terms,
        str(bp.get("sourceDomain", "")),
        str(tr.get("targetDay7Domain", "")),
        core_objects=core_objects,
        strict_domains=True,
    )
    if not ok:
        issues.append(f"P4_DAY7_TRANSFER_BROKEN {meta}")
    return issues
