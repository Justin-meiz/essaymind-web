# EssayMind 教学引擎 v1.0 落地技术规格书

> **版本**：`v1.0`（生产工程基线 + 前置概念逆推引擎规范）  
> **适用对象**：总控协调智能体、后端/流水线工程师、教研评测架构师  
> **核心准则**：**模型可插拔、Harness 才是壁垒**。不靠单次超长输出硬憋 6–8 万字符 JSON，不靠口头 Prompt 祈求模型自律；通过「先定调、再并行、迟结构化、物理锚点回填、确定性门卫 + 局部重试」把稳定性和教学深度锁死在代码层。

---

## 一、核心理念与总体架构（两波并行 Hybrid DAG + 前置概念逆推）

### 1.1 第一性原理：为什么必须「前置概念逆推」+「两波并行」

普通聊天式 AI 教不会陌生领域，根源在于**扁平式终点输出**（直接甩“工具理性”“测地线”，缺少前置依赖链与双编码结构图）以及**单次长输出的容量竞争**（轻量模型在重型嵌套 JSON 约束下推理准确率暴跌 28–36 个百分点）。

EssayMind v1.0 在认知教学端落地两条**前置概念逆推**主线，并由五段式混合有向无环图（Hybrid DAG）承接：

1. **概念三阶逆推（由高阶词向生活直觉倒推）**：
   - **`L2` 考场高阶表达层**：正式概念名 + 适用边界（`whenNotToUse`）+ 精准动词载体；
   - **`L1` 前置因果齿轮层**：支撑该概念的 3 个可观测中间环节（例：`偏好投喂 -> 正反馈排异 -> 视野窄化`）；
   - **`L0` 生活直觉基底层**：高中生闭眼秒懂的生活日常痛感画面，前端默认展示上层，**点击“不懂？逆推一层”按需下钻**并附极简逻辑链图。
2. **审题隐含前置逆推（从题干字面倒推隐藏前提）**：
   - 将题干字面短语沿着「`题干表层字眼` ← `隐藏的时间/人物/现实前提` ← `核心冲突`」逐层破锁，可视化呈现审题倒推链。

### 1.2 两波并行 Hybrid DAG 拓扑与双通道流式节拍

```mermaid
flowchart TD
    S0["Stage 0: 物理切句编号 (p1_s1) + 题型路由 + 字节级不可变静态前缀"] --> S1A["Stage 1a 快通道 (6-10s 非思考): 3色词锁 + 审题前置逆推 + 首屏解锁"]
    S0 --> S1B["Stage 1b 定调 (强推理): 继承 Stage 1a 词条 ID, 锁定四点自洽蓝图"]
    S1A --> S1B
    S1B --> W2A["Worker A: 逐段拆解与删步对照 (延迟结构化 + 物理句号回填)"]
    S1B --> W2B["Worker B: 概念三阶逆推卡 (闭集概念仓 + 机制子词防贴标签)"]
    S1B --> W2C["Worker C: 全文总结 + 破锁图 + 3阶防卡壳实战"]
    S1B --> W2D["Worker D: 第3/7天远迁移盲测 (DOK 3-4 + SOLO S4 + 零禁词)"]
    W2A --> G["确定性代码门卫 RedlineGate (失败则带报错局部重试, max=2)"]
    W2B --> G
    W2C --> G
    W2D --> G
    G --> S3["Stage 3 终审: 强推理跨模块四点咬合复核 + AG-UI 增量补丁推送"]
```

**关键防打架规则**：Stage 1a（前 6–10 秒首屏快解锁）产出的 `promptLocks` 词条与 `hiddenPreconditions` 作为不可变前置条件传入 Stage 1b；Stage 1b 仅允许通过 `lockedLockRefinements` 对已下发词条追加深挖注解，**严禁推翻或替换已点亮的前台 3 色锁词条**。

---

## 二、6 个嵌套 `≤3` 层的扁平 Pydantic 子 Schema 契约

