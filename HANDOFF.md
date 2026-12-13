# EssayMind 零上下文 Agent 交接包与踩坑总手册（v4.1）

> **更新日期**：2026-12-13  
> **适用对象**：刚刚进入全新对话、没有任何历史上下文的下一任 AI Agent（以及项目负责人随时复查）。  
> **核心目标**：让 0 上下文的新 Agent 在 **2 分钟内** 摸清全部资产位置、已做完什么、下一步该做什么、哪些坑绝对不能再踩，直接无缝接手。

---

## 一、项目一句话定位与沟通铁律

- **项目名称**：EssayMind（高中思辨议论文逆向拆解与科学记忆系统）。
- **当前阶段**：**Phase 1（0 → 1 样板验证期，0 API 成本）**——用高含金量的权威范文拆解 + 零服务器成本的纯前端互动网页，先给真实语文老师和后续学生试玩打磨手感，**暂不接入付费大模型 API**。
- **对用户的沟通铁律（务必遵守）**：
  1. **不要默认用户懂任何工程黑话**。提到 `JSON`、`Schema`、`前端/静态网页`、`localStorage`、`GitHub Pages`、`API`、`部署` 时，必须顺手用一句日常大白话解释它是什么、有什么用。
  2. **目前用户手头最核心的评测资源是语文老师**（暂时还不方便直接大规模找学生测），因此网页里专门做了「老师审阅模式」方便老师把关内容尺度并一键复制微信反馈。

---

## 二、唯一事实来源（Single Source of Truth）全资产地图

### 1. 代码仓库与在线体验网址（GitHub）
- **在线可点击网址（手机/电脑/微信直开）**：`https://justin-meiz.github.io/essaymind-web/`
- **GitHub 公开仓库**：`https://github.com/Justin-meiz/essaymind-web`（分支：`main`，根目录 `index.html` 直接托管 GitHub Pages）
- **仓库核心文件**：
  - `data/schema.json`：v4.1 统一题包 JSON 格式规范（含逐句聚光灯锚点 `quoteSpan` 与删步实验 `ablation`）
  - `data/categories.json`：5 大题型、18 篇标杆的完整目录（当前样本 2、3、18 为 `"status": "ready"`，其余 15 篇为 `"status": "queued"`）
  - `data/samples/sample_{02,03,18}.json`：已编译并通过 100% 校验的 3 篇代表作 JSON 题包
  - `src/template.html`：零外部依赖的互动网页源码（Vanilla HTML/CSS/JS）
  - `scripts/validate_json.py`：自动化质检脚本（校验结构、逐句锚点、随手译锚定、禁词、零后台代号）
  - `scripts/build_single.py`：一键将 `src/template.html` + `data/*.json` 编译成根目录单文件 `index.html`
  - `HANDOFF.md`：仓库内同步维护的交接文档

### 2. Google Drive 资产地图（全部精确 ID）
- **项目总库根目录 `AI作文项目_EssayMind_总库`**：`1Z0GNmwAtbn8beLGrsiUYY9NL9b8AMX-8`
- **项目唯一总纲 v4 定稿**（`EssayMind_项目唯一总纲_v4定稿.md`）：`1EM_fHPPn_kQrJ1uUSgg6MK_TkizUkPJ8`
- **交接与冷备份目录 `00_GitHub交接与完整项目包`**：`1yDWUtG-ZkjoKa4sGvMkPIKgVEDcJqi0k`
  - `00_项目总览与交接说明.md`：`1nhKLdpBMoEld09OEfRDqnvsa2skOvCfG`
  - `essay-ai_完整云端代码包_2026-12-12.zip`（含 380 篇原始语料冷备份，**绝不可推到公开 GitHub**）：`1lqwaucSlOnafHbtfIRYjI7lCGsEKiyha`
