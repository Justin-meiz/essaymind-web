# EssayMind Stage 1 第一性原理重构与异构双缓存预热架构方案

> **文档状态**：架构定稿设计书（Design Spec / 改造指南）  
> **产出角色**：EssayMind 引擎架构师（对账基线：`engine/`、`docs/ENGINE_SPEC_v1.0.md`、`docs/FOUNDER_CONTROL_GUIDE.md`、`src/template.html`）  
> **核心决断**：**绝不用快模型降智换取首屏速度；将 Stage 1 合并为强推理全思考单核统筹并做 SHA-256 冻结，同时用「0ms 确定性主动盲读首屏」把 12–18 秒等待转化为教育学高留存窗口，并用「t=0 后台静默 1-token 预热 Ping」实现异构快池 0ms 阻塞、4/4 命中缓存。**

---

## 一、第一性原理诊断：为什么必须废除「快模型跑 Stage 1a 审题锁」？

### 1.1 现行架构的结构性矛盾（代码实证）

在现行流水线 [dag.py](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/engine/dag.py#L378-L435) 与 [consistency.py](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/engine/consistency.py#L33-L65) 中，为了实现“6–10 秒先点亮首屏 3 色审题锁”，采取了以下妥协：

1. **快模型非思考抢跑**：`Stage 1a`（`module_id="stage1a"`）由 `config.fast_model` 在 `disable_thinking=True`、`temperature=0.3` 下输出 `Stage1aLocksOutput`（`promptLocks`、`hiddenPreconditions`、`thinkQuestions`、`switches`、`deepDimFirst`）。
2. **上游锁死下游（错锁不可纠偏）**：`freeze_stage1a(stage1a)` 对快模型产出做 `canonical_sha256` 冻结（[consistency.py](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/engine/consistency.py#L33-L37)），随后 [check_stage1a_lock_immutability](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/engine/consistency.py#L45-L65) 与 [patch_guard.py](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/engine/patch_guard.py#L27-L52) 严禁 `Stage 1b`（强推理模型）和 `Stage 3` 修改、增删、替换任何一条 `promptLocks.phrase`（连 `lockedLockRefinements/*/phrase` 也被正则封死）。
3. **教学本质灾难——“表层字面锁死特级教师大脑”**：
   - 高考思辨作文的真正难点恰恰在于**破除题干字面的浅层抓手，逆推出隐藏的时间限定、对象张力与反常识前提**。
   - 非思考轻量模型做 `Stage 1a` 时，极易抓错“看起来像关键词、实则不是核心矛盾支点”的普通词组，或漏掉隐藏的二元张力。
   - 一旦错词条被 `SHA-256` 焊死并提前推给学生首屏，强推理模型在 `Stage 1b` 即使看出了特级教师级别的深层立意，也**无法换掉那 2–3 个已经亮灯的错锁**，只能戴着镣铐补写 `refinement_note`，最终导致：
     - `step1.promptLocks`、`step1.hiddenPreconditions`、`step1.deepDims[0]`（来自快模型）与 `step1.conceptAnalysis`、`realQuestion`（来自强模型）出现**认知割裂**；
     - 下游 `Wave 2` 的 `w2_summary_practice`（`step3.preWriteMap.locks`）和 `w2_transfer`（核心对象零泄漏基线）全部被迫锚定在一组劣质词条上——**Garbage In, Locked Forever**。

### 1.2 第一性原理重定：慢思考不是技术缺陷，而是教学必需

| 维度 | 现行妥协方案（Stage 1a 快跑 + 1b 继承） | 重构方案（Stage 1 强推理统筹 + 0ms 主动盲读首屏） |
| :--- | :--- | :--- |
| **审题大脑** | 非思考快模型定锁、强模型擦屁股 | **100% 最强推理模型（`strong_model` 全思考模式）**一次定调所有审题真相 |
| **审题结构** | 割裂为 `Stage1aLocksOutput` + `GlobalBlueprintOutput` 两套契约 | **合并为单一权威契约 `Stage1UnifiedTruthOutput`**（原子级审题逆推 + 3 色锁 + 隐藏前提 + 审题深挖 + 立意蓝图 + 闭集概念选型） |
| **SHA-256 冻结时机** | 冻结快模型的草率初稿 | **在强推理模型产出审题真相并过 `RedlineGate` 后立刻 `freeze_stage1_truth()` 冻结**，作为 Wave 2 全员与 Stage 3 的不可变宪法 |
| **首屏等待感知** | 干等 6–10 秒看转圈动画，随后直接看现成亮灯词条 | **0ms 确定性亮屏**：t=0 立刻用沃尔夫慢思考界面展示物理切句后的原始题干，让学生先圈 1 个直觉词或输入 6 字猜想，完美消化后台 12–18 秒深思 |
| **KV 缓存策略** | Stage 1a 顺便预热快池（紧耦合） | **t=0 后台并行静默 1-token Ping 独立预热快池**，解耦「谁当审题大脑」与「谁给 Wave 2 预热缓存」 |

---

## 二、核心重构一：合并 Stage 1 为强推理单核统筹与 SHA-256 真相冻结

### 2.1 新流式拓扑（Stage 0 → Stage 1 Unified + Async Fast-Pool Warmup → Wave 2 → Stage 3）

```mermaid
flowchart TD
    IN["用户传入：原始题干 (+ 可选范文)"] --> S0["Stage 0 (0ms 确定性 Python)<br/>物理切句 q_s1..q_sN / pX_sY + 题型路由<br/>生成 fast_prefix (SHA) 与 strong_prefix (SHA)"]
    S0 -->|"t=0ms AG-UI 立即推送<br/>/modules/stage0_prompt_sentences"| UI0["前端 0ms 亮屏：沃尔夫慢思考「主动盲读首屏」<br/>分句题干 + 直觉点词 + 6字猜想/语音<br/>(消化后台 12-18s)"]
    S0 -->|"t=0ms 异步并行分支 A"| PING["Fast-Pool Warmup Ping<br/>model=fast_model, max_tokens=1<br/>系统前缀=fast_prefix (~23-27k tok)<br/>0.6-1.5s 写实快池 KV 缓存，不阻塞主线"]
    S0 -->|"t=0ms 异步并行分支 B"| S1["Stage 1 强推理单核统筹<br/>model=strong_model, disable_thinking=False<br/>系统前缀=strong_prefix (~6.9k tok)<br/>耗时 12-18s，产出 Stage1UnifiedTruthOutput"]
    S1 --> G1["RedlineGate(stage1_truth) 校验<br/>无重叠子串 / 仅1个isAuthorLevel / 闭集概念ID"]
    G1 -->|"freeze_stage1_truth() SHA-256 焊死"| SSE1["AG-UI 增量亮屏推送<br/>/modules/step1_truth (审题锁+逆推+深挖+蓝图)<br/>同时对照学生盲读记录展示「直觉命中/落差」"]
    PING -.->|"快池已烫熟 (~1.5s 完成，远早于 12-18s)"| W2_READY(("Wave 2 零等待就绪"))
    G1 --> W2_READY
    W2_READY --> W2["Wave 2 4路并发齐射 (fast_model, disable_thinking=True)<br/>w2_dissection | w2_concepts | w2_summary_practice | w2_transfer<br/>4/4 命中快池 KV 缓存，绝对对齐 Stage 1 SHA-256 真相"]
    W2 --> S3["Stage 3 强推理终审 (strong_model)<br/>命中 strong_prefix 缓存 + 4点咬合审计 + 仅允许 /modules/* 安全补丁"]
```

### 2.2 `Stage1UnifiedTruthOutput` 统一契约设计（嵌套深度仍严格 `≤ 3` 层）

合并原 `Stage1aLocksOutput`（5 个顶层字段）与 `GlobalBlueprintOutput`（13 个顶层字段），**消除冗余的 `lockedLockRefinements` 妥协补丁层**（因为现在锁就是强推理自己下的，不再需要“自己给自己的旧锁打补丁”），同时增强原子级审题逆推：

| 字段分组 | 字段名 | 类型与约束 | 设计目的与教育学职责 |
| :--- | :--- | :--- | :--- |
| **路由与元数据** | `categoryId`, `title`, `exam`, `badge`, `isTeacherDemo`, `sourceDomain` | 同原 `GlobalBlueprintOutput` | 确定性元信息与 7 大题材域锁定 |
| **原子级审题锁** | `promptLocks` | `list[PromptLockItem]`（2–3 项，无重叠精确子串，覆盖 `time\|actor\|result`，新增可选 `sentence_id` 锚定 `q_sK`） | 由特级教师级强推理一次性锁定最关键的矛盾支点词条，支持前台三色高亮 |
| **前置逆推链** | `hiddenPreconditions` | `list[HiddenPreconditionItem]`（`surfacePhrase`, `impliedPremise`, `coreConflict`，≥2 项） | 从题干表层字眼逆推到“命题人暗设的现实前提与核心冲突” |
| **限定与追问** | `switches`, `thinkQuestions`, `realQuestion` | `SwitchItem[]`, `str[]`, `str` | 标明“看漏写偏点”，给出核心真问题供盲读后对照 |
| **概念与立意剖析** | `conceptAnalysis` | `ConceptAnalysis`（`keyTerms` ≥2, `relation`, `coreIssue`, `angles` 仅 1 个 `isAuthorLevel=true`, `authorThesis`, `blueprint`） | 完成概念本质、正反误区、立意分档与三段式推进骨相 |
| **全量深挖题** | `deepDims` | `list[DeepDimItem]`（直接合并原 `deepDimFirst` + `extraDeepDims`，`min_length=3`） | 由强推理一次统筹递进式 3 步深挖选择，消除第 1 题浅薄而第 2–3 题突然变深的问题 |
| **下游宪法锚点** | `selectedConceptIds`, `paragraphRoles`, `transferSkeleton` | 严格 2 个闭集 `concept_bank.json` ID；3 段角色；迁移骨架 | 供 `Wave 2` 4 路并发与 `Stage 3` 绝对对齐的不可变上游依据 |

> **关键不变量**：`Stage 1` 完成后，`freeze_stage1_truth(stage1_truth)` 返回深拷贝与 `stage1_sha`，在 **Wave 2 前、Wave 2 后、Stage 3 补丁应用后** 三次调用 `assert_truth_integrity()`。由于 `Stage 1` 已统筹全部 `step1` 核心真相，**整个 `/modules/step1_truth`（原 `/modules/step1_locks` + `step1_blueprint` 中的核心定调字段）在 `patch_guard.py` 中列为受保护不可变基准**（仅允许 Stage 3 在不改变 `promptLocks`、`keyTerms`、`selectedConceptIds`、`paragraphRoles`、`sourceDomain` 的前提下做文字一致性微调或直接 `PASS`）。

---

## 三、核心重构二：用「0ms 确定性主动盲读首屏」消化 12–18 秒等待

### 3.1 教育学第一性原理：把“系统等待时间”转化为“黄金认知生成窗口”

学生面对强推理模型 12–18 秒思考时，传统做法有两个错误方向：
1. **错误方向 A（降智抢跑）**：让快模型先瞎猜 3 个词锁点亮，破坏审题准确度；
2. **错误方向 B（被动转圈）**：展示 `"AI 正在深度思考中… 42%"` 进度条，学生盯着屏幕 8 秒就会焦虑跳出，且进入页面后直接看现成答案，陷入**流畅性幻觉（Illusion of Competence）**。

本设计依据 **Bjork 必要难度（Desirable Difficulties）**、**生成效应（Generation Effect）** 与 **Maryanne Wolf《阅读脑》慢思考理论**，将 **Stage 0（本地 Python 耗时 `<5ms`）** 产出的物理分句 `sent_map.prompt_sentences` 在 `t=0ms` 直接送达前端，**在 `strong_model` 思考的 12–18 秒内，强制/引导学生在“无 AI 剧透”的纯净慢思考空间中完成一次最小主动输出**：

### 3.2 四阶段流式交互节拍（0ms → 12–18s → 22–28s）

| 时间轴 | 后端事件（AG-UI SSE / 分块流） | 前端画面状态（`src/template.html` Step 1） | 学生认知动作与心理学机制 |
| :--- | :--- | :--- | :--- |
| **`t = 0ms`** | **Stage 0 完成**：发出首包 `/modules/stage0_prompt`（含 `prompt_sentences: [{sentence_id: "q_s1", text: "..."}]`、`categoryId` 初步路由） | **0ms 确定性主动盲读首屏亮起**：<br>① 自动进入**沃尔夫去干扰慢思考排版**（隐去无关侧边噪点，逐句分段留白呈现题干，每句独立可点击）；<br>② 顶部温和提示：「特级审题引擎正在深思（约 15 秒）· 先用 10 秒完成你的独立盲读直觉」 | **动作 A（直觉点词，~4 秒）**：点击题干分句中的词块或整句，圈出“你觉得最容易写偏/最卡脖子的 1 个直觉词/关键句”；<br>**动作 B（6 字猜想，~8 秒）**：在 `#think-in` 输入或点击 `🎤` 语音说出 1 句 ≥6 字判断（*“命题人真正要我权衡什么？”*）。 |
| **`t = 1.5s`** | **Fast-Pool Ping 完成**（静默，不推前端）：快池 ~25k 静态前缀 KV 缓存已写实烫熟 | 学生正在专注阅读题干分句与思考，界面零跳动、零弹窗打扰 | **必要难度（Bjork）+ 生成效应**：在没有任何彩色高亮提示前主动检索图式，激活前额叶工作记忆。 |
| **`t = 12–18s`** | **Stage 1 完成**：强推理产出的 `Stage1UnifiedTruthOutput` 过 `RedlineGate` 并完成 `SHA-256` 冻结，推送 `/modules/step1_truth` | **分段温和亮屏（不强制打断打字！）**：<br>- **若学生尚未完成 6 字输入（且 `outputGate` 开启）**：右侧/底部状态胶囊温和转为绿色 *「✓ 深度审题蓝图已就绪 · 写满 6 字或点击解锁对照」*，**绝不直接把 3 色锁剧透到题干上**；<br>- **若学生已完成猜想或点击解锁**：题干平滑点亮 3 色锁，并立即生成**「你的直觉 vs 特级审题真相」对照卡**（高亮展示学生圈的词是否命中 3 色锁/隐含前提，以及猜想与 `realQuestion` 的偏差）。 | **预测误差学习（Prediction Error Learning）**：先猜后看对照产生的认知冲突，使学生对“自己漏掉了哪条隐含条件”记忆留存大幅提升；整个 15 秒后台推理等待被完全吸收，**主观卡顿感知 ≈ 0 秒**。 |
| **`t = 20–28s`** | **Wave 2 4 路齐射逐步回传**：`/modules/step2_dissection`、`/modules/notebook`、`/modules/summary_practice`、`/modules/step6_transfer` 及 Stage 3 补丁陆续到达 | 左侧导航胶囊与步骤标签逐个从「推演中」亮为「就绪」，学生在阅读 Step 1 概念解剖与 3 道 `deepDims` 交互题的 20–40 秒内，其余模块已静默准备完毕 | 顺滑进入 Step 2 范文拆解与概念三阶逆推（`L2→L1→L0`），全程无二次白屏等待。 |

### 3.3 盲读数据的工程闭环（零额外 LLM 成本延伸价值）

学生在前 15 秒盲读窗口留下的两个极轻信号：
- `blindPickedSentenceId` / `blindPickedPhrase`（圈出的 1 个直觉词或句号 `q_sK`）
- `thinkText`（6 字以上的盲读猜想）

可在前端零大模型开销地完成两件事：
1. **即时盲读对撞反馈**：`promptLocks` 到达后，JS 用确定性子串包含判断（`phrase.includes(blindPickedPhrase) || blindPickedPhrase.includes(phrase)`）瞬间给出反馈——*“你的直觉精准踩中了【时间限定锁】”* 或 *“你盯住了表象动作，但漏掉了隐藏前提【……】”*；
2. **写入 L3 记忆账本**：将“盲读是否踩中核心锁”作为审题校准记录存入本地/后续 L3 账本，用于追踪学生多次练习后的审题敏感度演进。

---

## 四、核心重构三：异构双缓存池的零阻塞预热方案与成本账本

### 4.1 物理事实与前缀实测基准（基于仓库真实文件测算）

在 `engine/preprocess.py` 中，双缓存池的静态前缀体量实测如下（按仓库 5 篇金标 `sample_02/03/07/09/18.json` + `.agents/rules/essaymind-first-principles.md` + `data/concept_bank.json` 实测字符统计估算）：

| 前缀类型 | 构造函数 | 包含内容 | 字符数范围 | 估算 Token 数 | 使用节点 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`fast_prefix`**（全量固定前缀） | `build_immutable_static_prefix(category_id)` | 宪章规则 + 闭集概念仓 + **1 篇全量 JSON 金标** | `54,402 – 62,856` 字符 | **`23,121 – 27,272` tokens**（均值 **`~25,129` tokens**） | Fast Warmup Ping + Wave 2（4 路并发） |
| **`strong_prefix`**（强模型精简前缀） | `build_slim_strong_prefix()` | 宪章规则 + 闭集概念仓（**不含整篇 7.5–9.4 万字 JSON 金标**，可按需附带极短格式提示） | `15,524` 字符 | **`~6,880` tokens**（较全量缩减 **`~72.6%` 字符 / `~73%` tokens**） | Stage 1（强推理）+ Stage 3（强推理终审） |

> **物理铁律**：当 `strong_model != fast_model`（异构搭配，例如 `deepseek-reasoner` + `deepseek-chat`，或 `qwen4-max` + `qwen3.8-flash`），云端 KV Cache 物理隔离、绝不共享。过去因为有 `Stage 1a` 跑 `fast_model`，所以快池顺便被 `Stage 1a` 烫熟；**一旦废除 `Stage 1a` 把审题合并给 `strong_model`，如果不做独立预热，Wave 2 4 路并发启动瞬间将遭遇冷缓存问题！**

### 4.2 严密对比：「t=0 后台并行静默 1-token 预热 Ping」vs「Wave 2 单领跑错峰」

下面严格对照两种异构快池预热策略的时序、缓存命中数、Token 账本与人民币成本（以 `fast_prefix = 25,000 tokens`，Wave 2 4 个 Worker 各带约 `1,200 tokens` 动态上下文即单 Worker `prompt = 26,200 tokens`，且按生产常见 **94% 前缀命中率 → 单次命中 `23,500 tokens`、未命中 `2,700 tokens`** 口径测算，并分别给出 **DeepSeek 闲时 5 折 / 标准价** 与 **Qwen3.8-Flash** 基准）：

#### 方案 A：t=0 后台并行静默 1-token 预热 Ping（推荐方案）
- **运行机制**：在 `Stage 0` 结束的 `t=0ms`，`asyncio.create_task()` 同时起跑两件事：
  1. **主线**：`Stage 1` 强推理请求（`strong_model`，`strong_prefix ≈ 6.9k tok`，耗时 `12–18s`）；
  2. **静默旁路**：向 `fast_model` 发送 1 个极简预热请求（`system=fast_prefix`，`user="ping"`，`max_tokens=1`，`disable_thinking=True`，`temperature=0.0`）。
- **时序与物理效果**：
  - 旁路 Ping 只需生成 1 个 token，在 **`0.6s – 1.5s`** 内完成并返回，将 `25,000 tokens` 的 `fast_prefix` 完整写入 `fast_model` 的云端 KV 缓存池；
  - 旁路总耗时（`~1.2s`）**完全掩蔽在 `Stage 1` 的 `12–18s` 深度思考窗口内**，额外端到端延迟 **`= 0 ms`**；
  - 当 `Stage 1` 在 `t ≈ 15s` 完成时，快池早已在 `13.5s` 前就绪，`Wave 2` 4 个 Worker 同时并发齐射（`asyncio.gather` / `as_completed`），**4/4 全部命中快池 KV 缓存**！

#### 方案 B：Wave 2 单领跑错峰（先发 1 个 Worker 写热缓存，等返回后再发其余 3 个）
- **运行机制**：不发 t=0 Ping，等 `Stage 1` 在 `t ≈ 15s` 结束后，先单发 1 个 Worker（如 `w2_summary_practice` 或 `w2_concepts`），等它完整生成 `1,500–2,500` 个输出 tokens（耗时 **`8–14 秒`**）把快池写热后，再并发发射剩余 3 个 Worker。
- **致命短板**：
  - 多出 **`+8,000 – +14,000 ms`** 的纯串行阻塞等待，Wave 2 总完成时间从 `~12s` 拉长到 `~24s`；
  - 整条流水线端到端耗时从 `~27s` 恶化到 **`~39s`**（极易跌破用户专注耐心与移动端在线租约阈值）。

#### 方案 C（对照组）：无预热直接 4 路齐射（冷池踩踏）
- **物理风险**：`t=15s` 时 4 路并发同时到达云端推理网关，由于此时快池尚未有该 `fast_prefix` 的 KV Cache，4 个请求**同时发生 Cache Miss（0/4 命中）**，或只有随机 1 路抢先落盘、其余 3 路踩踏未命中——不仅单篇快池输入费用暴涨近 3 倍，还触发首字延迟（TTFT）排队飙升。

#### 量化账本总对比（以 `fast_prefix = 25,000 tok`，Wave 2 4 路平均动态 Prompt = `1,200 tok/路` 为例）

| 对比维度 | 方案 A：t=0 并行静默 1-token Ping（推荐） | 方案 B：Wave 2 单领跑错峰 | 方案 C：无预热直接 4 路齐射（冷池踩踏） |
| :--- | :--- | :--- | :--- |
| **快池额外端到端延迟** | **`0 ms`**（1.2s 完全藏在 Stage 1 的 15s 内） | **`+8,000 ~ +14,000 ms`**（需等领跑者完整吐出 2k 字） | `0 ms` 调度延迟，但并发冷读 25k×4 导致网关 TTFT 抬升 `+2~4s` |
| **Wave 2 缓存命中比** | **`4 / 4`（100% 并发命中）** | `3 / 4`（1 路全额写缓 + 3 路命中） | `0 / 4`（最坏全冷踩踏）或 `~1 / 4` |
| **快池写缓存开销** | 1 次冷输入 `25,001 tok` + `1 tok` 输出（极微） | 1 次冷输入 `26,200 tok` + 正常输出 | 4 次冷输入 `104,800 tok` |
| **快池 4 路总未命中 Token** | `(25,001) + 4 × (1,500 + 1,200) = 35,801 tok` | `26,200 + 3 × (1,500 + 1,200) = 34,300 tok` | `4 × 26,200 = 104,800 tok` |
| **快池 4 路缓存命中 Token** | `4 × 23,500 = 94,000 tok` | `3 × 23,500 = 70,500 tok` | `0 tok` |
| **快池输入总费用（`deepseek-chat` 标准价 ¥1/M miss, ¥0.1/M hit）** | `0.0358 + 0.0094 = ` **`¥0.0452`** | `0.0343 + 0.00705 = ` **`¥0.0414`** | **`¥0.1048`**（贵 2.3 倍） |
| **快池输入总费用（`deepseek-chat` 晚自习 5 折）** | **`¥0.0226`** | **`¥0.0207`** | **`¥0.0524`** |
| **快池输入总费用（`qwen3.8-flash` ¥0.8/M miss, ¥0.16/M hit）** | `0.0286 + 0.0150 = ` **`¥0.0437`** | `0.0274 + 0.0113 = ` **`¥0.0387`** | **`¥0.0838`** |
| **架构结论** | **用 ¥0.0038（不到 4 厘钱，闲时不到 2 厘钱）的 1-token Ping 换回 8–14 秒端到端加速 + 4/4 满命中** | 省下 4 厘钱但拖慢全流程 10+ 秒，性价比极低 | 既慢又贵，绝对禁止 |

> **同底座池自动跳过规则**：保留并升级 [dag.py](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/engine/dag.py#L370-L374) 中的 `same_model_pool` 检测（若 `strong_model == fast_model` 或同一权重池共享 KV，如配置为同一 DeepSeek/GLM 模型且启用统一全量前缀，则**自动跳过静默 Ping**，避免无意义的 1 次重复调用；仅在异构池 `not same_model_pool` 且 `enable_fast_pool_warmup=True` 时发射 t=0 Ping）。

### 4.3 静默 Ping 的工程护栏（防失败、防污染账本、防浪费）

1. **Non-fatal 旁路隔离**：`warmup_task = asyncio.create_task(_warmup_fast_pool(...))` 必须包裹 `try/except`，即使旁路 Ping 超时或网络抖动，**绝对不能让 Stage 1 主线崩溃**（最坏退化为 Wave 2 第一个到达网关的请求自动写缓存）。
2. **明确等待边界**：在进入 Wave 2 前，如果 `Stage 1` 极罕见地在 `< 1.5s` 内就结束（或 Mock 模式下），再 `await warmup_task` 确保缓存已写实；正常 `12–18s` 场景下 `warmup_task.done()` 早已为 `True`。
3. **可观测性独立记账**：`warmup_ping` 记录一条独立的 `ModuleTrace`（`stage="Stage 0 Warmup"`, `module_id="fast_pool_warmup_ping"`, `status="ready"` 或 `"skipped"`），计入 `total_cost_cny`（透明算账），但**不计入 `wave2_cache_hit_rate` 分母**（确保 Wave 2 命中率指标真实反映 4/4 命中表现 `≥ 89%`）。
4. **并发与限流兼容**：`OpenAICompatibleClient` 中大模型的并发信号量（[llm_client.py](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/engine/llm_client.py#L52-L53)）在异构配置下建议按 `(base_url, model)` 独立信号量或保证 `strong_model` 与 `fast_model` 不互相抢占信号量；Ping 仅占 1.2 秒且在 Wave 2 启动前 13 秒即释放连接。

---

## 五、按文件拆分的精确落地改造清单

严格依据仓库现有代码结构，改造拆分为以下 5 个核心文件（外加配套测试与文档同步，不在本清单越界修改外部系统）：

### 5.1 [engine/schemas.py](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/engine/schemas.py)
- **新增契约 `Stage1UnifiedTruthOutput`**：
  - 合并原 `Stage1aLocksOutput`（L69–75）与 `GlobalBlueprintOutput`（L123–137）：
    - 保留 `categoryId`, `title`, `exam`, `badge`, `isTeacherDemo`, `sourceDomain`；
    - 直接内置 `promptLocks: list[PromptLockItem] = Field(min_length=2, max_length=3)`、`hiddenPreconditions: list[HiddenPreconditionItem] = Field(min_length=2)`、`thinkQuestions: list[str] = Field(min_length=2)`、`switches: list[SwitchItem] = Field(min_length=1)`；
    - 将 `deepDimFirst` + `extraDeepDims` 合并为统一列表 `deepDims: list[DeepDimItem] = Field(min_length=3)`；
    - 保留 `realQuestion`, `conceptAnalysis`, `selectedConceptIds`, `paragraphRoles`, `transferSkeleton`；
    - **废弃 `lockedLockRefinements` 字段**（或在迁移过渡期设为 `default_factory=list` 以保持旧包兼容）。
- **兼容策略**：保留 `Stage1aLocksOutput` / `GlobalBlueprintOutput` 类名作为向后兼容别名或迁移期辅助（待全量测试切换后清理），确保不破坏历史静态检查引用。
- **扩展 `PipelineRunReport`（L504–525）**：可选增加 `stage1_truth_sha256: str = ""` 与 `warmup_ping_ms: float = 0.0`，方便追踪审题真相指纹与预热耗时。

### 5.2 [engine/consistency.py](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/engine/consistency.py)
- **升级冻结函数（L33–43）**：
  - 将 `freeze_stage1a` / `assert_lock_integrity` 泛化升级为 `freeze_stage1_truth(stage1_truth: dict[str, Any]) -> tuple[dict[str, Any], str]` 与 `assert_truth_integrity(stage1_truth: dict[str, Any], expected_sha: str, where: str)`，直接冻结整份强推理定调的核心审题真相（`promptLocks`、`hiddenPreconditions`、`realQuestion`、`conceptAnalysis.keyTerms`、`selectedConceptIds`、`paragraphRoles`、`sourceDomain`）。
  - 保留 `freeze_stage1a` / `assert_lock_integrity` 薄包装以防测试脚本断链。
- **精简并强化 P1 审题锁锚（L45–65, L97–106）**：
  - `run_four_point_consistency_audit` 的 P1 检查不再需要比对 `Stage 1a` 与 `Stage 1b` 的 `lockedLockRefinements` 差集；改为直接校验：
    1. `step1_truth.promptLocks` 全部为 `raw_prompt` 无重叠精确子串；
    2. `step3.preWriteMap.locks[].signalWords` 100% 出自 `raw_prompt` 且 `group` 100% 落入 `step1_truth.promptLocks` 已锁定的 `group` 集合；
    3. `step1_truth` 冻结指纹自 Stage 1 产出的 `stage1_sha` 到 Stage 3 补丁后全程零漂移。

### 5.3 [engine/redline_gate.py](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/engine/redline_gate.py)
- **合并校验分支（L312–348）**：
  - 新增 `elif module_id == "stage1_truth":`，把原本分散在 `stage1a` 与 `stage1b_blueprint` 的红线校验合并到一次检查中：
    1. `promptLocks`（2–3 项）精确子串与零字符区间重叠校验；
    2. `selectedConceptIds`（严格 2 个）100% 属于 `self.concept_bank_by_id` 闭集；
    3. `conceptAnalysis.keyTerms` 精确子串校验；
    4. `conceptAnalysis.angles` 严格仅有 1 项 `isAuthorLevel is True`；
    5. `deepDims`（≥3 项）每项 `options` 至少 2 项且严格仅有 1 项 `isDeep is True`；
    6. `hiddenPreconditions` 每项 `surfacePhrase` 必须出现在 `raw_prompt` 中（新增硬门卫，防止强推理自己造表面短语）。
- **更新下游引用（L384–416）**：`w2_concepts`、`w2_summary_practice`、`w2_transfer` 从 `ctx["stage1_truth"]`（而非分拆的 `ctx["stage1a"]` + `ctx["blueprint"]`）读取 `promptLocks`、`selectedConceptIds`、`sourceDomain`、`conceptAnalysis.keyTerms`。

### 5.4 [engine/dag.py](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/engine/dag.py)
- **改造 `_MODULE_RULES` 与 `_build_worker_prompt`（L63–159）**：
  - 合并 `stage1a` 与 `stage1b_blueprint` 规则为 `_MODULE_RULES["stage1_truth"]`；注入 `vault.prompts.get("dag_stage1_truth")`（兼容回落拼接 `dag_stage1a` + `dag_stage1b`）。
- **重构 `orchestrate_essaymind_dag`（L350–604）**：
  1. **t=0ms 首屏推送**：Stage 0 `split_into_sentences` 完成后，立即 `_emit({"op": "replace", "path": "/modules/stage0_prompt", "value": {"prompt_sentences": [s.model_dump() for s in sent_map.prompt_sentences], "categoryId": category_id, "mode": mode}})`；
  2. **t=0ms 并行异步预热 Ping**：若 `not same_model_pool` 且预热开关开启，立即 `warmup_task = asyncio.create_task(_warmup_fast_pool(...))`（发 `fast_prefix` + `user="ping"` + `max_tokens=1` + `disable_thinking=True`）；
  3. **Stage 1 单核强推理**：以 `model=config.strong_model`, `disable_thinking=False`, `static_prefix=strong_prefix` 运行 `stage1_truth`，过 `RedlineGate` 后立刻 `freeze_stage1_truth()` 并 `_emit({"op": "replace", "path": "/modules/step1_truth", "value": stage1_truth})`；
  4. **Wave 2 就绪汇合**：等待 `warmup_task`（正常已早于 12s 完成）后，4 路并发齐射 `fast_model`；
  5. **Stage 3 与 `assemble_v5_pack`**：`module_state["modules"]` 改以 `step1_truth` 为上游权威，同时 `assemble_v5_pack()` 输出的最终学生端 `data/schema.json`（v5.2）**保持 100% 向后兼容**（`step1.promptLocks`、`step1.hiddenPreconditions`、`step1.deepDims`、`step1.conceptAnalysis` 字段名与前端期望完全不变！）。
- **同步微调 `engine/patch_guard.py` 与 `engine/llm_client.py`**：
  - `patch_guard.py` 将 `step1_truth` 中的核心锚定字段（`promptLocks`, `hiddenPreconditions`, `selectedConceptIds`, `paragraphRoles`, `sourceDomain`, `realQuestion`）纳入不可修改保护；
  - `llm_client.py` 的 `MockDeterministicClient` 增加 `module_id == "stage1_truth"` 合并输出分支及 `max_tokens=1` 预热 Ping 的零延迟仿真。

### 5.5 [src/template.html](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/src/template.html)
- **Step 1 主动盲读首屏状态机（围绕 L1965 `step1Open`、L3121–3263 `renderStep1`、L5564–5590 事件处理）**：
  1. 新增盲读态字段：`p.blindPickedPhrase`（用户点击圈出的直觉词/短语）、`p.blindPickedSentenceId`（点击的分句 `q_sK`）、`p.stage1TruthReady`（后台强推理是否已推送到）；
  2. **分句交互区（t=0ms 立即可用）**：当 `sample.step1.promptSentences` 存在且 `!p.step1Open` 时，在 `.prompt-box` 内渲染可点击分句与分词胶囊（`data-blind-pick`），在 `.slow-banner` 风格下提示：*“深度审题引擎推演中 · 请先圈出 1 个直觉关键点，并输入 6 字审题猜想”*；
  3. **非阻断式状态胶囊**：`stage1_truth` 到达时，若 `!p.step1Open`，顶部展示温和绿色胶囊 `✓ 特级审题方案已备妥，写满 6 字（或点击跳过）即刻对撞解锁`，**绝不闪烁刷新破坏学生打字焦点**；
  4. **直觉对撞反馈条（解锁瞬间呈现）**：在现行 `.io-compare`（L3171–3176）中追加一行「直觉词对撞」：对比 `p.blindPickedPhrase` 与 `sample.step1.promptLocks` / `hiddenPreconditions`，给出即时命中/漏锁提示。

---

## 六、创始人决策台（大白话开关清单）

为方便在试点期（`engine/config.py` / 环境变量 / 前端配置）随时无痛切换与 AB 实测，设立以下 **4 个大白话决策开关**：

| 开关名称（大白话） | 建议配置键名 | 默认值（推荐） | 开关打开/关闭的实际效果与适用场景 |
| :--- | :--- | :---: | :--- |
| **1. 强模型单核审题总开关** | `ESSAYMIND_UNIFIED_STAGE1` | **`True`（开启）** | **开**：废除快模型抢跑 Stage 1a，全部由最强推理模型一次出齐审题锁 + 立意蓝图并焊死；<br>**关**：退回旧版 Stage 1a 快锁 + 1b 继承模式（仅用于 AB 对比留档）。 |
| **2. 异构快池 1-Token 预热开关** | `ESSAYMIND_FAST_POOL_WARMUP` | **`True`（开启）** | **开**：强弱模型不同池时，t=0 顺手花不到 4 厘钱发 1 个 1-token Ping 烫熟快池，Wave 2 并发 0 等待且 4/4 命中缓存；<br>**关**：退回冷启动齐射或串行领跑（仅当接了某家不支持极短输出缓存落盘的网关时关闭排查）。 |
| **3. 首屏「0ms 盲读先输出」门控** | `state.outputGate`（前端已有）+ `blindReadEnabled` | **`True`（开启）** | **开**：学生等 12–18 秒时强制先圈 1 个直觉词或写/说 6 字猜想，把技术等待变成高留存学习动作；<br>**关**（或学生点「本次跳过」）：允许老师备课或急用场景下直接速览解锁。 |
| **4. 强模型精简前缀模式** | `ESSAYMIND_SLIM_STRONG_PREFIX` | **`True`（开启）** | **开**：强推理（Stage 1 & Stage 3）只读 ~6.9k tokens 精简宪章与概念仓，不读 ~18k tokens 整篇范文 JSON 示例，输入成本直降 ~73% 且思考更快；<br>**关**：仅当发现新换的强推理模型不看完整金标就格式走样时临时打开。 |

---

## 七、交付与验收门禁（落地后怎么验才算过关）

按 `docs/ENGINE_SPEC_v1.0.md` 与本方案，工程落地后必须通过以下 4 项硬性验收：
1. **契约与零漂移验收**：`Stage1UnifiedTruthOutput` 过 `RedlineGate`，`stage1_truth_sha256` 在 Wave 2 前/后、Stage 3 补丁后 3 次断言全部一致；`assemble_v5_pack()` 产出 100% 通过 `scripts/validate_json.py` 与现有 `tests/`（更新 Stage 1 单核断言后）。
2. **缓存与成本验收（`--live` 实测）**：异构模式下（`strong_model != fast_model`），`fast_pool_warmup_ping` trace 在 `< 2,000 ms` 完成，随后 Wave 2 4 个 Worker 实测 `wave2_cache_hit_rate ≥ 85%`（4/4 命中缓存）。
3. **教学质量盲测对比（65 组模块评测）**：使用 `engine/eval_harness.py` 对新旧 Stage 1 产出的 `step1` 审题模块做双序交换盲评，验证审题锁精准度与隐藏前提深度显著优于原快模型 `Stage 1a`。
4. **前端首屏体感验收**：在移动端与桌面端打开新题，验证 `t=0ms` 分句题干立即可点可输入，15 秒后 `step1_truth` 到达时不抢焦点、不清除学生正在输入的 `thinkText`，解锁后准确渲染直觉对撞与 3 色锁。