面向 `data/schema.json`（v5.2 兼容扩展），将原本 7 万字符单体输出拆为 6 个嵌套深度严格 `≤3` 层的独立 Pydantic v2 契约：

| 模块 ID | 阶段 | Pydantic 契约名 | 核心字段与结构约束 | 映射到 `data/schema.json` |
| :--- | :--- | :--- | :--- | :--- |
| **M1** | Stage 1a | `Stage1aLocksOutput` | `promptLocks`（`phrase`, `group: time\|actor\|result`, `groupLabel`, `unlock` 无重叠子串）、`hiddenPreconditions`（表层词 ← 隐含前提 ← 冲突）、`thinkQuestions`、`switches`、`deepDimFirst` | `step1.promptLocks`, `step1.hiddenPreconditions`, `step1.thinkQuestions`, `step1.switches`, `step1.deepDims[0]` |
| **M2** | Stage 1b | `GlobalBlueprintOutput` | `categoryId`、`title`、`exam`、`badge`、`isTeacherDemo`、`lockedLockRefinements`（只增注不改词）、`realQuestion`、`conceptAnalysis`（`keyTerms`, `relation`, `coreIssue`, `angles` 仅 1 个 `isAuthorLevel=true`, `authorThesis`, `blueprint`）、`selectedConceptIds`（严格 2 个闭集 ID）、`paragraphRoles`、`transferSkeleton`、`sourceDomain`（7 大题材域之一） | 顶层元信息 + `step1.conceptAnalysis` + 全局四点自洽锚点 |
| **M3** | Stage 2 | `ParagraphDissectionUnion` | **判别联合隔离**：`mode="full_reverse_verified"` 严禁输出整段文本，只输出 `sentence_ids` 由 Python 回填 `paragraphs[].exact_quote`；`microSteps` 含 `sentence_id`、`quoteSpan` 及 EDF 原子槽位（`removed_mechanism`, `causal_before_after`, `concrete_evidence_span`）；`ablation` 字符相似度锁定 `[0.55, 0.85]`。<br>`mode="bare_prompt_coach"` **物理删除** `reference_essay_text` 与 `paragraphs` 字段并开启 `extra="forbid"`，固定输出 `2` 个 `120–240` 字 `mechanismSlices` 供删步演练。 | `step2[]`（完整模式）或裸题实验室视图 |
| **M4** | Stage 2 | `ConceptLadderOutput` | `concepts`（2 张卡，每张绑定 `concept_id`、`prerequisiteLadder` 三阶结构 `l0_lifeAnchor / l1_gears[3] / l2_examUsage`、`whenNotToUse`、`labelVsLogic` 且正面句必须含库内预定义 `≥2` 个 `mechanismKeywords`、`crossPrompts` ≥2）、`verbs`（3 张精准动词卡）、`extendedTerms`（≥1 条） | `notebook.concepts`, `notebook.verbs`, `notebook.extendedTerms` |
| **M5** | Stage 2 | `SummaryPracticeFlawOutput` | `knives`（3 条）、`introNote`、`scoreNav`（≥3 档）、`step3`（含 `preWriteMap`、`xrayRows`、`compareRows`、`transferChain`）、`step4`（含 **3 阶渐进提示抽屉** `stuckHelp` ≥3 阶 + `pathA` + 半步对比）、`step5`（错字与真实短板去滤镜）、`pillars`（6 大要素联动）、`sourceMeta` | `knives`, `introNote`, `scoreNav`, `step3`, `step4`, `step5`, `pillars`, `sourceMeta` |
| **M6** | Stage 2 | `TransferDiagnosticOutput` | `warmup`（≥2 道微情境选择，按 ~20% 比例混入“不适用该概念的反例微题” `isBoundaryCounterExample`）、`day3` + `day3Guide`（**Webb's DOK 3**）、`day7` + `day7Guide`（**Webb's DOK 4** + **SOLO `S4` 关联结构评分标尺** + 7 大域强制拉远 + Jaccard `<0.15` + 概念名零泄漏）、`selfCheck` | `step6` |