- **研究员版原始报告（只读留底，严禁改动）**：`1X_mxqmorx7YoTDmJVxI-l1OBd7dKoml2`
- **学生版 v4.1 标杆库根目录 `学生版大白话解剖报告（v4标准）`**：`1hUTpmepWJfJ7ivfd-hikz-v--QsSR8zp`
  - 总目录 `00_学生版_总目录与使用指南.md`：`1bLT2KIzOJ-eKCJcXhgHgFHSSVnMNg4Xv`
  - 诊断与改写规范 `99_学生视角问题诊断与改写规范.md`：`1YzY72S_5fuiGtQCdDLZK1L8DO7E7mroR`

#### 全部 18 篇学生版 v4.1 文档（已按 5 类归档 Drive）

| 分类文件夹（Drive ID） | 样本 | 文件名 | Drive 文件 ID | 网页 JSON 状态 |
| :--- | :-: | :--- | :--- | :-: |
| **01_二元思辨与立场边界类**<br>`129Dd9d4kJgC64zZ6jgy0rEzUG6hhvVC_` | 2 | `学生版_样本2_广州一模59分.md` | `1x0sjdl_YakCidLJtuuj7PWqeSKF__RQr` | **✅ 已上线** (`sample_02.json`) |
| 〃 | 6 | `学生版_样本6_深圳二模59分.md` | `1b798KjaF9Q4rW8d6dV9CVQuINYTkINb2` | 待编译导入 |
| 〃 | 8 | `学生版_样本8_湖衢丽联考名师示范.md` | `1bJRMgXeTW7JKwaxxL87sSPTIw6o3lAPw` | 待编译导入 |
| 〃 | 5 | `学生版_样本5_上海高考名师示范.md` | `1Lx5N-yLNpOuunqM4mcpj2jy-dbDnVz2K` | 待编译导入 |
| 〃 | 15 | `学生版_样本15_广东综测58分.md` | `1M6Gkvcs-q7Zl1p_bNgWAR_pJRTbW4eFQ` | 待编译导入 |
| **02_当代现象归因与认知突破类**<br>`10nu8rV335CM8oZINltI-O26xLJQd_-ED` | 3 | `学生版_样本3_深圳一模58分.md` | `1pfohnFPHiGCYn5vfphT9tsVSRbs-ST3u` | **✅ 已上线** (`sample_03.json`) |
| 〃 | 11 | `学生版_样本11_宝安一模58分.md` | `1qmyLhkNb88LD9vyfRT5f3rBlnrsvPQKL` | 待编译导入 |
| 〃 | 12 | `学生版_样本12_佛山二模1号标杆.md` | `1Zmo7liUrlANsFAuR8gcTO2gK3HEdsg-D` | 待编译导入 |
| 〃 | 13 | `学生版_样本13_广州一模58分.md` | `1Gaui8F3ysiJuCvX14Ec7bc5KA8cr1JR-` | 待编译导入 |
| 〃 | 16 | `学生版_样本16_广州调研58分.md` | `1-dzbocmCi7vrnJ-WTFA5RogY6Q4AKSmS` | 待编译导入 |
| **03_跨学科隐喻与物象迁移类**<br>`1CJtxVYE5qxe4nZWpsueYOHLSPRHTBr_R` | 7 | `学生版_样本7_佛山一模58分.md` | `1X9jxRk3Qa7ZQe_Y3qS2M9bawuBR7iuUm` | 待编译导入 |
| 〃 | 14 | `学生版_样本14_南京盐城1号标杆.md` | `1_8CRDDOFmvE_aHpZ5GmhcKeI3FbjoOud` | 待编译导入 |
| 〃 | 17 | `学生版_样本17_广州二模1号标杆.md` | `1fYfSpK7qHt-hcUObfXvYoqPV3uvGxP8L` | 待编译导入 |
| **04_多则材料与正向自足类**<br>`1FmRbXhRsmov5ZYQRifpMAhxJqJrzNVMh` | 4 | `学生版_样本4_全国一卷名师示范.md` | `1cSBIVGAC_UBqvOKO7OfUpC8XS29ZIkih` | 待编译导入 |
| 〃 | 9 | `学生版_样本9_南京二模56分.md` | `19Qzg_QTnxxOJvWyz15I6e3jKHfSQ5bSp` | 待编译导入 |
| 〃 | 10 | `学生版_样本10_广州十校55分.md` | `1BlFgq9eWYmD7J9ju6wjVUOntVr_chuze` | 待编译导入 |
| **05_个人成长与主体在场类**<br>`1uYZH8mGnYWej7daMbg7WZWBTEIID6ksQ` | 1 | `学生版_样本1_广东高考60分.md` | `1DAQ31x-y0Vnkaf3bzePn8NqJvWHliV94` | 待编译导入 |
| 〃 | 18 | `学生版_样本18_全国一卷58+纯议论.md` | `1SAp-ghBbN3hbSwX7xDEd8j0fiuz2wqwG` | **✅ 已上线** (`sample_18.json`) |

