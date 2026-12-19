# EssayMind 创始人主控全景手册（大白话框架 × 控制流 × 决策台）

> **这本手册是干嘛的？**  
> 让你不用懂代码，也能看清整套系统的**骨架怎么搭、每一步怎么流转、为什么这样设计（科学/工程依据）**，以及**你在哪里拧旋钮、做决策**。

---

## 一、先对账：你之前拍板的「5 层 Harness + 双通道蓝图」落实到哪一步了？

先把之前定下的技术栈与双通道蓝图，和仓库里已经写出来的真实代码逐项对账：

| 你拍板的蓝图条目 | 落地状态 | 真实代码落点与大白话现状 |
| :--- | :---: | :--- |
| **1. 原生 Python + `asyncio` 并发 + `Pydantic` 强类型合同**<br>（不套重型框架，几百行透明代码全掌控） | ✅ **已落地**<br>（17 项测试全过） | [dag.py](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/engine/dag.py) + [schemas.py](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/engine/schemas.py) 等 14 个透明模块，把原本一次硬憋几万字的大任务，拆成 **6 个嵌套不超过 3 层的小合同**（类似把一本大书拆成 6 张标准表格分别填写）。 |
| **2. 缓存前缀、成本账本、并发与全链路日志掌控** | ✅ **代码已就位**<br>（仿真已跑通，待真 API 实测） | [preprocess.py](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/engine/preprocess.py) 锁死字节级不可变静态前缀 + `SHA-256` 指纹防篡改；[config.py](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/engine/config.py) 自动按缓存命中/未命中算人民币成本；每次调用自动落盘 `trace.jsonl`（每一步耗时、花几分钱全可查）。 |
| **3. 统一模型适配层**<br>（兼容智谱 / Gemini / OpenAI / DeepSeek / 千问） | 🟡 **完成 80%** | [llm_client.py](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/engine/llm_client.py) 做好了统一的 `OpenAICompatibleClient`（一个接口通吃智谱 GLM、DeepSeek、千问、OpenAI 及 Gemini 兼容接口，还能自动开关智谱思考模式），外加 0 成本仿真器 `MockDeterministicClient`。如果后续离线裁判要用 Google 原生显式缓存接口，再补一个小适配器即可。 |
| **4. 「双通道」防伪造**<br>（有真卷走精拆通道，无真卷诚实进裸题教练） | 🟡 **后端隔离完成**<br>（前台入口待接通） | [schemas.py](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/engine/schemas.py#L199-L236) 已在无范文时强制切进 `ParagraphDissectionBare` 并开启 `extra="forbid"`（**数据结构上物理删掉整篇范文字段**，只准产出 2 个 `120–240` 字论证切片 `mechanismSlices`）。但「自动搜题库/权威网文的 CRAG 检索器」和「网页上直接贴新题看裸题界面」还没接上前台。 |
| **5. Prompt 护城河加密隔离 + 三阶概念逆推 UI** | ✅ **护城河已上线**<br>（新 UI 本地待推送） | 核心批改与拆解规则已抽离出公开网页，锁进云端加密密钥（[worker.js](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/worker/src/worker.js)）和本地保险箱（[prompt_vault.py](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/engine/prompt_vault.py)）。新版 `L2→L1→L0` 概念逆推与慢思考界面（[template.html](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/src/template.html)）已在本地通过校验，等你确认后即可推上 GitHub。 |
| **6. 3 层跨端记忆 × FSRS-6 客观排期闭环** | 🟡 **做了前半截** | 网页单机版浏览器存储（`localStorage`）里的 `FSRS-Lite` 复习卡、便利贴与 AI 微诊断带入 3 条记忆已经能用；但**跨手机/电脑云端数据库**与**废除主观自评、按迁移表现自动打分**的后端闭环还没编写。 |

---

## 二、全景控制流：一道作文题进系统后，到底经历哪 7 步？

你可以把整套流程想象成**「先安检分流 → 灯光师先亮灯 → 总导演定调兼热锅 → 4 个专科工人同时炒菜 → 7 个铁面质检员验菜 → 总编最后拼盘」**：

```mermaid
flowchart TD
    IN["学生或老师传入：新作文题干（有权威范文 / 仅裸题干）"] --> S0["第 0 步 Stage 0：安检、物理切句编号 p1_s1 与通道分流"]
    S0 -->|"读取后端加密 Prompt 保险箱"| S1A["第 1a 步 Stage 1a（快模型 6-10s）：亮出首屏 3 色审题锁 + 烫熟快池缓存"]
    S1A -->|"SHA-256 焊死词条，严禁后面改口"| S1B["第 1b 步 Stage 1b（强推理总导演）：锁定全局立意蓝图，顺手烫熟强池缓存"]
    S1B --> W2A["Worker A（快模型）：逐段拆解，只报句号 ID，Python 精准回填原句（无范文则出 2 个论证切片）"]
    S1B --> W2B["Worker B（快模型）：概念三阶逆推卡（L2 考场词 → L1 因果齿轮 → L0 生活直觉）"]
    S1B --> W2C["Worker C（快模型）：全文破锁图 + 3 阶防卡壳提示抽屉 + 去滤镜短板"]
    S1B --> W2D["Worker D（快模型）：第 3/7 天远迁移盲测题（跨 7 大题材域换壳，对接 FSRS-6）"]
    W2A --> GATE["第 3 步 RedlineGate：7 道 0 成本 Python 红线门卫逐个验货"]
    W2B --> GATE
    W2C --> GATE
    W2D --> GATE
    GATE -->|"哪个模块犯规，只把报错塞回给它重做（最多 2 次）"| W2B
    GATE -->|"全部过关"| S3["第 4 步 Stage 3（强推理总编 + patch_guard）：四点咬合终审，只放行 /modules/* 安全补丁"]
    S3 --> OUT["交付三端网页（v5.2 题包）+ 驱动记忆复习循环"]
```

### 控制流里最关键的 4 个「防翻车机关」（大白话解释）

1. **先亮灯再盖楼（快慢双节拍 + 防改口锁）**  
   学生打开网页等超过 12 秒就会关掉走人，所以 **Stage 1a** 用高速模型 6–10 秒先点亮首屏 3 色审题词锁。点亮瞬间立刻用 `SHA-256`（数字指纹锁）焊死，哪怕后面的强推理大模型觉得“换个词更好”也不准推翻，只能补充注释——防止网页界面突然跳变自相矛盾。
2. **同池自热、异构不串台（双缓存池物理隔离预热）**  
   不同厂牌或不同尺寸的模型在云端**无法共享同一份 KV 缓存**。所以我们改成了「各热各的锅」：**Stage 1a** 本身就跑快模型，跑完首屏顺手把快模型自己的缓存池烫熟，后面的 4 个快模型工人（Wave 2）齐射就能 `4/4` 命中缓存；如果是大小模型异构搭配，**Stage 1b（总导演）和 Stage 3（终审）** 会自动换成精简版前缀（强模型输入成本立省 `~85%`），由 Stage 1b 给 Stage 3 烫熟强模型自己的缓存池。
3. **只报门牌号，不准手抄书（物理锚点零漂移回填）**  
   大模型自己抄写 800 字范文，十有八九会漏字、改标点甚至悄悄“脑补顺句”。**Stage 0** 先把原文每一句话编上 `p1_s1`、`p2_s3` 门牌号，AI 只准报门牌号，由 Python 代码一字不差把原句贴回来，从根上做到 **`0%` 原文篡改**。
4. **单科补考，不株连全班（带报错局部重试 `max=2`）**  
   以前一口气生成几万字大 JSON（标准数据包），只要最后一道迁移题出现禁词，整篇作废重花一份钱；现在 4 个工人各自过 **RedlineGate**（代码门卫），谁犯规只把门卫抓到的红字报错塞回给谁重做，其余 3 个合格工人直接保住成果。

---

## 三、五层架构逐层拆解：我们怎么做的 × 参考依据 × 你的主导旋钮

| 架构层级 | 我们现在是怎么做的（对应文件） | 背后的科学 / 工程参考依据 | 创始人你怎么主导、拍板 |
| :--- | :--- | :--- | :--- |
| **第 1 层<br>护城河与双通道入口** | 1. 批改与拆解母 Prompt 锁在本地保险箱（[prompt_vault.py](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/engine/prompt_vault.py)）与云端密钥（[worker.js](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/worker/src/worker.js)），[validate_json.py](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/scripts/validate_json.py) 自动巡检防漏。<br>2. 无范文时 [schemas.py](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/engine/schemas.py) 物理删掉范文字段，只出 2 个论证切片。 | ① **商业护城河隔离**：网页源码对所有人透明，Prompt 放前端等于免费送人；<br>② **CRAG 纠偏检索（Yan et al.）**：找不到高置信权威真凭实据时，必须改变输出形态降级，绝不能让 AI 编造假考场满分卷。 | **你决定两件事**：<br>• 什么叫“权威真卷”（省市一二模/老师下水文如何标注）；<br>• 母 Prompt 里的审美红线与批改严厉度。 |
| **第 2 层<br>两波并发与三明治路由** | 1. 6 个嵌套 `≤3` 层子任务并发跑（[dag.py](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/engine/dag.py)）。<br>2. **两头强推理、中间快模型**：只有 Stage 1b 和 Stage 3 用贵价大模型，其余用快模型。<br>3. **延迟结构化**：先 `<reasoning>` 推演再抽末尾 JSON。 | ① **Harness 调研核心结论**：让轻量模型直接硬套深层 JSON，推理准确率暴跌 **28–36 个百分点**；先自然语言想透再转格式能挽回绝大部分智商；<br>② **错峰经济学**：高中生晚自习（18:00–24:00）与周末正好命中 DeepSeek 半价闲时窗口 + KV 前缀缓存 1 折。 | **你在 [config.py](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/engine/config.py) 拍板**：<br>• 选哪家大模型当“总导演”（强推理）和“专科小工”（快模型）；<br>• 控制单篇算力成本跑在几毛钱还是 1 块多。 |
| **第 3 层<br>第一性原理教学内核** | 1. 闭集概念仓（[concept_bank.json](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/data/concept_bank.json)）严控每篇只教 `2` 个概念 + `3` 个动词。<br>2. 网页实现 **`L2 考场词（带禁用边界）→ L1 三个因果齿轮 → L0 生活直觉`** 按需点击下钻（[template.html](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/src/template.html#L2448-L2461)）。<br>3. 删步对照 + 沃尔夫慢思考 + 语音先输出后解锁。 | ① **语言边界 + 前置概念依赖图**：学生学不会“工具理性/测地线”是因为缺少前置阶梯，倒推回生活痛感才真能看懂；<br>② **认知负荷理论（Sweller）**：控制每篇只有 `2+3` 个核心负载；<br>③ **必要难度（Bjork）+ 生成效应**：先张嘴/打字输出一句判断再解锁解析，记忆留存远高于直接看答案；<br>④ **沃尔夫《阅读脑》**：去干扰慢思考对抗碎片化刷题。 | **你直接掌管概念准入权**：<br>• 往 [concept_bank.json](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/data/concept_bank.json) 里增删研究生/心理学新概念；<br>• 审核每个概念的 `L0` 生活比喻够不够“一秒看懂”、`whenNotToUse` 边界准不准。 |
| **第 4 层<br>7 道确定性代码门卫** | [redline_gate.py](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/engine/redline_gate.py) + [text_metrics.py](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/engine/text_metrics.py) + [patch_guard.py](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/engine/patch_guard.py) 硬卡 7 道红线：<br>① 0 截断 ② 引文 0% 漂移 ③ 60+ 空话黑名单与空评密度 ≤15% ④ 概念例句 ≥2 机制词防贴标签 ⑤ 删步相似度 `[0.55, 0.85]` ⑥ 第 7 天双字重合 `Jaccard < 0.15` 且零泄漏原词 ⑦ 禁无出处假名言 + `/modules/*` 补丁白名单。 | ① **工业级 Agent 铁律**：凡是能用 10 行确定性代码卡死的规则，绝不浪费提示词求模型自觉；<br>② **Webb's DOK 3–4 & SOLO `S4` 关联结构**：用定量相似度与禁词零泄漏，逼出真正的“换壳跨领域迁移”，而不是换个名字背模板。 | **你负责“抓味儿”**：<br>• 以后只要在批改或拆解里看到任何一句“AI 爹味词 / 空洞吹捧词”（比如“高屋建瓴”“切中本质”），随时发给我们加进黑名单，全系统永久封杀。 |
| **第 5 层<br>瑞士奶酪评测与记忆闭环** | [eval_harness.py](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/engine/eval_harness.py)：<br>1. 5 篇金标锁生产，绝不进考场。<br>2. 13 篇留出题拆成 **65 组模块**做跨家族大模型**双序交换盲评**（正反交换两遍都赢才算赢）+ `pass^3 ≥ 92%` + **贴标签作弊器反向测试**。<br>3. 前端 FSRS-Lite 已就位，后端 FSRS-6 待接。 | ① **小样本统计检验力破局**：13 篇整篇盲评要赢 11 篇才显著；拆成 65 组模块只需赢 `≥42/65` 组（双侧 `p < 0.025`）就能科学判断新版本有没有变强，双序交换消除 AI 偏爱第一个选项的偏见；<br>② **Reason 瑞士奶酪模型 & First Upstream Failure**：代码门卫 + 异构裁判 + 创始人每周 45 分钟只抓最上游第一个致命失误；<br>③ **FSRS-6 间隔重复**：用客观表现代替主观自评。 | **你是唯一最高教研仲裁官**：<br>• 不需要通读几万字，每周抽 30–45 分钟只看系统挑出的 `10–15` 组高分歧片段，按 `1（AI好）/ 2（人工好）/ 0（打平）` 拍板，就能校准整套自动裁判。 |

---

## 四、创始人「方向盘与刹车片」速查表

以后你想调系统任何地方，不用翻代码，直接按这张表下指令就行：

| 当你觉得…… | 你其实要动的是哪一层的开关 | 你下指令时怎么说最快生效 |
| :--- | :--- | :--- |
| **“解析里怎么又有这种空话/爹味词？”** | 第 4 层：[redline_gate.py](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/engine/redline_gate.py) / [validate_json.py](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/scripts/validate_json.py) 黑名单 | “把‘某某词’加进禁词和空评黑名单，重跑一遍检查。” |
| **“我想加一个新的心理学/哲学高级概念”** | 第 3 层：[concept_bank.json](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/data/concept_bank.json) 闭集零件仓 | “往概念库加一个‘某某概念’，配上它的 3 个因果齿轮和生活例子。” |
| **“单篇生成太贵了 / 想试试别家新模型”** | 第 2 层：[config.py](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/engine/config.py) 强弱模型搭档与单价表 | “把 Wave 2 换成某某模型，跑 13 篇 `pass^3` 和 65 组盲测对比看掉不掉档。” |
| **“有老师/学生发来一道昨晚刚考的新题，题库里没有”** | 第 1 层：Stage 0 双通道分流 | “用新题干跑一遍 `bare_prompt_coach`（如果找到了真卷原文就跑 `full_reverse_verified`）。” |
| **“AI 批改老师规则太松/太严，或者想微调话术”** | 第 1 层：本地加密保险箱 + Cloudflare 加密密钥 | “改一下线上批改 Prompt 的某一条，重新加密推给 Cloudflare Worker（不碰公开网页）。” |
| **“准备大改一次提示词或界面，怕越改越差”** | 第 5 层：[smoke_runner.py](file:///C:/Users/LZS12/.gemini/antigravity/scratch/essaymind-web/engine/smoke_runner.py) 评测底座 | “先跑一次 `--week2-eval` 看 `pass^3`、65 组胜率和贴标签拦截率过不过门槛。” |

---

## 五、现在摆在你桌面上、等你拍板的 4 个主导决策

目前所有本地工程与测试均已停在安全线上，**就等你拍板以下 4 件事**：

1. **决策 1（昨天改好的新 UI 与引擎代码怎么上线？）**  
   本地已经做好了「概念三阶逆推 `L2→L1→L0` + 慢思考便利贴升级 + `engine/` 引擎与评测套件」，还没推到 GitHub：
   - **选 A**：先在本机开浏览器截图，给你看一眼电脑和手机的实际画面，确认满意再推；
   - **选 B**：直接推送上线让试点老师先用。
2. **决策 2（要不要跑第一轮真实大模型 `--live` 实弹检验？）**  
   目前 `engine/` 的 4 篇冒烟和 65 组评测跑的是 `--mock`（0 成本仿真）。要不要用你的 API 先挑 **3 篇真题 + 1 道裸题** 跑一次真枪实弹的 `--live` 生成，把产出的拆解包和真实单篇人民币花销摆给你亲自把关？
3. **决策 3（新题「双通道」怎么开放给试点老师和学生？）**  
   - **选 A（试点期最稳妥）**：**后台半自动工厂模式**——老师/学生遇到新题发给你，你用流水线跑出来、看一眼后放进题库（0 翻车、0 接口被刷爆风险）；
   - **选 B（全自动实时模式）**：在网页端直接加「上传新作文题，实时生成拆解/裸题教练」界面并接通 `bareLab` 视图。
4. **决策 4（记忆机制下一步做到哪一层？）**  
   - **选 A**：试点期先用现有的**浏览器单机记忆**（零数据库运维成本）；
   - **选 B**：现在就把后端 **FSRS-6 客观自动打分 + Cloudflare D1 跨手机/电脑同步档案** 一起建好。