**Stage 3 终审输出契约 `ConsistencyAuditOutput`**：仅允许产出 `/modules/*` 路径前缀的 JSON Patch（AG-UI 1.0 安全白名单），严禁触碰 `user.quota`、`membership` 等前端受信任状态。

---

## 三、三级裸题纠偏检索漏斗（CRAG + 物理 Schema 隔离）

面对学生上传的陌生新题干，先经三级纠偏检索，绝不允许大模型“找不着真卷就自己瞎编 800 字假满分作文”：

| 漏斗层级 | 检索源与动作 | 确定性 / CRAG 放行门槛（首月校准基准） | 命中后交付模式 |
| :--- | :--- | :--- | :--- |
| **第一级：自有精拆题库混合检索** | BM25 词法匹配 + 稠密向量直连百篇已拆解真题库 | 语义相似度 `≥ 0.92` **且** 核心实体词重合率 `≥ 80%` | **秒级直出缓存金标题包**，仅在结尾叠加学生个人记忆引导追问 |
| **第二级：白名单权威真文 + CRAG 核验** | 仅检索省级考试院、核心语文教研刊物与核定真题汇编（彻底拉黑营销号与 AI 范文站） | CRAG 独立裁判三项全过：① 严丝合缝紧扣本题材料；② 正文 `750–1,050` 字且结构完整；③ 未命中 AI 套话与残缺特征 | **完整逆向拆解模式**（进入完整 6 模块 DAG，前台注明出处） |
| **第三级：诚实降级「裸题破题教练模式」** | 前两级均未过 CRAG 门槛（如某校昨日刚命制的原创月考/联考题） | 确定性路由锁定 `mode = "bare_prompt_coach"`，**Pydantic Schema 物理移除 `reference_essay_text` 与完整 `paragraphs` 字段** | 前台诚实声明未收录权威一类考场真卷，保留 3 色锁 / 立意边界 / 概念三阶逆推 / 逻辑链 / 3-7 天盲测，仅用 **2 个约 180 字「核心论证机制切片」** 演示删步实验，并留众包投稿真文入口 |

---

## 四、7 道确定性代码红线门卫清单（`RedlineGate`）

所有大模型产出的 JSON 在解析前均执行 **Delayed Structure（延迟结构化）抽离**（允许模型先在自然语言/思考区自由推演，再提取末尾标准 JSON），解析后强制过以下 7 道 0 成本代码门卫，失败仅将违规详情追加至**该模块动态 Prompt 末尾**触发局部重试（`max_retries = 2`）：

1. **防静默截断门卫**：检查底层 API 返回 `finish_reason == "length"` 必须为 `0` 次；出现即判定整次输出残缺并触发局部重试。
2. **物理锚点零漂移门卫**：完整模式下 AI 只能输出 `sentence_ids`，由 Python 确定性回填 `paragraphs[].exact_quote`；随后校验所有 `quoteSpan`、`glossary[].term`、`concrete_evidence_span` 必须 100% 为回填全文精确子串（漂移率红线 **`0%`**）。
3. **前台手术室纯净与空评密度门卫**：复用 `scripts/validate_json.py` 全量拦截词表（后台代号、浮夸禁词、装饰隐喻词、黑话词、前台元说教词、密钥泄漏），并新增 **`60+` 空泛赞美黑名单**（如“深刻有力/切中本质/发人深省/高屋建瓴/一针见血”等）与**纯空评句密度上限 `≤ 15%`**。
4. **概念闭集与机制子词防贴标签门卫**：`selectedConceptIds` 必须 100% 来自 `data/concept_bank.json` 闭集；`whenNotToUse` 与三阶 `prerequisiteLadder` 非空；`labelVsLogic.goodLogic` 与 `usageSentence` 必须命中零件仓预定义 `mechanismKeywords` 至少 **`2` 个**，防止“硬贴大词不拆因果”。
5. **删步对照相似度与无病句门卫**：用 `difflib.SequenceMatcher` 计算原段与 `ablation.strippedText` 字符相似度，强制锁定在 **`[0.55, 0.85]`**（既防几乎没删、也防面目全非编成稻草人病句）。
6. **第 7 天远迁移表层脱壳与零泄漏门卫**：清洗停用词后计算第 7 天题干与原题干的中文双字切片（content 2-gram）Jaccard 相似度，强制 **`< 0.15`**；原题核心对象与目标概念名词直接出现次数强制 **`== 0`**；7 大题材域（科技/教育/艺术/历史/生态/体育/公共治理）跨度强制拉远。
7. **名言核验与 `pass^3` 连续生产稳定性门卫**：禁止模型在无 `source_id` 溯源时自由凭空捏造带双引号名人名言（须来自核验名言白名单或接轻量事实核验链）；13 篇全集连跑 3 轮的连续通过率 **`pass^3 ≥ 92%`**。