---

## 三、当前进度与下一步工程任务清单（按顺序接力）

### 已完成
1. **教研内容层**：18 篇高中思辨议论文学生版 v4.1 全部完成、18/18 校验通过，已在 Drive 分 5 类建文件夹归档。
2. **数据与互动样板层**：已将 3 篇代表作（样本 2、3、18）编译成统一 JSON 并上线 GitHub Pages，实现了：
   - 一关一屏的闯关翻页 Stepper（8 关进度条 + 底部翻页）；
   - 原文 ↔ 段内逻辑双向聚光灯联动（点步骤亮句子、点句子切步骤）；
   - 卡片内 3 阶渐进披露（先只给「承上追问」→ 点开「作用」→ 按需点开「如果跳过」）；
   - ⚡ 删步退化对照实验两段式披露（先看原文红线划除 + 45 分退化版 → 再点开「揭晓诊断」）；
   - 原文内虚线「随手译」划词气泡 + 本地浏览器 `localStorage`「我的积累本」+ 仿写输入框实时点亮词卡；
   - 老师审阅模式（一键切到长页全览 + 4 维评价卡 + 一键复制微信反馈）。

### 接下来的 3 项明确任务（不要抢跑，按用户节奏推进）

1. **任务 1（最高优先）：根据用户与老师试玩反馈，微调交互手感与单篇细节**
   - 改动源码 `src/template.html` 或对应 `data/samples/*.json` → 运行 `python3 scripts/validate_json.py` + `python3 scripts/build_single.py` → `git push origin main`（同一个 GitHub Pages 链接 30 秒内自动更新）。
2. **任务 2（样板手感确认后执行）：把剩下 15 篇批量编译成 JSON，点亮全部 18 篇 5 类题库**
   - 从上方 Drive ID 表下载其余 15 篇 `.md`；
   - 严格按 `data/schema.json` 转换成 `data/samples/sample_XX.json`（**每一岔路都必须补齐逐句锚定的 `microSteps[].quoteSpan`、3 阶字段 `promptBridge / whyNext / ifSkipped` 以及 `ablation` 删步实验**，不能退回干巴巴的 4 行列表！）；
   - 更新 `data/categories.json` 将对应篇目改为 `"status": "ready"`，并更新 `src/template.html` 顶部快捷入口/快速切换栏（18 篇时改为按类切换，别硬编码 3 篇按钮）；
   - 扩展 `scripts/validate_json.py` 的 `MD_MAP` 覆盖全部 18 篇，确保 **18/18 100% PASS** 后再编译推送。
3. **任务 3（第二阶段，等老师/学生验证闭环后再开启）：接入大模型 API**
   - 仅插进两个高价值卡槽：① 批改学生在第四步写的 100–150 字仿写（按本篇 3 根骨头给“半步改法”）；② 粘贴库外新高考题时，用 JSON Schema 硬锁格式现拆一篇并过 `validate_json.py`。
   - **未获用户明确指令前，保持 0 API 成本、不引入后端收费服务。**

