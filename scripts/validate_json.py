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
INDEX_PATH = os.path.join(ROOT, "index.html")
LOCAL_SERVER_PATH = os.path.join(ROOT, "scripts", "local_server.py")
WORKER_PATH = os.path.join(ROOT, "worker", "src", "worker.js")
MD_DIR = os.environ.get("ESSAYMIND_MD_DIR", "")

MD_MAP = {
    "sample_02": "学生版_样本2_广州一模59分.md",
    "sample_03": "学生版样板_样本3_深圳一模58分.md",
    "sample_07": "学生版_样本7_佛山一模58分.md",
    "sample_09": "学生版_样本9_南京二模56分.md",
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
META_NOISE_WORDS = [
    "AI味", "AI 味", "当贴纸", "硬贴标签", "贴标签喊口号",
    "不要求背学术", "不必硬背学术", "防自欺", "概念显微镜",
    "生活痛感", "底层机制", "大白话讲透", "硬甩名词",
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
        fe = fork.get("formulaExample")
        if fe is not None:
            if not isinstance(fe, dict):
                issues.append(f"INVALID_FORMULA_EXAMPLE ({fork['id']}): must be object")
            else:
                for fk in ("badTitle", "slipperyBad", "slipperyWhy", "goodTitle"):
                    if not str(fe.get(fk, "")).strip():
                        issues.append(f"MISSING_FORMULA_FIELD ({fork['id']}): {fk}")
                rsteps = fe.get("realSteps", [])
                if not isinstance(rsteps, list) or len(rsteps) < 2:
                    issues.append(f"INVALID_FORMULA_STEPS ({fork['id']}): need >= 2 realSteps")
                else:
                    for ri, rs in enumerate(rsteps):
                        if not isinstance(rs, dict) or not str(rs.get("tag", "")).strip() or not str(rs.get("text", "")).strip():
                            issues.append(f"MISSING_FORMULA_STEP ({fork['id']}[{ri}]): tag/text required")

    # Optional v5.1 checks: step1.promptLocks & step3.preWriteMap
    prompt_locks = step1.get("promptLocks")
    if prompt_locks is not None:
        if not isinstance(prompt_locks, list) or len(prompt_locks) < 1:
            issues.append("PROMPT_LOCKS_EMPTY: step1.promptLocks must be non-empty list")
        else:
            gloss_spans = []
            for pg in step1.get("promptGlossary", []):
                term = pg.get("term", "") if isinstance(pg, dict) else ""
                if term:
                    start = 0
                    while True:
                        pos = prompt_text.find(term, start)
                        if pos == -1:
                            break
                        gloss_spans.append((pos, pos + len(term), term))
                        start = pos + len(term)
            placed_locks = []
            for li, lk in enumerate(prompt_locks):
                if not isinstance(lk, dict):
                    issues.append(f"INVALID_PROMPT_LOCK (promptLocks[{li}]): must be object")
                    continue
                phrase = str(lk.get("phrase", ""))
                grp = str(lk.get("group", ""))
                glabel = str(lk.get("groupLabel", "")).strip()
                unlock = str(lk.get("unlock", "")).strip()
                if not phrase:
                    issues.append(f"MISSING_PROMPT_LOCK_FIELD (promptLocks[{li}]): phrase")
                if grp not in ("time", "actor", "result"):
                    issues.append(f"INVALID_PROMPT_LOCK_GROUP (promptLocks[{li}]): '{grp}'")
                if not glabel:
                    issues.append(f"MISSING_PROMPT_LOCK_FIELD (promptLocks[{li}]): groupLabel")
                if not unlock:
                    issues.append(f"MISSING_PROMPT_LOCK_FIELD (promptLocks[{li}]): unlock")
                if phrase:
                    if phrase not in prompt_text:
                        issues.append(f"PROMPT_LOCK_NOT_IN_PROMPT (promptLocks[{li}]): '{phrase}'")
                    else:
                        search_from = 0
                        found_span = None
                        while True:
                            pos = prompt_text.find(phrase, search_from)
                            if pos == -1:
                                break
                            cand = (pos, pos + len(phrase))
                            overlaps_gloss = any(not (cand[1] <= gs[0] or cand[0] >= gs[1]) for gs in gloss_spans)
                            overlaps_lock = any(not (cand[1] <= pl[0] or cand[0] >= pl[1]) for pl in placed_locks)
                            if not overlaps_gloss and not overlaps_lock:
                                found_span = cand
                                break
                            search_from = pos + 1
                        if found_span is None:
                            issues.append(f"PROMPT_LOCK_OVERLAP (promptLocks[{li}]): '{phrase}' overlaps another lock or promptGlossary")
                        else:
                            placed_locks.append(found_span)

    step3 = data.get("step3", {})
    pre_map = step3.get("preWriteMap")
    if pre_map is not None:
        if not isinstance(pre_map, dict):
            issues.append("INVALID_PREWRITE_MAP: step3.preWriteMap must be object")
        else:
            for mk in ("title", "subtitle"):
                if not str(pre_map.get(mk, "")).strip():
                    issues.append(f"MISSING_PREWRITE_FIELD: {mk}")
            mlocks = pre_map.get("locks")
            if not isinstance(mlocks, list) or len(mlocks) < 2:
                issues.append(f"PREWRITE_LOCKS_TOO_FEW: need >= 2")
            else:
                for mli, mlk in enumerate(mlocks):
                    if not isinstance(mlk, dict):
                        issues.append(f"INVALID_PREWRITE_LOCK (locks[{mli}])")
                        continue
                    if not str(mlk.get("step", "")).strip():
                        issues.append(f"MISSING_PREWRITE_LOCK_FIELD (locks[{mli}]): step")
                    if str(mlk.get("group", "")) not in ("time", "actor", "result"):
                        issues.append(f"INVALID_PREWRITE_LOCK_GROUP (locks[{mli}]): '{mlk.get('group', '')}'")
                    if not str(mlk.get("deduce", "")).strip():
                        issues.append(f"MISSING_PREWRITE_LOCK_FIELD (locks[{mli}]): deduce")
                    sws = mlk.get("signalWords")
                    if not isinstance(sws, list) or len(sws) == 0 or any(not str(x).strip() for x in sws):
                        issues.append(f"INVALID_PREWRITE_SIGNALWORDS (locks[{mli}])")
            khs = pre_map.get("keyHighlights")
            if not isinstance(khs, list) or len(khs) < 4 or any(not str(x).strip() for x in khs):
                issues.append("INVALID_PREWRITE_KEYHIGHLIGHTS: need >= 4 non-empty strings")

    # Optional v5.2 checks: step3.transferChain, notebook.concepts[].usageSentence, notebook.extendedTerms
    tchain = step3.get("transferChain")
    if tchain is not None:
        if not isinstance(tchain, dict):
            issues.append("INVALID_TRANSFER_CHAIN: step3.transferChain must be object")
        else:
            for tk in ("title", "limitNote", "formula"):
                if not str(tchain.get(tk, "")).strip():
                    issues.append(f"MISSING_TRANSFER_CHAIN_FIELD: {tk}")
            trs = tchain.get("transfers")
            if not isinstance(trs, list) or len(trs) < 2:
                issues.append("TRANSFER_CHAIN_TRANSFERS_TOO_FEW: need >= 2")
            else:
                for tri, tr in enumerate(trs):
                    if not isinstance(tr, dict) or not str(tr.get("topic", "")).strip() or not str(tr.get("apply", "")).strip():
                        issues.append(f"MISSING_TRANSFER_ITEM (transfers[{tri}]): topic/apply required")

    for ci, ccard in enumerate(concepts):
        if isinstance(ccard, dict) and "usageSentence" in ccard:
            if not str(ccard.get("usageSentence", "")).strip():
                issues.append(f"EMPTY_CONCEPT_USAGE_SENTENCE (concepts[{ci}])")

    ext_terms = data.get("notebook", {}).get("extendedTerms")
    if ext_terms is not None:
        if not isinstance(ext_terms, list) or len(ext_terms) < 1:
            issues.append("EXTENDED_TERMS_EMPTY: notebook.extendedTerms must be non-empty list")
        else:
            for ei, et in enumerate(ext_terms):
                if not isinstance(et, dict):
                    issues.append(f"INVALID_EXTENDED_TERM (extendedTerms[{ei}])")
                    continue
                for ek in ("id", "term", "plain", "usageSentence", "scenarios"):
                    if not str(et.get(ek, "")).strip():
                        issues.append(f"MISSING_EXTENDED_TERM_FIELD (extendedTerms[{ei}]): {ek}")

    # Optional v5 checks when upgraded fields are present
    deep_dims = step1.get("deepDims")
    if deep_dims is not None:
        if not isinstance(deep_dims, list) or len(deep_dims) < 3:
            issues.append(f"DEEP_DIMS_TOO_FEW: {len(deep_dims) if isinstance(deep_dims, list) else 'not list'} < 3")
        else:
            for di, dd in enumerate(deep_dims):
                for dk in ("dim", "question", "reveal"):
                    if not isinstance(dd, dict) or not str(dd.get(dk, "")).strip():
                        issues.append(f"MISSING_DEEPDIM_FIELD (deepDims[{di}]): {dk}")
                opts = dd.get("options", []) if isinstance(dd, dict) else []
                if not isinstance(opts, list) or len(opts) < 2:
                    issues.append(f"DEEPDIM_OPTIONS_TOO_FEW (deepDims[{di}])")
                else:
                    if not any(isinstance(o, dict) and o.get("isDeep") is True for o in opts):
                        issues.append(f"DEEPDIM_NO_ISDEEP (deepDims[{di}])")
                    for oi, opt in enumerate(opts):
                        for ok in ("key", "text", "feedback"):
                            if not isinstance(opt, dict) or not str(opt.get(ok, "")).strip():
                                issues.append(f"MISSING_DEEPDIM_OPT (deepDims[{di}][{oi}]): {ok}")

    for ci, ccard in enumerate(concepts):
        if not isinstance(ccard, dict):
            continue
        has_v5_micro = any(k in ccard for k in ("lifePain", "mechanism", "labelVsLogic", "crossPrompts"))
        if has_v5_micro:
            for ck in ("lifePain", "mechanism"):
                if not str(ccard.get(ck, "")).strip():
                    issues.append(f"MISSING_CONCEPT_MICRO_FIELD (concepts[{ci}]): {ck}")
            lvl = ccard.get("labelVsLogic")
            if not isinstance(lvl, dict) or not str(lvl.get("badLabel", "")).strip() or not str(lvl.get("goodLogic", "")).strip():
                issues.append(f"MISSING_LABEL_VS_LOGIC (concepts[{ci}]): badLabel/goodLogic required")
            cps = ccard.get("crossPrompts")
            if not isinstance(cps, list) or len(cps) < 2:
                issues.append(f"CROSS_PROMPTS_TOO_FEW (concepts[{ci}]): need >= 2")
            else:
                for cpi, cp in enumerate(cps):
                    if not isinstance(cp, dict) or not str(cp.get("topic", "")).strip() or not str(cp.get("how", "")).strip():
                        issues.append(f"MISSING_CROSS_PROMPT (concepts[{ci}][{cpi}]): topic/how required")

    step6 = data.get("step6", {})
    for wi, wu in enumerate(step6.get("warmup", [])):
        if isinstance(wu, dict) and "options" in wu:
            wopts = wu.get("options", [])
            if not isinstance(wopts, list) or len(wopts) < 2:
                issues.append(f"WARMUP_OPTIONS_TOO_FEW (warmup[{wi}])")
            else:
                if not any(isinstance(o, dict) and o.get("isBest") is True for o in wopts):
                    issues.append(f"WARMUP_NO_ISBEST (warmup[{wi}])")
                for woi, wo in enumerate(wopts):
                    if not isinstance(wo, dict) or not str(wo.get("key", "")).strip() or not str(wo.get("text", "")).strip():
                        issues.append(f"MISSING_WARMUP_OPT (warmup[{wi}][{woi}]): key/text required")

    for gkey in ("day3Guide", "day7Guide"):
        gd = step6.get(gkey)
        if gd is not None:
            if not isinstance(gd, dict):
                issues.append(f"INVALID_GUIDE ({gkey}): must be object")
            else:
                for gk in ("coreLens", "pitfall"):
                    if not str(gd.get(gk, "")).strip():
                        issues.append(f"MISSING_GUIDE_FIELD ({gkey}): {gk}")
                for lk in ("steps", "selfChecks"):
                    arr = gd.get(lk)
                    if not isinstance(arr, list) or len(arr) == 0 or any(not str(x).strip() for x in arr):
                        issues.append(f"INVALID_GUIDE_LIST ({gkey}): {lk} must be non-empty string list")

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
        for mnw in META_NOISE_WORDS:
            if mnw in val:
                issues.append(f"META_NOISE_WORD '{mnw}' at {path}: {val[:50]}")
        for sr in SECRET_RES:
            if sr.search(val):
                issues.append(f"SECRET_LEAK at {path}")
        dm = DECOR_KNIFE_RE.search(val)
        if dm:
            issues.append(f"DECOR_WORD '{dm.group(0)}' at {path}: {val[:50]}")

    return quote_count, span_count, concept_count, issues

SAFE_TEMPLATE_JSON_RE = re.compile(
    r'accept="\.json,application/json"|application/json|\.json\(\)|a\.download\s*=\s*`[^`]*\.json`|endsWith\([\'\"]\.json[\'\"]\)|JSON\.(?:parse|stringify)'
)
SAFE_TEMPLATE_CSS_PCT_RE = re.compile(r'(?:width|height|min-width|max-width)\s*:\s*100%|,\s*100%\)')
PROMPT_CONST_START_RE = re.compile(r'^\s*(?:const|let|var)\s+[A-Z0-9_]*PROMPT\s*=\s*`')
UNESCAPED_BACKTICK_RE = re.compile(r'(?<!\\)(?:\\\\)*`')

def validate_template():
    issues = []
    if not os.path.exists(TEMPLATE_PATH):
        return [f"TEMPLATE_NOT_FOUND: {TEMPLATE_PATH}"]
    text = open(TEMPLATE_PATH, encoding="utf-8").read()
    tpl_banned = list(BANNED_WORDS) + ["瞬间", "CRISP"]
    in_prompt_const = False
    for lineno, line in enumerate(text.splitlines(), 1):
        is_prompt_line = False
        if not in_prompt_const:
            pm = PROMPT_CONST_START_RE.match(line)
            if pm:
                is_prompt_line = True
                rest = line[pm.end():]
                if not UNESCAPED_BACKTICK_RE.search(rest):
                    in_prompt_const = True
        else:
            is_prompt_line = True
            if UNESCAPED_BACKTICK_RE.search(line):
                in_prompt_const = False
        for dw in DECOR_WORDS_TEMPLATE:
            if dw in line:
                issues.append(f"TEMPLATE_DECOR_WORD '{dw}' at line {lineno}: {line.strip()[:80]}")
        for jw in JARGON_WORDS:
            if jw in line:
                issues.append(f"TEMPLATE_JARGON_WORD '{jw}' at line {lineno}: {line.strip()[:80]}")
        if not is_prompt_line:
            for mnw in META_NOISE_WORDS:
                if mnw in line:
                    issues.append(f"TEMPLATE_META_NOISE '{mnw}' at line {lineno}: {line.strip()[:80]}")
        line_no_css_pct = SAFE_TEMPLATE_CSS_PCT_RE.sub("", line)
        for bw in tpl_banned:
            target_line = line_no_css_pct if bw == "100%" else line
            if bw in target_line:
                issues.append(f"TEMPLATE_BANNED_WORD '{bw}' at line {lineno}: {line.strip()[:80]}")
        line_clean_json = SAFE_TEMPLATE_JSON_RE.sub("", line)
        bm = BACKEND_RE.search(line_clean_json)
        if bm:
            issues.append(f"TEMPLATE_BACKEND_LEAK '{bm.group(0)}' at line {lineno}: {line.strip()[:80]}")
        for sr in SECRET_RES:
            if sr.search(line):
                issues.append(f"SECRET_LEAK in template.html at line {lineno}")
        dm = DECOR_KNIFE_RE.search(line)
        if dm:
            issues.append(f"TEMPLATE_DECOR_WORD '{dm.group(0)}' at line {lineno}: {line.strip()[:80]}")
    return issues

MOAT_LEAK_TOKENS = [
    "AI_GENERATE_PROMPT",
    "AI_DIAGNOSE_PROMPT",
    "GENERATE_SYSTEM",
    "DIAGNOSE_SYSTEM",
    "btn-toggle-prompt",
    "查看 AI 老师批改规则",
    "逆向提炼自 58 分标杆范文",
    "双轨文风与 4 条逆向语言法则",
    "[I · Instructions 核心逻辑铁律]",
    "[P · Pattern & Few-Shot 58 分标杆仿写范例]",
    "严禁同义反复：绝不能用",
    "只剪 3 个贴合论点的连续动作",
    "/api/prompts",
    "callZhipuByok",
    "byok-input",
    "BYOK_KEY",
]


def validate_moat_clean():
    issues = []
    targets = [
        ("src/template.html", TEMPLATE_PATH),
        ("index.html", INDEX_PATH),
        ("scripts/local_server.py", LOCAL_SERVER_PATH),
        ("worker/src/worker.js", WORKER_PATH),
    ]
    for label, path in targets:
        if not os.path.exists(path):
            issues.append(f"MOAT_TARGET_MISSING: {label}")
            continue
        content = open(path, encoding="utf-8").read()
        for tok in MOAT_LEAK_TOKENS:
            if tok in content:
                issues.append(f"MOAT_LEAK '{tok}' in {label}")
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
        print(f"[FAIL] src/template.html: {len(tpl_issues)} issues")
        for iss in tpl_issues:
            print("   -", iss)
    else:
        print("[PASS] src/template.html (decor_clean=100%, meta_clean=100%)")

    moat_issues = validate_moat_clean()
    if moat_issues:
        all_ok = False
        print(f"[FAIL] moat_guard: {len(moat_issues)} issues")
        for iss in moat_issues:
            print("   -", iss)
    else:
        print("[PASS] moat_guard (public frontend & repo server 100% prompt-free)")
    sys.exit(0 if all_ok else 1)

if __name__ == "__main__":
    main()