---

## 五、65 组小样本留出法离线评测体系（5 金标锁生产 + 13 篇 × 5 模块）

云盘现有 18 篇学生版精拆样本严格切分：**5 篇分题型镇店金标**仅用于生产期按 `categoryId` 单篇挂载静态前缀（严禁入测试集防泄漏）；剩余 **13 篇真题**作为留出评测集。

### 5.1 统计学破局：从 13 篇升维至 65 组模块级成对盲评

- 整篇盲评（`n = 13`）统计检验力严重不足：需赢下 `≥ 11/13` 篇（`84.6%`, `p = 0.0225`）才达显著，日常优化无法分辨抖动。
- 将每篇拆解为 5 大独立构件（审题锁与立意 / 段落逻辑与删步 / 概念三阶逆推 / 总结与实战 / 3-7 天迁移），构成 **`13 × 5 = 65` 组模块级成对样本**：赢下 **`≥ 42/65` 组（`64.6%`, 双侧 `p = 0.0248`）** 即跨越统计显著门槛；同时保留 **13 篇整篇自洽度**作为全局兜底门控，并配合 **Wilson 95% 置信区间**汇报真实波动范围。

### 5.2 三层「瑞士奶酪」评分器架构

1. **第一层（确定性代码门卫）**：0 成本回归底线，跑 3 轮验 `pass^3 ≥ 92%`。
2. **第二层（跨家族抗偏见双盲裁判 + 作弊器攻防）**：
   - **跨家族面板**：若生产端主力为 DeepSeek / Qwen，离线裁判必须用异构跨家族模型组合（如 Claude / Gemini / GPT 系），严禁自产自评。
   - **双序交换协议**：65 组样本全部执行 `(A=AI, B=人工)` 与 `(A=人工, B=AI)` 双遍盲评，仅两遍一致胜出才计有效胜负；脱敏格式并扣罚凑字数注水。
   - **单一维度原子二元判定 + Reflect-and-Revise**：每次调用只裁 1 个可观测维度（`Pass / Fail / Unknown`），抽取 `25` 组作细则自迭代校准，其余 `40` 组严格留出验证；自动出题端加挂 **Anti-Shortcut 作弊器反向测试**（构造“只背概念定义 + 套话”的弱答卷，必须能被微诊断精准打低分）。
3. **第三层（创始人每周 45 分钟 HITL 校准）**：
   - 开放编码仅由唯一教研仲裁者完成，死守 **“只记录最上游第一个致命失误（First Upstream Failure）”**，聚类出 5–7 类专属故障标签；
   - 常态运营每周仅抽审 `15` 组高分歧样本（分屏按 `1 / 2 / 0` 极速标记），同时监控 **`TPR ≥ 85%`**、**`TNR ≥ 85%`** 与抗偏斜一致性 **`Gwet's AC1 ≥ 0.75`**（兼容追踪 `Cohen's κ ≥ 0.75`）。

---

## 六、模型路由、缓存铁律、流式交付与 3 层 FSRS-6 记忆联动