---

## 四、必须死守的 8 条红线

1. **零后台代号泄漏**：学生看到的 Markdown、JSON、网页中，绝不出现 `O1–O15`、`P1–P18`、`T1–T4`、`公理X`、`路由A-E`、`verified_*`、`disputed`、`.txt`/`.json`、`file://`。前台只用 6 把大白话刀名。
2. **零夸张 AI 味词**：正文与解析中严禁出现 `碾压`、`秒杀`、`彻底`、`一键`、`坐实`、`真金白银`、`微米级`、`100%`、`完美`、`血肉`（原文自带除外），以及非样本 3 外的 `瞬间`。不承诺“学会就能提分”。
3. **100% 原文逐字锚定**：所有 `exact_quote` 必须与原卷逐字一致；所有 `microSteps[].quoteSpan` 和 `glossary[].term` 必须是对应 `exact_quote` 的精确子串（程序硬校验）。
4. **诚实标注局限与出处**：老师示范文（样本 4、5、8）必须标明“老师示范文 · 无考场分数”；区分网页转写错字与考生原病；去滤镜毛病统一放第五步。
5. **100% 高中思辨议论文**：不混入初中记叙文。
6. **二元题边界不搞一刀切**：遇到带“最好/最重要”的观点选择型二元题（如样本 2），必须讲清「无边界和稀泥 / 5:5 场景划界 / 7:3 主次 + 底线边界」三档差异，绝不说“不能两个都写”。
7. **交互必须渐进披露**：学生模式必须保持“一关一屏翻页 + 卡片内点击才展开下一层（追问 → 作用 → 如果跳过；删步原文 → 诊断）”，绝不一次信息过载。
8. **国内微信打开秒开**：网页必须 100% 纯前端单文件、零外部 CDN（严禁引入 `gstatic.com`、`googleapis.com`、Google Fonts 等大陆受限资源）。

---

## 五、实战踩坑总结（10 个已经踩过、绝不再踩的坑）

### A. 教研与内容坑（4 条）
1. **坑 1：二元思辨题过度简化为“不能两边都写”**
   - *当时发生了什么*：最初版样本 2 笼统说“不能写两个都重要”，被用户质疑。核查 2024 广州一模官方解析及 1–4 号卷后发现：1/2/3 号高分卷（59/57/55 分）全都同时写了双方并划了边界，真正拉开 52 分与 57–59 分的是 **5:5 场景划界** vs **7:3 主次 + 底线边界**。
   - *规避做法*：已固化为改写规范第 13 条，未来拆解所有二元题均须核对题干是否有最高级（最好/最重要）与选边指令。
2. **坑 2：把网页 OCR 转写错字当成考生考场失误**
   - *当时发生了什么*：样本 2 原文里的 `交往圈学`、`彼山约`、`考虎问题`、`枝机者` 曾被原报告当成“考场毛边”。
   - *规避做法*：原文保留真实转载字样，在第五步「去滤镜」明确单列“转写错字（非考生问题）”，避免误导学生以为写错字也能拿高分。
3. **坑 3：默认学生懂高阶概念，或鼓励硬背小众学术词**
   - *规避做法*：绝不默认高中生懂 `工具理性`、`乡土社会`、`弱关系`、`后真相困境`、`信息茧房`、`社会时钟`、`理性的异化`——一律在原文里挂虚线「随手译」；并做 A/B 分流：每篇只精选 2 个跨题高频概念 + 3 个原文精准动词进积累本，小众词（`解构`、`奉为圭臬` 等）显式标出「只看不背」。
4. **坑 4：把老师下水示范文和考场高分真卷混为一谈**
   - *规避做法*：样本 4、5、8 全部醒目标注「老师示范文 · 无考场分数」，绝不冒充高考满分卷。

