#!/usr/bin/env python3
"""
EssayMind v4.1 JSON Pack Validator
Checks:
1. Required fields & structural invariants (3 bones, 2 concepts + 3 verbs = 5 notebook cards, Day 3/7 warmup).
2. 100% glossary term presence inside verbatim exact_quote paragraphs.
3. Optional verbatim exact_quote check against source Markdown directory (via ESSAYMIND_MD_DIR env var).
4. Zero backend leakage & zero banned hype words outside exact_quote.
"""
import json, os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLES_DIR = os.path.join(ROOT, "data", "samples")
TEMPLATE_PATH = os.path.join(ROOT, "src", "template.html")
MD_DIR = os.environ.get("ESSAYMIND_MD_DIR", "")

MD_MAP = {
    "sample_02": "学生版_样本2_广州一模59分.md",
    "sample_03": "学生版样板_样本3_深圳一模58分.md",
    "sample_18": "学生版_样本18_全国一卷58+纯议论.md",
}

BACKEND_RE = re.compile(r'\b(O[1-9]|O1[0-5]|P[1-9]|P1[0-8]|T[1-4])\b|公理\d|路由[A-E]|verified_|disputed|file://|\.json\b|\.txt\b')
BANNED_WORDS = ["碾压", "秒杀", "彻底", "一键", "坐实", "真金白银", "微米级", "100%", "完美", "血肉"]
DECOR_WORDS_JSON = [
    "🦴", "骨头", "岔路", "闯关", "排雷", "X 光", "X光",
    "去滤镜", "猜棋", "随手译", "一键", "这一刀", "一刀劈开",
]
DECOR_KNIFE_RE = re.compile(r'刀\s?[1-6]')
DECOR_WORDS_TEMPLATE = [
    "🦴", "骨头", "岔路", "闯关", "排雷", "X 光", "X光",
    "去滤镜", "猜棋", "随手译", "聚光灯", "摸骨", "一键", "这一刀", "一刀劈开",
]
JARGON_WORDS = [
    "打通心理机制", "打通了心理机制", "拉出高分差", "埋引线",
    "浅层归因", "升格公共危机", "双向合谋", "留暗线", "因果锁死",
]
SECRET_RES = [
    re.compile(r'[0-9a-f]{32}\.[A-Za-z0-9]{16}'),
    re.compile(r'sk-[A-Za-z0-9]{20,}'),
    re.compile(r'LLM_API_KEY\s*=\s*\S+'),
]

def norm_quote(s: str) -> str:
    s = s.replace("**", "").replace("“", '"').replace("”", '"').replace("‘", "'").replace("’", "'")
    return re.sub(r'\s+', '', s)

def walk_strings(obj, path="", skip_exact_quote=False):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if skip_exact_quote and k == "exact_quote":
                continue
            yield from walk_strings(v, f"{path}.{k}", skip_exact_quote)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk_strings(v, f"{path}[{i}]", skip_exact_quote)
    elif isinstance(obj, str):
        yield path, obj