### 6.1 路由三明治与静态前缀缓存铁律

- **推理预算三明治**：Stage 0 / 1a / Stage 2（高并发执行）采用高速低成本非思考/轻量模型（配合 Delayed Structure 挽回格式损耗）；Stage 1b（全局蓝图）与 Stage 3（跨模块终审）坚持使用高推理旗舰模型，绝不在中枢节点省钱掉档。
- **双活与错峰成本账本（估算口径）**：
  - 国内合规红线：C 端线上 100% 走境内已备案国产模型（DeepSeek / 阿里云百炼 Qwen / 智谱 GLM），并按 `GB/T 45654-2025` 与 `GB 45438-2025` 落地生成标识。
  - **错峰三明治**：高中生晚自习（18:00–24:00）、午休与全周末恰好 100% 命中 DeepSeek 5 折闲时窗口（估算单篇 `~¥0.71`，高峰 `~¥1.41`）；阿里云百炼直连双活单篇 `~¥1.23`，普惠体验档 `~¥0.42`；离线 Batch 扩充 100 篇真题库总算力约 `~¥66`。（注：具体模型 ID 与实时单价以实际接入后台账单为准。）
- **两项缓存死规矩（双缓存池物理隔离）**：
  1. 静态前缀必须**字节级不可变**（严禁写入时间戳、动态 `run_id` 或个性化学生记忆）；
  2. **不同权重模型物理上不共享 KV 缓存——各热各的锅**：
     - **快模型池自热（`Stage 1a → Wave 2`）**：由同样跑 `fast_model` 的 `Stage 1a` 率先挂载全量固定前缀并写实缓存，随后 `Wave 2` 4 路并发齐射即可 `4/4` 命中快池缓存（彻底不依赖强模型）；
     - **强模型池瘦身自热（`Stage 1b → Stage 3`）**：当强弱模型异构（如 `qwen4-max` + `qwen3.8-flash`）时，强模型侧仅挂载不含整篇金标 JSON 的精简前缀（`build_slim_strong_prefix`，输入成本直降 `~85%`），并由 `Stage 1b` 为 `Stage 3` 烫熟强池缓存；若同底座仅开关思考模式（如 `deepseek-reasoner/chat` 或同为 `glm-4.7-flash`），则自动合池全链路共享。

### 6.2 手机端与微信小程序流式交付

- 提交任务 `POST /api/runs` 立即返回 `run_id`；后端 DAG 异步把过检补丁写入 Redis Streams，并设定 **`45 秒` 在线租约（`GRACE_S = 45`，每 5 秒轻心跳续期）**：切微信 30 秒内返回凭 `Last-Event-ID` 零丢失续传，真离开超过 45 秒自动取消未启动 Worker 止损。
- 微信小程序端不支持 `EventSource`，统一使用 `wx.request({ enableChunked: true })` + 纯 JS UTF-8 **行缓冲拼接**（防分包截断 JSON），弱网自动退守 3 秒游标轮询；客户端强制路径白名单，仅允许 Patch 修改 `/modules/*`。

### 6.3 极简 3 层记忆 × 前置逆推交互 × FSRS-6 闭环

- **L3 原始情景账本（SQLite/Postgres，写入零 LLM 费用）**：全量保存历史盲读草稿、便利贴疑惑、错选项与每道概念的“**向下点击逆推层级深度**”。
- **L2 FSRS-6 状态表（`py-fsrs` / `ts-fsrs` 默认 21 参数）**：**废除学生主观自评**，直接用“换壳迁移客观表现 + 点击前置逆推深度”自动映射评级：
  - `Again (1)`：第 3/7 天无提示换壳盲测未唤起逻辑链，或只贴名词壳；
  - `Hard (2)`：需点击下钻到 `L1/L0` 前置提示或点开一阶提示才完成迁移，或漏掉让步边界；
  - `Good (3)`：无提示独立完成中迁移且因果齿轮闭合；
  - `Easy (4)`：远域无提示题自发调用且清晰划定适用边界（`whenNotToUse`）。