### B. 产品与交互坑（3 条）
5. **坑 5：把纸质教案直接搬上网，只给 4 行静态列表**
   - *用户原话痛点*：“只给了四行，没有思维逻辑的形成，不能给学生留下深刻印象。”
   - *解法*：升级为 **双向句级聚光灯（点步骤亮原句、点原句跳步骤）+ 单步推演器 + 删步退化对照实验**。
6. **坑 6：同一屏塞进太多信息，没有页面跳转和渐进披露**
   - *用户原话痛点*：“一个页面同时出现作用、如果不出现、跳过的作用；给了原文又直接给了诊断，没必要一次呈现太多。”
   - *解法*：升级为 **8 关翻页式 Stepper + 卡片内 3 阶点开（追问 → 作用 → 如果跳过）+ 删步实验先看退化段再点开诊断**；同时给老师保留「一键切到长页全览」的快捷通道。
7. **坑 7：原文句子高亮（`quoteSpan`）与词级「随手译」（`glossary`）HTML 嵌套冲突**
   - *踩坑原因*：如果在同一段文本上各自正则替换，会导致 `<span>` 标签交叉破坏 DOM，或点虚线词时误触发外层句子跳转。
   - *解法*：采用双层解析（外层先按 `quoteSpan` 无重叠切句，内层再对每个切块做 `glossary` 划词）；事件委托中**必须先处理 `[data-gloss-term]` 并 `return`，再处理 `[data-jump-step]`**。

### C. 工程与工具坑（3 条）
8. **坑 8：公开仓库与大陆微信访问兼容**
   - GitHub Pages 免费版要求仓库为 `public`，因此 `Justin-meiz/essaymind-web` 中**绝不能**提交 13MB 原始冷备份语料、本地绝对路径 `/home/antigravity/...` 或任何密钥。
   - 严禁依赖国外 CDN（如 `gstatic.com`、`googleapis.com`），确保大陆微信打开秒开；`localStorage` 必须包 `try/catch` 内存降级，防止隐私模式或受限 iframe 报错。
9. **坑 9：Google Drive CLI 操作细节**
   - `gdrive mutate mkdir` 即使传 `--json` 也输出纯文本 `Created folder: <name> (ID: <id>)`，脚本解析 ID 要用正则不要直接喂 `jq`。
   - 上传 `.md` 到 Drive 前，必须把所有本地 `file://` 链接替换成真实 `https://drive.google.com/file/d/<ID>/view` 链接。
10. **坑 10：人工编写 JSON 极易混入禁词或锚点拼写漂移**
    - 我们自己写样本 18 的逻辑链时就曾不慎写进 4 处 `瞬间`/`彻底`，全靠自动脚本秒抓出来。
    - **铁律**：每次新增或修改 JSON 后，必须执行 `python3 scripts/validate_json.py` + `python3 scripts/build_single.py` + Node 渲染自测，全部 PASS 后才 `git push`。

---

## 六、一键启动下一个新对话的「开场交接指令」（直接复制发给新 Agent）

你可以把下面这段话直接复制粘贴到新开的对话里，新 Agent 会自动读完所有背景并无缝接力：

> 你好，请先接手我的 **EssayMind（高中思辨议论文逆向工坊）** 项目。不要默认我懂任何工程术语，沟通请全程用大白话。
>
> 请先读取这两份资料对齐全部上下文和避坑规范：
> 1. Google Drive 交接手册：`00_GitHub交接与完整项目包/01_零上下文Agent交接包与踩坑总手册_v4.1.md`（或仓库根目录的 `HANDOFF.md`）；
> 2. GitHub 仓库：`Justin-meiz/essaymind-web`（在线样板：`https://justin-meiz.github.io/essaymind-web/`）。
>
> 读完后请先用 3 句话确认你掌握了当前进度和红线，然后等我发老师/我的试玩反馈，或者听我指令把剩下 15 篇导入网页。
