"""
EssayMind v5.1 教研生产 Agent 流水线（适配 Antigravity run_workflow）

用法示例（由总指挥 Agent 通过 run_workflow 工具调用）：
  Args = {
    "sample_id": "sample_06",
    "sample_number": 6,
    "category_id": "cat_01",
    "source_md": "/abs/path/to/学生版_样本6_深圳二模59分.md",
    "md_dir": "/abs/path/to/dir_containing_source_md",
    "repo_root": "/abs/path/to/essaymind-web"
  }

分层模型配比：
  - 工位 1（原文核验提取）：flash（轻量快速）
  - 工位 2（按题型挂载单篇金标精拆）：inherit（Gemini 4 Neon 旗舰推理）
  - 工位 3（机器门卫校验）：本地 Python scripts/validate_json.py 自动循环打回
  - 工位 4（独立体感与纯净度质检）：inherit（全新上下文 Gemini 4 Neon）
"""
import json
import os
import subprocess

GOLDEN_BY_CATEGORY = {
    "cat_01": "data/samples/sample_02.json",
    "cat_02": "data/samples/sample_03.json",
    "cat_03": "data/samples/sample_07.json",
    "cat_04": "data/samples/sample_09.json",
    "cat_05": "data/samples/sample_18.json",
}

sample_id = args["sample_id"]
sample_number = int(args["sample_number"])
category_id = args["category_id"]
source_md = args["source_md"]
md_dir = args.get("md_dir", os.path.dirname(source_md))
repo_root = args.get("repo_root", WORKSPACES[0] if WORKSPACES else os.getcwd())

golden_rel = GOLDEN_BY_CATEGORY[category_id]
golden_path = os.path.join(repo_root, golden_rel)
out_json = os.path.join(repo_root, "data", "samples", f"{sample_id}.json")
schema_path = os.path.join(repo_root, "data", "schema.json")
concept_bank_path = os.path.join(repo_root, "data", "concept_bank.json")
rules_path = os.path.join(repo_root, ".agents", "rules", "essaymind-first-principles.md")
skill_path = os.path.join(repo_root, ".agents", "skills", "essaymind-factory", "SKILL.md")
validator_path = os.path.join(repo_root, "scripts", "validate_json.py")