def validate_sample(json_path):
    data = json.load(open(json_path, encoding="utf-8"))
    sid = data["id"]
    issues = []

    if len(data.get("knives", [])) != 3:
        issues.append(f"knives count != 3 ({len(data.get('knives', []))})")
    bones = [f["bone"] for f in data.get("step2", []) if f.get("bone")]
    if len(bones) != 3:
        issues.append(f"bones count != 3 ({len(bones)})")
    concepts = data.get("notebook", {}).get("concepts", [])
    verbs = data.get("notebook", {}).get("verbs", [])
    if len(concepts) != 2 or len(verbs) != 3:
        issues.append(f"notebook cards invalid: concepts={len(concepts)}, verbs={len(verbs)}")
    warmup = data.get("step6", {}).get("warmup", [])
    if len(warmup) < 2:
        issues.append(f"warmup count < 2 ({len(warmup)})")

    pillars = data.get("pillars")
    if pillars is not None:
        if not isinstance(pillars, list) or len(pillars) != 6:
            issues.append(f"PILLARS_COUNT_INVALID: {len(pillars) if isinstance(pillars, list) else 'not list'} != 6")
        else:
            for pi, pil in enumerate(pillars):
                for pk in ("name", "principle", "how", "jumpTo"):
                    if not isinstance(pil, dict) or not str(pil.get(pk, "")).strip():
                        issues.append(f"MISSING_PILLAR_FIELD (pillars[{pi}]): {pk}")

    step1 = data.get("step1", {})
    prompt_text = step1.get("prompt", "")
    ca = step1.get("conceptAnalysis")
    concept_count = 0
    if not isinstance(ca, dict):
        issues.append("MISSING_CONCEPT_ANALYSIS: step1.conceptAnalysis missing")
    else:
        key_terms = ca.get("keyTerms", [])
        concept_count = len(key_terms)
        if concept_count < 2:
            issues.append(f"CONCEPT_TERMS_TOO_FEW: {concept_count} < 2")
        for ti, kt in enumerate(key_terms):
            for rk in ("term", "literal", "essence", "notThis"):
                if not isinstance(kt, dict) or not str(kt.get(rk, "")).strip():
                    issues.append(f"MISSING_KEYTERM_FIELD (keyTerms[{ti}]): {rk}")
            term = kt.get("term", "") if isinstance(kt, dict) else ""
            if term and term not in prompt_text:
                issues.append(f"CONCEPT_TERM_NOT_IN_PROMPT: '{term}'")
        rel = ca.get("relation", {})
        if not isinstance(rel, dict) or not str(rel.get("type", "")).strip() or not str(rel.get("explain", "")).strip():
            issues.append("MISSING_CONCEPT_RELATION: type/explain required")
        if not str(ca.get("coreIssue", "")).strip():
            issues.append("MISSING_CORE_ISSUE")
        if not str(ca.get("authorThesis", "")).strip():
            issues.append("MISSING_AUTHOR_THESIS")
        angles = ca.get("angles", [])
        if len(angles) < 3:
            issues.append(f"ANGLES_TOO_FEW: {len(angles)} < 3")
        author_level_count = 0
        for ai, ang in enumerate(angles):
            for rk in ("level", "text", "verdict"):
                if not isinstance(ang, dict) or not str(ang.get(rk, "")).strip():
                    issues.append(f"MISSING_ANGLE_FIELD (angles[{ai}]): {rk}")
            if isinstance(ang, dict) and ang.get("isAuthorLevel") is True:
                author_level_count += 1
        if author_level_count != 1:
            issues.append(f"AUTHOR_LEVEL_COUNT_INVALID: {author_level_count} != 1")

    md_norm = None
    if MD_DIR and sid in MD_MAP:
        md_file = os.path.join(MD_DIR, MD_MAP[sid])
        if os.path.exists(md_file):
            md_norm = norm_quote(open(md_file, encoding="utf-8").read())

    quote_count = 0
    span_count = 0
    for fork in data.get("step2", []):
        for p in fork.get("paragraphs", []):
            quote_count += 1
            q = p["exact_quote"]
            if md_norm is not None and norm_quote(q) not in md_norm:
                issues.append(f"EXACT_QUOTE_MISMATCH in {fork['id']} ({p['label']}): {q[:60]}")
        fork_text = "".join(p["exact_quote"] for p in fork.get("paragraphs", []))
        for g in fork.get("glossary", []):
            if g["term"] not in fork_text:
                issues.append(f"GLOSSARY_TERM_NOT_IN_QUOTE ({fork['id']}): '{g['term']}'")
        for mi, ms in enumerate(fork.get("microSteps", [])):
            if isinstance(ms, dict):
                span_count += 1
                qs = ms.get("quoteSpan", "")
                if not qs or qs not in fork_text:
                    issues.append(f"QUOTE_SPAN_MISMATCH ({fork['id']} step {mi+1}): '{qs[:50]}'")
                for req_k in ("label", "promptBridge", "whyNext", "ifSkipped"):
                    if not ms.get(req_k):
                        issues.append(f"MISSING_MICROSTEP_FIELD ({fork['id']} step {mi+1}): {req_k}")

    check_banned = list(BANNED_WORDS) + ([] if sid == "sample_03" else ["瞬间"])
    for path, val in walk_strings(data, sid, skip_exact_quote=True):
        if path.endswith(".quoteSpan"):
            continue
        m = BACKEND_RE.search(val)
        if m:
            issues.append(f"BACKEND_LEAK at {path}: {m.group(0)}")
        for w in check_banned:
            if w in val:
                issues.append(f"BANNED_WORD '{w}' at {path}: {val[:50]}")
        for dw in DECOR_WORDS_JSON:
            if dw in val:
                issues.append(f"DECOR_WORD '{dw}' at {path}: {val[:50]}")
        for jw in JARGON_WORDS:
            if jw in val:
                issues.append(f"JARGON_WORD '{jw}' at {path}: {val[:50]}")
        for sr in SECRET_RES:
            if sr.search(val):
                issues.append(f"SECRET_LEAK at {path}")
        dm = DECOR_KNIFE_RE.search(val)
        if dm:
            issues.append(f"DECOR_WORD '{dm.group(0)}' at {path}: {val[:50]}")

    return quote_count, span_count, concept_count, issues

def validate_template():
    issues = []
    if not os.path.exists(TEMPLATE_PATH):
        return [f"TEMPLATE_NOT_FOUND: {TEMPLATE_PATH}"]
    text = open(TEMPLATE_PATH, encoding="utf-8").read()
    for lineno, line in enumerate(text.splitlines(), 1):
        for dw in DECOR_WORDS_TEMPLATE:
            if dw in line:
                issues.append(f"TEMPLATE_DECOR_WORD '{dw}' at line {lineno}: {line.strip()[:80]}")
        for jw in JARGON_WORDS:
            if jw in line:
                issues.append(f"TEMPLATE_JARGON_WORD '{jw}' at line {lineno}: {line.strip()[:80]}")
        for sr in SECRET_RES:
            if sr.search(line):
                issues.append(f"SECRET_LEAK in template.html at line {lineno}")
        dm = DECOR_KNIFE_RE.search(line)
        if dm:
            issues.append(f"TEMPLATE_DECOR_WORD '{dm.group(0)}' at line {lineno}: {line.strip()[:80]}")
    return issues

def main():
    files = sorted(f for f in os.listdir(SAMPLES_DIR) if f.endswith(".json"))
    all_ok = True
    for fname in files:
        qcount, scount, ccount, issues = validate_sample(os.path.join(SAMPLES_DIR, fname))
        if issues:
            all_ok = False
            print(f"[FAIL] {fname} (quotes={qcount}, spans={scount}, concepts={ccount}): {len(issues)} issues")
            for iss in issues:
                print("   -", iss)
        else:
            print(f"[PASS] {fname} (quotes={qcount}, logic_spans={scount}, concepts={ccount}, bones=3, cards=5, anchored=100%, clean=100%)")

    tpl_issues = validate_template()
    if tpl_issues:
        all_ok = False
        print(f"[FAIL] src/template.html: {len(tpl_issues)} decor issues")
        for iss in tpl_issues:
            print("   -", iss)
    else:
        print("[PASS] src/template.html (decor_clean=100%)")
    sys.exit(0 if all_ok else 1)

if __name__ == "__main__":
    main()
