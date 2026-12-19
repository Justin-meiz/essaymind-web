"""Deterministic text metrics shared by RedlineGate, the Stage 3 consistency audit and the eval harness."""

from __future__ import annotations

import re
from typing import Any, Iterable

_STOP_CHARS = set("的了是在和与及之而以于为把被让给对从向中上下来去有不也都就说人我你他这那很最更才却并又或吗呢吧啊")

# Splits compound concept names: "乡土社会 vs 弱关系社会", "整体韧性（系统抗压）", "A/B", "A、B".
# NOTE: the Week-1 implementation used the character class `[（(vs\s]+`, which split on the *letters* v and s
# individually and only ever checked the first half of "A vs B" terms -> "弱关系社会" could leak into Day-7 unseen.
_TERM_SPLIT_RE = re.compile(r"\s*(?:[Vv][Ss]\.?|[（）()／/、|｜]|\s+)\s*")


def cjk_content_bigrams(text: str) -> set[str]:
    cleaned = "".join(ch for ch in (text or "") if ("\u4e00" <= ch <= "\u9fff") and ch not in _STOP_CHARS)
    if len(cleaned) < 2:
        return {cleaned} if cleaned else set()
    return {cleaned[i : i + 2] for i in range(len(cleaned) - 1)}


def bigram_jaccard(a: str, b: str) -> float:
    ba, bb = cjk_content_bigrams(a), cjk_content_bigrams(b)
    union = ba | bb
    return round(len(ba & bb) / len(union), 4) if union else 0.0


def bigram_echo_ratio(claim: str, prompt: str) -> float:
    """Measure how much of `claim` merely echoes `prompt` content bigrams."""
    bc, bp = cjk_content_bigrams(claim), cjk_content_bigrams(prompt)
    return round(len(bc & bp) / len(bc), 4) if bc else 0.0


def concept_term_parts(term: str, min_len: int = 2) -> list[str]:
    """Return the full term plus every meaningful sub-part (for leak detection)."""
    term = (term or "").strip()
    if not term:
        return []
    parts = [term]
    for p in _TERM_SPLIT_RE.split(term):
        p = p.strip().lstrip("的")
        if len(p) >= min_len and p not in parts and p.lower() != "vs":
            parts.append(p)
    return parts


def find_leaks(text: str, forbidden_terms: Iterable[str], min_len: int = 2) -> list[str]:
    leaks: list[str] = []
    for term in forbidden_terms:
        for part in concept_term_parts(term, min_len=min_len):
            if part in text and part not in leaks:
                leaks.append(part)
                break
    return leaks


def check_day7_transfer(
    raw_prompt: str,
    day7_prompt: str,
    concept_terms: list[str],
    source_domain: str = "",
    target_domain: str = "",
    *,
    core_objects: list[str] | None = None,
    strict_domains: bool = False,
    jaccard_max: float = 0.15,
) -> tuple[bool, dict[str, Any]]:
    """Day-7 far transfer: content-bigram Jaccard < 0.15, zero concept/core-object leak, forced domain shift.

    `core_objects` (Stage 1a lock phrases / blueprint keyTerms) must also appear 0 times.
    `strict_domains=True` fails closed when either domain is missing (the production gate uses this).
    """
    jaccard = bigram_jaccard(raw_prompt, day7_prompt)
    leaks = find_leaks(day7_prompt, concept_terms)
    # Core objects (lock phrases / keyTerms) shorter than 3 chars are generic function words ("如今", "时代"):
    # they are already covered by the bigram Jaccard budget, so only >=3-char objects are hard zero-leak.
    object_leaks = sorted({o.strip() for o in (core_objects or []) if len(o.strip()) >= 3 and o.strip() in day7_prompt})

    if source_domain and target_domain:
        domain_shifted = source_domain != target_domain
    else:
        domain_shifted = not strict_domains

    ok = (jaccard < jaccard_max) and not leaks and not object_leaks and domain_shifted and bool(day7_prompt.strip())
    return ok, {
        "jaccard": jaccard,
        "concept_leaks": leaks,
        "core_object_leaks": object_leaks,
        "domain_shifted": domain_shifted,
    }