def run_validator():
    env = os.environ.copy()
    env["ESSAYMIND_MD_DIR"] = md_dir
    proc = subprocess.run(
        ["python", validator_path],
        cwd=repo_root,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return proc.returncode, (proc.stdout + "\n" + proc.stderr).strip()


# === 工位 1：轻量快速模型提取并核验原文事实 ===
phase("1. 原文核验与事实抽提")
extract_schema = {
    "type": "object",
    "required": ["exam", "title", "is_teacher_demo", "prompt_verbatim", "paragraph_count", "flaws_and_typos_summary"],
    "properties": {
        "exam": {"type": "string"},
        "title": {"type": "string"},
        "is_teacher_demo": {"type": "boolean"},
        "prompt_verbatim": {"type": "string"},
        "paragraph_count": {"type": "integer"},
        "flaws_and_typos_summary": {"type": "string"},
    },
}
facts = await agent(
    prompt=f"""你是 EssayMind 流水线工位 1（原文查证员）。只读不改文件。
请读取原始范文底稿：{source_md}
精确提取以下信息并通过 finish 返回：
1. 考试出处（exam）、文章标题（title）、是否老师示范文（is_teacher_demo）；
2. 逐字保真的完整题干（prompt_verbatim）；
3. 考场原文自然段数（paragraph_count）；
4. 底稿中明确标注的转写错字、考生真实原病、以及需要注意的引用/名言核验点（flaws_and_typos_summary）。""",
    schema=extract_schema,
    role=f"查证提取 {sample_id}",
    model="flash",
)
log("工位 1 查证完成：", json.dumps(facts, ensure_ascii=False))


# === 工位 2：Gemini 4 Neon 按题型挂载单篇金标精拆 ===
phase("2. Neon 按题型金标精拆与生成")
producer = agent(
    prompt=f"""你是 EssayMind 流水线工位 2（教研拆解架构师）。你只负责编写和修改唯一目标文件：{out_json}，严禁修改任何其他文件。

请先依次读取以下 5 份参照文件（严格只加载本题型对应的 1 篇镇店金标，不要读其他篇）：
1. 常驻铁律：{rules_path}
2. 工厂手册：{skill_path}
3. 格式规范：{schema_path}
4. 跨学科概念零件仓：{concept_bank_path}
5. 同类镇店金标（{category_id}）：{golden_path}
6. 本篇原始底稿：{source_md}

工位 1 查证摘要：{json.dumps(facts, ensure_ascii=False)}

严格要求：
- id="{sample_id}", number={sample_number}, categoryId="{category_id}"；
- 所有 exact_quote 与底稿原文 100% 逐字一致，所有 quoteSpan/glossary.term 为 exact_quote 精确子串，所有 keyTerms.term 为 step1.prompt 精确子串；
- 3 条 knives、3 条 bone、6 条 pillars、2 张核心概念卡（优先复用或按门槛扩充 concept_bank）、3 张动词卡、4 阶 deepDims、核心段 hasFormula+formulaExample、2 道微情境 warmup、day3Guide 与 day7Guide；
- 死守「前台手术室纯净」铁律：零泛化空评、零 AI 味口号、零后台元说教词、零禁词/装饰词/黑话。""",
    schema={"type": "string"},
    role=f"Neon 精拆 {sample_id}",
    model="inherit",
)

draft_note = await producer(f"请基于底稿与同类金标，生成完整纯净的 v5.1 题包文件 {out_json}。")
log("工位 2 首稿完成：", draft_note)


# === 工位 3：机器门卫校验 + 自动打回重修循环 ===
phase("3. 机器门卫校验与自动返工")
max_fix_rounds = 2
passed = False
last_val_out = ""

for attempt in range(max_fix_rounds + 1):
    rc, out = run_validator()
    last_val_out = out
    log(f"validate_json.py 第 {attempt + 1} 次运行 (exit={rc})：\n{out}")
    if rc == 0:
        passed = True
        break
    if attempt < max_fix_rounds:
        fix_note = await producer(
            f"scripts/validate_json.py 校验未通过，请仅修复 {out_json} 中的以下全部报错并重新保存：\n{out}"
        )
        log(f"工位 2 自动返工第 {attempt + 1} 轮：", fix_note)

if not passed:
    del producer
    raise RuntimeError(f"{sample_id} 经 {max_fix_rounds} 轮自动修复仍未通过 validate_json.py：\n{last_val_out}")


# === 工位 4：全新上下文独立质检官（Neon）专审泛化与体感 ===
phase("4. 独立纯净度与体感质检")
review_schema = {
    "type": "object",
    "required": ["verdict", "issues"],
    "properties": {
        "verdict": {"type": "string", "enum": ["PASS", "REVISE"]},
        "issues": {
            "type": "array",
            "items": {"type": "string"},
        },
    },
}

review = await agent(
    prompt=f"""你是 EssayMind 独立纯净度与体感质检官（只读不改文件）。
请读取：
1. 常驻铁律：{rules_path}
2. 工厂反面案例库：{skill_path}
3. 待审成品：{out_json}

严苛核查每一句学生可见文案：
1. 是否存在“泛化空评”（学生看完没画面、没体感，如“切中本质”“论点立刻变硬”“空泛说教”）；
2. 是否混入与当前知识点无关的元说教、反 AI 味口号或背词说教；
3. 概念卡与换壳迁移题是否真正落到了具体生活画面与因果齿轮上，而非贴标签。

无硬伤返回 verdict="PASS"；有硬伤返回 verdict="REVISE" 并精确列出字段路径与具体改法。""",
    schema=review_schema,
    role=f"独立质检 {sample_id}",
    model="inherit",
)
log("工位 4 独立质检结论：", json.dumps(review, ensure_ascii=False))

if review["verdict"] == "REVISE" and review["issues"]:
    refine_note = await producer(
        f"独立质检官指出以下体感/泛化问题，请逐条精修 {out_json}（严禁改动 exact_quote/quoteSpan/glossary.term）：\n"
        + "\n".join(f"- {x}" for x in review["issues"])
    )
    log("工位 2 体感精修完成：", refine_note)
    rc, out = run_validator()
    log(f"精修后终检 validate_json.py (exit={rc})：\n{out}")
    if rc != 0:
        del producer
        raise RuntimeError(f"{sample_id} 体感精修后校验失败：\n{out}")

del producer
print(json.dumps({"status": "SUCCESS", "sample_id": sample_id, "out_json": out_json, "review": review}, ensure_ascii=False))