- **L1 极简画像索引头（硬限 `≤400 tokens`）**：仅在运行时由确定性代码拼装 Top-3 遗忘临界概念（`R < 0.80` 或 `D > 6.5`）、Top-2 顽固毛病与最近 2 条未解便利贴，**严格追加在静态前缀缓存断点之后**，做到个性化深度定制与 `0%` 破坏跨用户前缀缓存。

---

## 七、4 周 MVP 冲刺验收总门禁

| 周期 | 核心目标 | 量化验收门禁（Go / No-Go） |
| :--- | :--- | :--- |
| **第 1 周** | 原生 Python `asyncio` + Pydantic v2 两波 DAG 跑通 + 物理锚点回填 + 3 篇对比 | `finish_reason == "length"` 为 `0`；物理引证漂移率 `0%`；Wave 2 静态前缀缓存命中率 `≥80%`；全包兼容 `validate_json.py` |
| **第 2 周** | 跑满 13 篇留出集（65 组模块）+ 创始人开放编码 + Reflect-and-Revise | 全集 `pass^3 ≥ 92%`；40 组留出验证集上人机一致性 `Cohen's κ ≥ 0.75` / `Gwet's AC1 ≥ 0.75`、`TPR/TNR ≥ 85%` |
| **第 3 周** | 靶向修补 Top-2 短板 + 3 路成本帕累托盲测 + 5 道裸题 + 微信流式原型 | 65 组模块对比人工精拆「胜 + 平」`≥65%（≥42/65）`；贴标签与假名言 `<3%`；首屏国内 P90 `≤12 秒` |
| **第 4 周** | `py-fsrs` 双向闭环 + 5–10 名高二/高三生 7 天内测 + Batch 扩建 100 篇 | 首屏等待流失率 `<10%`；第 7 天至少 `80%` 学生能讲清底层因果链而非背概念名 |

---

## 八、Week-2/3 Harness 工程模块落地图（`engine/`）

- `engine/consistency.py`：`freeze_stage1a` + `assert_lock_integrity`（Stage 1a→1b→Wave 2→Stage 3 全链路 SHA-256 防篡改）、`check_stage1a_lock_immutability`（禁止增/删/换词条）、`run_four_point_consistency_audit`（P1 审题锁锚 / P2 概念闭集锚 / P3 结构锚 / P4 远迁移锚，在 Stage 3 补丁应用后再次兜底）。
- `engine/patch_guard.py`：AG-UI 1.0 严格 `/modules/*` JSON Patch 白名单，拦截路径穿越、`__proto__`/`constructor` 原型污染、`/modules/step1_locks` 覆盖、`sentence_ids`/`selectedConceptIds`/`exact_quote` 保护字段改写，并提供原子 `apply_json_patch`。
- `engine/text_metrics.py` & `engine/redline_gate.py`：修复复合词 `vs` 拆分漏洞，强化概念 `goodLogic` + `usageSentence` 双处 `≥2` 机制子词防贴标签、名言/统计数据溯源核验（`check_quote_fabrication`）、Day-7 远迁移 `Jaccard < 0.15` + 核心对象与概念零泄漏（`strict_domains=True`）。
- `engine/prompt_vault.py`：按 `ESSAYMIND_PROMPTS_FILE` → `~/.config/essaymind/prompts.json` → 极简通用 JSON 格式兜底顺序加载专有提示词，确保公开仓库零专有规则与零密钥。
- `engine/eval_harness.py` & `engine/smoke_runner.py`：13 篇留出集 `pass^3` 连续稳定性门控（`≥92%`）、65 组（`25` 校准 + `40` 留出）双序交换成对盲评、`Wilson 95% CI` / 精确双侧二项 `p` 值 / `Cohen's κ` / `Gwet's AC1` / `TPR & TNR`、以及 Anti-Shortcut 贴标签作弊器反向测试（支持 `python -m engine.smoke_runner --mock --week2-eval`）。
