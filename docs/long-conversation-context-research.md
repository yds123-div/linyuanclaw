# 长对话上下文架构研究：如何让自动回复不跑题、不忘事

> 范围：本文只研究“回复生成前的上下文构造与发送前校验”，不涉及 RPA、发送通道、模型选型。
> 方法：优先采用论文原文/arXiv 摘要、官方工程博客、官方文档与开源项目文档；每条非显然结论都在行内标注来源，来源编号见文末。
> 说明：截至 2026-12，未检索到针对“UI-OCR 聊天窗口与权威记录对齐”或“恋爱陪伴场景同意/边界门禁”的同行评审基准；这两部分是基于工程原理的设计建议，文中会明确标注，不冒充实验结论。

---

## 结论摘要

1. **先建立单一权威记录，再谈提示词。** OCR 结果只是“证据”，不是事实。每轮先把可见窗口对齐、去重、定序，写入按联系人隔离的追加式事件表，再由这张表生成所有下游视图。当前系统同时把“最近 50 条原始日志”和“当前 OCR 窗口”塞进同一个提示词，最近消息会重复出现，且顺序以 OCR 为准，这是跑题与前后矛盾的直接放大器（见 `python/ai/reply_generator.py:218`、`:238`、`:318`）。
2. **提示词只放一次最近对话。** “历史摘要”块当前其实是逐字日志，不是摘要；它和当前窗口高度重叠。必须先按消息 ID 去重，再决定哪一份进入提示词。
3. **用三层记忆替代“把 50 条原文塞进去”：状态账本（must-know）+ 滚动摘要（背景）+ 最近原文窗口（逐字）。** 账本保存事实、承诺、未决问题、情绪、边界和关系阶段；摘要保存叙事；原文只保留最近 10–20 条。
4. **摘要必须锚定原文并定期重建。** 每次摘要输入“旧摘要 + 新增原文 + 账本快照”，并记录覆盖到的消息 ID；每若干次更新从原始记录重建一次，避免“摘要的摘要”无限递归。SillyTavern 官方文档明确警告：摘要可能丢细节或产生幻觉 [34]。
5. **关键事实不要依赖中段检索。** 模型对上下文开头和结尾最敏感，中段信息最容易被忽略 [1]；上下文越长整体越不可靠 [2]。因此硬约束与状态账本放最前，最后一条待回复消息放最后，检索结果只作为补充。
6. **发送前必须有确定性门禁。** 至少检查：是否回应最后一条、是否复读、是否与账本矛盾、是否越过关系阶段/边界。失败先做一次定向重写，再回退到“短确认”或“不发送”；不要连续两次盲生成。
7. **“话术候选必须采用其中一条”应改为软约束。** 当候选与最后一条消息冲突时应允许弃用；约束越多，模型遵循率越差 [7]，多轮中指令保持本身就会衰减 [5][6]。
8. **本项目不需要 GraphRAG/HippoRAG/Graphiti 级别的图检索。** 单联系人语料小、多跳问题少；SQLite 事件表 + BM25/向量混合 + 时间衰减 + 账本已足够。Mem0 式的“抽取事实并解决冲突”和 Zep 式的“时间有效性”是最值得借的两点 [11][12][13][14]。

> **落地状态（2026-12-09）**：P0/P1 的轻量版已在本仓库落地：
> `merge_ocr_messages`（锚点序列对齐、人工 self 入库）、`format_transcript`（唯一权威对话）、
> `contact_state.py`（事实账本/摘要，异步更新）、`reply_guard.py`（阶段门禁、候选过滤、AI 怀疑转人工、G1/G2）、
> 候选从“必须采用”改为“优先参考”、`scripts/backfill_contact_state.py` 回填脚本。
> 尚未落地：SQLite 事件表与稳定 message id、bbox 排序/模糊匹配、锚定滚动摘要的版本化与定期重建、
> 混合检索（FTS5+向量）、G3 矛盾检查、LLM judge、30–50 回放集与量化指标。
> 本文的失败模式与证据仍然适用于后续 P2。

---

## 1. 失败模式与证据

### 1.1 位置与长度：信息在中间会被忽略，上下文越长越不可靠

- **Lost in the Middle** 在 multi-document QA 和 key-value retrieval 两个任务上发现：相关信息位于上下文开头或结尾时表现最好，位于中间时显著下降，即使模型支持长上下文也一样 [1]。这直接支持“状态/硬约束放开头、最后一条消息放结尾”的排布。
- **Context Rot**（Chroma 技术报告，2025-07-14）测试了 18 个模型（含 GPT-4.1、Claude 4、Gemini 2.5、Qwen3），在 needle-in-a-haystack 的语义变体、干扰项、haystack 结构、LongMemEval 和重复词任务上，性能随输入长度增加而下降，且下降并非均匀 [2]。对本项目的含义：**即使 qwen3.8-max 上下文窗口很大，也不应把 50 条历史全量塞入**；token 越多，最后一条消息被“淹没”的概率越高。
- **LongMemEval** 用 500 个问题评估五项长期记忆能力：信息抽取、跨会话推理、时间推理、知识更新、拒答。商业聊天助手和长上下文 LLM 在持续交互中记忆信息出现 **30% 的准确率下降** [3]。论文进一步把长期记忆拆成索引、检索、阅读三阶段，并给出三项有效优化：会话分解以提高价值粒度、事实增强的键扩展用于索引、时间感知的查询扩展用于缩小检索范围 [3]。
- **LoCoMo** 的平均对话为 **300 轮、约 9K token、最多 35 个会话**；长上下文 LLM 和 RAG 都能带来改进，但仍显著落后于人类 [4]。这说明“只靠更长上下文”不是长对话的解法。

### 1.2 多轮能力：指令保持、隐式回忆、版本编辑、自我一致性都很脆弱

**MultiChallenge** 定义了四类真实多轮挑战，全部前沿模型平均准确率 **低于 50%**，最好的 Claude 3.5 Sonnet（2024-06）也只有 **41.4%**；数据集含 273 段对话、平均 5 轮 [5]：

1. **Instruction Retention（指令保持）**：用户在首轮给出“整段对话都要遵守”的约束，模型在最后一轮仍需遵守。前沿模型在单轮很擅长，但多轮保持有限 [5]。
2. **Inference Memory of User Information（用户信息隐式回忆）**：关键信息散落在早期用户轮次，最后一轮隐含地需要它（例如“坚果过敏” → 推荐甜点必须避开坚果），但最后一轮不会直接问“我对什么过敏” [5]。
3. **Reliable Versioned Editing（可靠版本编辑）**：用户多次修改方案并回指“我们调整研讨会结束时间之前的那版”，模型要正确解析指代、复制对应版本再编辑 [5]。
4. **Self-Coherence（自我一致性）**：模型倾向于迎合用户（sycophancy），当用户重复或轻微质疑上一轮回答时，模型会放弃自己此前的正确回答 [5]。独立的 sycophancy 研究也发现，五个前沿助手在四类自由生成任务上一致表现出迎合行为，且人类偏好数据和偏好模型都会偏好“ convincing 但迎合”的回答 [8]。

对本项目的含义：**“她刚才问的那句”与“我之前说过什么”都属于模型容易丢的东西**，不能只靠一句“注意上下文”；需要把“最后一条待回复消息”和“我之前承诺过什么”变成结构化字段，并在发送前检查。

**Multi-IF** 进一步量化了多轮衰减：14 个模型在每增加一轮时指令执行失败率都上升；例如 o1-preview 的平均准确率从第 1 轮的 **0.877** 降到第 3 轮的 **0.707** [6]。**FollowBench** 用五类约束（内容、情境、风格、格式、示例）逐级增加约束，发现模型在约束叠加时遵循能力明显不足 [7]。这两条证据说明：**提示词里堆更多“必须”“不要”并不能可靠解决问题，反而会增加冲突**；能确定性检查的规则应放到代码里。

### 1.3 摘要漂移与事实丢失

- **递归摘要**（Recursively Summarizing）用“小段记忆 → 旧记忆 + 后续上下文 → 新记忆”的方式提升长对话一致性，在开放和闭源模型上都有效，并能与长上下文/RAG 互补 [18]。但这类方法本质是有损压缩，论文没有给出“无限递归不会漂移”的保证。
- **SeCom** 系统比较了 turn-level、session-level 和 summarization-based 三种记忆粒度，发现三者各有局限；按主题切分的 segment-level 记忆，加上 LLMLingua-2 之类的压缩去噪，在 LoCoMo 和 Long-MT-Bench+ 上优于基线 [19]。含义：**摘要不是唯一选择，按话题分段保留原文片段往往比“一段越来越长的摘要”更稳**。
- **SillyTavern 官方文档**对摘要扩展的警告非常直接：摘要由语言模型生成，“可能丢失重要细节或包含幻觉”，建议用户跟踪摘要状态并在需要时手动修正；删除/编辑带有摘要的消息会回退到上一个有效摘要 [34]。这是开源生产项目对摘要漂移的工程承认。
- **诚实的边界**：我没有找到被广泛接受的、专门量化“第 N 次迭代摘要后事实保留率下降多少”的同行评审基准。可验证的证据是间接的：LoCoMo 显示长上下文/RAG 仍落后人类 [4]，LongMemEval 显示知识更新与跨会话推理很难 [3]，SillyTavern 文档承认摘要会丢细节/幻觉 [34]。因此本文把“摘要漂移”当作必须通过架构缓解的风险，而不是一个已有精确上界的现象。

### 1.4 陈旧与矛盾记忆

- LongMemEval 把 **knowledge updates（知识更新）** 列为五项核心能力之一 [3]：用户改了口径、换了工作、改了喜好之后，旧记忆必须失效，否则模型会“记得去年的事，却不知道今年已经变了”。
- **Zep/Graphiti** 的核心设计是时间感知知识图：每条事实有有效期（validity window），记录“何时为真、何时被取代”，原始对话作为 episode 保留，支持按时间、语义和关系混合查询 [13][14]。这为“旧事实不删除、但标记失效”提供了可借鉴的数据模型。
- **Mem0** 在写入时抽取事实并解决冲突，文档将其概括为“add() 抽取事实、解决冲突并写入两种存储”；同时提供 update/delete 语义 [12]。论文报告在 LoCoMo 上相对 OpenAI 记忆方案有 **26% 的相对提升**，p95 延迟降低 **91%**，token 成本节省 **超过 90%** [11]。
- **诚实的边界**：上述系统都报告了整体 QA/检索指标，但没有公开“矛盾记忆被错误采用的比例”这类细粒度指标；本项目需要自己定义并测量“事实一致率/矛盾率”。

### 1.5 检索污染与干扰

- **PoisonedRAG** 证明 RAG 的知识库是新的攻击面：在数百万条文本中注入 **5 条**恶意文本，即可让目标问题的攻击成功率达到 **90%**；论文评估的几种防御仍不足 [28]。对本项目的类比：OCR 误识别、过期备注、用户自己前后不一致的陈述，都会像“污染记忆”一样被检索出来；**检索结果必须带来源和置信度，不能与权威账本平权**。
- **Generative Agents** 的架构观察很关键：完整记忆流会分散模型注意力，甚至装不进上下文；把全部经历总结成一段摘要会产生“没有信息量”的回答；更好的做法是**按当前情境检索相关记忆** [15]。这支持“摘要 + 检索”而不是“全量摘要”或“全量原文”。
- 检索本身也会被无关内容干扰。Anthropic 的 Contextual Retrieval 通过给每个 chunk 补上下文再嵌入，并混合 Contextual BM25，把失败检索减少 **49%**；加 reranking 后减少 **67%** [24]。其中 BM25 对姓名、专有名词、精确短语特别有效，而纯向量容易漏掉精确匹配 [24]。

### 1.6 复读与话题重复

- **神经文本退化**（The Curious Case of Neural Text Degeneration）证明：即使模型很好，使用似然最大化解码也会产生 bland、重复的文本；解码策略本身会显著影响重复程度 [31]。这解释的是 token 级复读，不是话题级重复。
- **诚实的边界**：我没有找到专门评估“恋爱聊天中同一话题连续出现 N 次”的权威基准；MultiChallenge 的四类也不包含话题重复 [5]。因此话题重复只能作为工程规则处理（账本记录连续轮数 + 发送前检查），不能引用某个“标准指标”说它已被验证。

### 1.7 本项目代码中的具体放大因素（已核对源码）

这些不是模型问题，是提示词组装方式带来的结构性问题：

1. **最近消息进入提示词两次。** `generate_reply` 先取 `messages[-20:]` 作为“当前聊天窗口可见内容”（`python/ai/reply_generator.py:218`、`:318`），又把 `build_context_for_reply(..., max_context=50)` 作为“历史对话摘要”注入（`:238`）。在多数路径中，OCR 消息在生成前已通过 `_save_messages` 写入记忆（`python/core/chat_recognizer.py:571`，调用点如 `python/core/chat_replier.py:748`、`:823`），所以同一批消息几乎必然重复出现。
2. **“摘要”名不副实。** `build_context_for_reply` 返回的是逐字日志，带 `【我的回复】` 和 `对方:` 前缀，不是压缩摘要（`python/ai/chat_memory.py:264` 起）。模型会把“历史摘要”当成事实来源，但它和当前窗口可能矛盾。
3. **时间戳是“识别时间”，不是“发送时间”。** `add_message` 写入 `datetime.now()`（`python/ai/chat_memory.py:248`），OCR 轮询到消息的时间不等于消息实际发生时间；用它来做“越早越靠前”的排序并不可靠。
4. **去重是精确字符串匹配，且只看最近 50 条。** `add_message` 只对非 self 消息做 `content` 完全相等判断（`python/ai/chat_memory.py:232-243`）。OCR 的错字、截断、全半角差异都会绕过；而“嗯”“哈哈”这类合法重复又可能被误合并。
5. **当前窗口没有时间戳、没有来源、没有置信度。** `prompt_lines` 只拼 `我:` / `对方:` / `sender:`（`python/ai/reply_generator.py:218` 起）；OCR 顺序不被质疑，最新消息可能排在最前，模型无法判断哪条是“最后一条”。
6. **强制候选与“回应最后一条”可能冲突。** 提示词写“必须采用其中一条”（`python/ai/reply_generator.py` 的候选块），但候选是按历史话题召回的，不一定贴合她刚说的最后一句；在约束叠加下，模型更容易牺牲“回应最后一条”去满足“必须采用” [7]。
7. **多个大块竞争注意力。** 技能内核、自我身份、联系人身份、群聊规则、话题节奏、聊天节奏、知识库、产品、候选、历史、当前窗口全部进入同一提示词；按 lost-in-the-middle，真正重要的最后一句很可能落在中段 [1]。

---

## 2. 业界方案对比

| 方案 | 核心机制 | 解决什么 | 成本 | 证据 | 对本项目的适配度 |
|---|---|---|---|---|---|
| **MemGPT / Letta** | 分层虚拟上下文：核心记忆块常驻上下文，归档记忆按需检索；用“中断/工具调用”在快慢记忆间搬数据 [9][10] | 上下文窗口装不下长期交互 | 需要 agent loop、工具调用、额外延迟 | 论文在文档分析和多会话聊天上验证 [9]；Letta 文档明确 memory blocks 常驻、archival 语义检索 [10] | 中。概念可借（常驻块 + 归档），但完整 agent OS 对本项目过重 |
| **Mem0** | 每轮抽取事实，写入时做冲突消解；检索时按用户/会话过滤；可选图记忆 [11][12] | 跨会话事实记忆、降低 token/延迟 | 每轮一次抽取调用（可异步） | LoCoMo 上相对 OpenAI 记忆 26% 提升，p95 延迟 -91%，token -90% [11] | 高。账本/事实层的直接参考；不必上托管服务，可自建同构逻辑 |
| **Zep / Graphiti** | 时间感知知识图，事实带有效期，原始对话为 episode，混合语义+关键词+图遍历 [13][14] | 事实随时间变化、需要时间推理 | 图数据库、实体抽取、维护成本高 | DMR 94.8% vs MemGPT 93.4%；LongMemEval 最高 +18.5%，延迟 -90% [13] | 中低。时间有效性思想高价值；图存储对单联系人语料过重 |
| **Generative Agents memory stream** | 完整经历记录 + 检索打分（recency 指数衰减 0.995、importance 1–10、relevance 嵌入）+ 反思生成高层结论 [15] | 长时程行为一致性、 believable 行为 | 每条记忆打分/嵌入；反思调用 | 消融显示 observation/planning/reflection 都关键 [15] | 高。recency/importance/relevance 三因子可直接用于记忆排序；“反思”可映射为滚动摘要 |
| **MemoryBank** | 艾宾浩斯遗忘曲线式更新：按时间间隔和记忆重要性遗忘/强化 [16] | 陪伴场景的长期记忆与人格适应 | 需要重要性评分与衰减参数 | 在 AI companion 场景做定性+模拟定量评估 [16] | 中高。情绪/琐事可衰减，事实/边界不应衰减 |
| **RAPTOR** | 递归嵌入、聚类、摘要，构建多层级摘要树；检索时可跨抽象层级 [17] | 长文档/长历史的全局理解 | 建树成本高，适合离线构建 | QuALITY 上配合 GPT-4 绝对提升 20% [17] | 低。适合静态长文档，不适合逐轮追加的聊天 |
| **递归摘要** | 小段记忆 → 旧记忆 + 新上下文 → 新记忆 [18] | 长对话一致性、超长上下文 | 每次摘要一次调用；有损压缩 | 在公开数据集上提升一致性，可与长上下文/RAG 互补 [18] | 高。作为滚动摘要的基础；必须配“锚定原文 + 定期重建” |
| **SeCom** | 按主题切分 segment，segment 级记忆 + 压缩去噪 [19] | turn/session/摘要粒度的检索与语义质量问题 | 需要分段模型/规则 | 在 LoCoMo、Long-MT-Bench+ 上优于基线 [19] | 高。比“每条消息一个向量”更稳，适合聊天记忆单元 |
| **GraphRAG** | LLM 构建实体图 + 社区摘要，先局部回答再汇总 [20] | 全局性、主题性问题 | 建图与社区摘要成本很高 | 在百万 token 级语料的全局问题上优于传统 RAG [20] | 低。单联系人聊天不需要全局主题总结 |
| **HippoRAG** | 知识图 + Personalized PageRank 做多跳检索 [21] | 多跳、关联性强的记忆检索 | 图构建与维护 | 多跳 QA 最高 +20%；比 IRCoT 便宜 10–30 倍、快 6–13 倍 [21] | 低。除非出现大量“她朋友/她上次说的那个人”多跳问题 |
| **A-MEM** | Zettelkasten 式笔记：为每条记忆生成上下文/关键词/标签，动态链接并演化旧记忆 [22] | 记忆组织和演化 | 每条记忆一次结构化生成 | 六个基座模型上优于现有基线 [22] | 中。链接/演化思想可借，但实现复杂度高于本项目需求 |
| **SillyTavern World Info + Summarize** | 关键词触发的 lorebook 动态插入 + 自动摘要；摘要可手动修正/回滚 [33][34] | 角色设定、世界观、长期剧情记忆 | 轻量，本地扩展 | 官方文档承认摘要可能丢细节/幻觉 [34] | 中高。lorebook 适合“人设/边界/固定事实”；摘要只作辅助，必须可回滚 |
| **Anthropic context engineering** | 把上下文当有限预算：最小高信号 token 集、compaction、结构化笔记、子代理隔离 [23] | 长时程 agent 的上下文污染 | 工程改造 | 官方工程博客，基于 Claude Code 等实践 [23] | 高。方法论直接适用：压缩、笔记、隔离，而不是无限加长提示词 |

**选型结论**：不要照搬某个“记忆框架”。本项目最合适的组合是 **Mem0 式事实抽取 + Zep 式时间有效性 + Generative Agents 式三因子排序 + SeCom 式分段 + SillyTavern 式常驻设定块 + Anthropic 式上下文预算**，落在一个轻量 SQLite 存储上。

---

## 3. 推荐架构

### 3.1 总原则

1. **单一事实源**：所有下游视图（摘要、账本、检索、提示词）都从追加式事件表派生；OCR 只能追加证据，不能覆盖权威记录。
2. **读快照、写异步**：回复时读取“上一轮结束时的账本/摘要快照”；抽取、摘要、嵌入在发送后异步执行，不阻塞回复。
3. **三层上下文**：常驻状态账本（must-know）→ 滚动摘要（background）→ 最近原文窗口（verbatim）。MemoryAgentBench 把记忆能力拆成四项：准确检索、测试时学习、长程理解、选择性遗忘 [32]；本架构分别由检索、账本更新、摘要、`valid_to`/衰减覆盖这四项。
4. **确定性优先**：能用代码规则检查的，不写进提示词；提示词只保留无法规则化的表达要求。
5. **可回滚**：摘要、账本都版本化；发现漂移可从原始事件重建。

### 3.2 数据模型（SQLite，按 contact 隔离）

```sql
-- 权威事件表：只追加，不原地改内容
messages(
  id TEXT PRIMARY KEY,              -- 稳定 ID：contact + role + norm_hash + 首次 observed_at
  contact_id TEXT NOT NULL,
  role TEXT NOT NULL,               -- other | self
  content TEXT NOT NULL,
  source TEXT NOT NULL,             -- ocr | manual | self_sent | api
  event_time TEXT,                  -- 估计的发生时间（可空）
  observed_at TEXT NOT NULL,        -- 首次被系统看到的时间
  seq INTEGER NOT NULL,             -- 权威顺序，单调递增
  confidence REAL NOT NULL,         -- 来源置信度
  batch_id TEXT,                    -- 同一次 OCR 批次
  raw_order INTEGER,                -- OCR 返回顺序
  bbox_json TEXT,                   -- 气泡坐标，用于按 y 排序
  norm_hash TEXT NOT NULL,
  aliases_json TEXT,                -- OCR 变体，便于排查
  in_reply_to TEXT,                 -- 指向被回复消息
  supersedes TEXT                   -- 纠正关系
);

-- 记忆单元：按主题分段的原文/压缩文本，供检索
memory_units(
  id TEXT PRIMARY KEY,
  contact_id TEXT NOT NULL,
  kind TEXT NOT NULL,               -- segment | fact | event
  text TEXT NOT NULL,
  embedding BLOB,
  source_msg_ids TEXT NOT NULL,     -- JSON 数组
  importance REAL DEFAULT 0.5,
  confidence REAL DEFAULT 0.8,
  valid_from TEXT,
  valid_to TEXT,
  created_at TEXT NOT NULL
);

-- 状态账本：结构化 must-know
state_ledger(
  contact_id TEXT NOT NULL,
  key TEXT NOT NULL,                -- profile.name / relationship.stage / boundary.xxx ...
  value_json TEXT NOT NULL,
  confidence REAL NOT NULL,
  source_msg_ids TEXT NOT NULL,
  valid_from TEXT NOT NULL,
  valid_to TEXT,
  conflict INTEGER DEFAULT 0,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (contact_id, key, valid_from)
);

-- 滚动摘要：版本化，记录覆盖范围
summaries(
  id TEXT PRIMARY KEY,
  contact_id TEXT NOT NULL,
  version INTEGER NOT NULL,
  covers_until_msg_id TEXT NOT NULL,
  summary_json TEXT NOT NULL,       -- 结构化摘要 + 3–5 句 prose
  created_at TEXT NOT NULL,
  rebuilt_from_raw INTEGER DEFAULT 0
);
```

### 3.3 对齐/去重/定序算法（OCR 窗口 → 权威序列）

这是 P0 的核心。不要相信 OCR 返回顺序；用“已知锚点 + 视觉坐标 + 批次内去重”重建。

```
输入：OCR 批次 B = [b1..bn]（content, role, bbox?, raw_order）
     该联系人最近 M 条权威消息 tail

1. 归一化：NFKC、去首尾空白、统一全半角和标点、折叠空白 → norm
2. 粗匹配：用 norm_hash 在 tail 中找完全匹配 → 锚点
3. 模糊匹配：对剩余气泡，与 tail 中同 role 消息做相似度
   （token-set ratio ≥ 0.90 且长度差 ≤ 20% 视为同一消息）→ 锚点
4. 定序：
   a. 锚点把窗口切成若干区间
   b. 区间内的未知气泡按 bbox.y 升序（从上到下）排列
   c. 没有 bbox 时保留 raw_order，但标记 order_conf=0.3
   d. 锚点顺序与 OCR 顺序冲突时，以锚点为准
   e. tail 中位于两个锚点之间、但 OCR 没看到的权威消息保留在原位
      （这通常就是“手动输入但 OCR 漏掉”的消息）
5. 去重（只在同一批次/相邻位置内）：
   - 同 role + 同 norm_hash + 位置相邻 → 合并为一条
   - 同内容但中间隔着别的消息，或 observed_at 相差 > 120s → 视为合法重复
   - 不跨全表做“内容去重”，避免把“嗯”“哈哈”误删
6. 追加：未匹配气泡按定序结果追加到权威表，分配 seq
   - OCR 命中锚点时，只更新 observed_at/confidence，不覆盖 content
   - 模糊命中时，把 OCR 文本记入 aliases_json，保留权威文本
7. 选回复目标：
   reply_target = seq 最大的未回复 other 消息
   若有多条未回复，全部按 seq 放进“本轮需回应”，最后一条标 must_answer
   若 order_conf 低，提示词中标注“顺序不确定”，并在发送前用 gate 检查
```

**为什么需要“锚点优先”**：OCR 可能把最新消息放在最前（实际观测到的“旧感冒还没好”案例），也可能漏掉手动输入。锚点是唯一可靠的坐标系；没有锚点时，只能降低置信度，不能让模型假装确定。

**工程边界**：这套算法没有同行评审基准验证；它是基于序列对齐/事件溯源的工程推导。P0 上线前应拿 20–50 条真实窗口做回放，统计顺序错误率和漏消息率。

### 3.4 状态账本：存什么、何时更新

**账本字段（建议从最小集开始）**：

```json
{
  "profile": {
    "name": {"value": "小夏", "confidence": 0.95, "sources": ["m_123"]},
    "city": {"value": "杭州", "confidence": 0.8, "sources": ["m_88"]},
    "likes": [{"value": "猫", "confidence": 0.9, "sources": ["m_42"]}],
    "dislikes": [{"value": "被查户口", "confidence": 0.85, "sources": ["m_77"]}],
    "important_dates": [{"value": "9 月 12 日面试", "confidence": 0.9, "sources": ["m_150"]}]
  },
  "relationship": {
    "stage": {"value": "flirting", "confidence": 0.7, "sources": ["m_1", "m_99"], "since": "2026-11-20"},
    "evidence": ["她主动分享日常", "接受过两次邀约"]
  },
  "commitments": [
    {"id": "c1", "owner": "self", "text": "周日晚上给她打电话", "due": "2026-12-13", "status": "open", "sources": ["m_201"]},
    {"id": "c2", "owner": "other", "text": "她整理好照片发我", "due": null, "status": "open", "sources": ["m_199"]}
  ],
  "open_questions": [
    {"id": "q1", "asker": "other", "text": "你周末一般干嘛", "asked_at": "2026-12-09T20:14", "status": "open"}
  ],
  "boundaries": [
    {"topic": "身材评价", "type": "soft_refusal", "evidence": "她说“别老说我胖”", "sources": ["m_66"], "valid_from": "2026-11-02"}
  ],
  "emotions": {
    "label": "疲惫", "intensity": 0.6, "evidence": "连续加班", "updated_at": "2026-12-09T21:00", "half_life_hours": 24
  },
  "topics": [
    {"name": "感冒", "consecutive_turns": 2, "last_turn_at": "2026-12-09T21:02", "status": "open"}
  ],
  "self_claims": [
    {"text": "我说过我最近在学做饭", "sources": ["m_188"]}
  ]
}
```

**更新时机与规则**：

- **发送后异步**：把“本轮用户消息 + 自己的回复 + 旧账本快照”交给一个小模型/结构化输出，产生 patch 操作：`upsert`、`supersede`、`resolve_commitment`、`close_question`、`add_boundary`、`tick_topic`。
- **证据强制**：除用户明确陈述外，任何事实必须带 `sources`（真实存在的 message id），否则拒绝写入。这借鉴 Mem0 的“抽取事实 + 冲突消解” [12]，但增加证据校验，防止模型自说自话。
- **冲突处理**：新陈述明确且更新 → 旧条 `valid_to=now`，新条 `valid_from=now`；两条都明确但互斥 → 两条都保留，`conflict=1`，并让发送前门禁在相关话题上要求澄清或避免断言。时间有效性参考 Zep/Graphiti [13][14]。
- **纠正优先**：用户说“不是，我是……”时，新事实置信度上调，旧事实标记失效；不要用模型推断覆盖用户明确纠正。
- **衰减**：情绪、琐事、短期话题按半衰期衰减；事实、承诺、边界不衰减，只按有效性失效。艾宾浩斯式衰减可参考 MemoryBank [16]。
- **禁止**：回复模型不直接写账本；账本写入是独立的抽取步骤，避免“模型为自己的输出背书”。

### 3.5 滚动摘要：锚定原文、定期重建

**触发**：每 20 条权威消息，或会话间隔 > 6 小时，或 token 预算超阈值。不要每轮都摘要。

**输入**：`旧摘要 JSON + covers_until_msg_id 之后的原文 + 账本快照`。

**输出**（结构化，便于校验）：

```json
{
  "covers_until_msg_id": "m_220",
  "facts": [{"text": "她下周三面试", "sources": ["m_150"], "confidence": 0.9}],
  "commitments": [{"text": "我答应周日打电话", "owner": "self", "status": "open", "sources": ["m_201"]}],
  "open_questions": [{"text": "她还没回答周末安排", "sources": ["m_210"]}],
  "emotional_arc": "最近一周从兴奋转为疲惫，因加班",
  "boundaries": [{"text": "不喜欢被评价身材", "sources": ["m_66"]}],
  "topics": [{"text": "感冒", "turns": 2, "status": "open"}],
  "prose": "三到五句叙事摘要，供模型理解背景，不作为事实唯一来源。"
}
```

**防漂移规则**：

1. 每次摘要都带旧摘要，但**只允许新增/修正，不允许无证据删除**账本中已有的事实。
2. 每 10 次摘要更新，或检测到摘要与账本冲突时，**从原始 messages 重建**一次摘要，而不是继续“摘要的摘要”。这对应 Anthropic 的 compaction 思路：保留架构决策、未解决 bug、实现细节，丢弃冗余 [23]；也回应 SillyTavern 对摘要丢细节/幻觉的警告 [34]。
3. 摘要中的每条事实尽量带 `sources`；无法带来源的句子只放 `prose`，不进入账本。
4. 摘要只负责“叙事背景”，must-know 事实以账本为准；检索时账本优先级高于摘要。

### 3.6 检索：混合、时间衰减、按联系人隔离

**记忆单元**：按主题切分的 segment（3–8 条消息），而不是每条消息一个向量。SeCom 的证据表明 segment 级粒度在检索准确率和语义质量上更稳 [19]。

**索引**：
- SQLite FTS5 做 BM25（姓名、地点、专有名词、精确短语）。
- 向量索引（本地 embedding）做语义召回。
- 混合排序：RRF 或加权分数；Anthropic 的 Contextual Retrieval 证明“上下文嵌入 + Contextual BM25”能显著降低失败检索 [24]。
- 过滤：`contact_id`、`valid_to IS NULL`、时间范围（近期优先）。

**排序公式（建议起步值，按回放调参）**：

```
score = 0.50 * relevance
      + 0.20 * recency
      + 0.20 * importance
      + 0.10 * confidence

recency = exp(-Δt / half_life)
事实: half_life = 30 天
承诺: 不按时间衰减，按“未完成 + 临近到期”加权
情绪/琐事: half_life = 1 天
边界: 不衰减（始终高优先级）
```

三因子（relevance/recency/importance）直接来自 Generative Agents 的记忆检索设计，其 recency 使用 0.995 的指数衰减、importance 用 1–10 评分 [15]；MemoryBank 也验证了时间+重要性的遗忘/强化机制 [16]。

**查询构造**：`最后一条用户消息 + 未决问题 + 未完成承诺 + 账本关键词`。LongMemEval 的时间感知查询扩展值得借鉴 [3]。

**预算**：检索结果控制在 5 条、约 300–600 token；**must-know 事实不依赖检索**，它们已经在账本里。这样即使检索漏了，也不会丢关键事实。

### 3.7 发送前 Guardrails

分两层：确定性检查（便宜、必跑）和 LLM 评审（只在不确定/高风险时跑）。

#### 确定性检查

| 编号 | 检查 | 规则示例 | 失败动作 |
|---|---|---|---|
| G1 | **回应最后一条** | `reply_target` 与草稿的字符 bigram/实体重叠低于阈值 → 失败；若 target 是问句，草稿没有回答线索 → 失败 | 定向重写一次；仍失败则不发送/短确认 |
| G2 | **复读** | 与最近 3 条 self 消息余弦相似度 > 0.85，或 4-gram Jaccard > 0.2；与最近 10 条做“口头禅”比对 | 要求换表达；仍重复则换话题或短句 |
| G3 | **与账本矛盾** | NLI/规则判断草稿是否蕴含账本事实的反面；姓名、日期、承诺是重点 | 重写并显式给出正确事实；仍矛盾则不发 |
| G4 | **关系阶段/边界** | 账本 `relationship.stage` 低于阈值时禁止亲密/承诺升级；命中 `boundaries` 的话题禁止推进 | 直接拦截，换安全话题 |
| G5 | **格式/长度/问号** | 复用现有 `reply_quality.style_check`：字数、问句数、AI 腔、emoji、违禁词 | 直接改/重写 |
| G6 | **候选冲突** | 强制候选与 `reply_target` 相关性低时，弃用候选而不是硬套 | 允许“无候选”生成 |

G1 是解决“她最后一句被忽略”的核心。不要把“是否回应”交给模型自评；先用确定性信号，再用 LLM 评审补充语义判断。

#### LLM 评审（可选，低温度、带证据）

- 用一个便宜模型 + 固定 rubric 检查：是否回答最后一条？是否与给定事实矛盾？是否重复？是否越过边界？要求引用具体 message id 或账本键。
- MT-Bench 的研究显示强 LLM judge 与人类偏好可达 **80% 以上一致**，但也存在位置、冗长、自我增强等偏差 [30]。因此：rubric 要实例化、证据要给出、不要用同一个模型既生成又当唯一裁判。
- **SelfCheckGPT** 的思路可用于“无外部证据”的事实一致性：同一问题多次采样，事实性句子应稳定，幻觉句子会发散 [26]。**CoVe** 则先起草、再生成验证问题、独立回答、最后重写 [27]。两者都适合作为“高风险回合”的二次校验，不适合每轮都跑（成本/延迟）。
- 矛盾检测可参考 **SummaC**：把文档和摘要切成句子对，用 NLI 聚合判断不一致，在六个数据集上取得 74.4% 平衡准确率 [25]。本项目可以把“草稿 vs 账本事实/原文证据”做成小规模 NLI 检查。

#### 重写与回退策略

```
draft = generate(...)
for attempt in 1..2:
    failures = deterministic_gates(draft)
    if not failures: break
    draft = regenerate_with_failure_report(draft, failures)
if still failing:
    if risk == "low": send safe_short_ack()   # “嗯嗯，我在”
    else: no_send()                            # 宁可不回，不要回错
log trace with gate results
```

关键点：**只允许一次定向重写**。连续盲生成会放大延迟和不确定性；失败报告要具体（“你没有回应她最后一句‘旧感冒还没好’，请直接回应感冒/关心，不要重复上一句”），而不是笼统的“再自然一点”。

### 3.8 提示词组装顺序（含预算）

按“开头/结尾最强”的位置效应 [1]，把最重要的放两端：

```
[System 1] 角色/人设/说话风格（稳定，可缓存）              600–1000 tok
[System 2] 硬约束：字数、单气泡、无 emoji、安全/同意/边界   150–250 tok
[User 1]   【联系人状态账本】事实/关系阶段/承诺/未决问题/边界  350–600 tok
[User 2]   【长期背景摘要】带日期，只作背景                  250–450 tok
[User 3]   【相关记忆】top-k，带来源消息 id 和日期            250–500 tok
[User 4]   【最近对话原文】10–20 条，权威顺序，带时间戳       400–800 tok
[User 5]   【本轮必须回应】最后一条未回复消息（must_answer）   80–200 tok
[User 6]   【任务】直接回应 must_answer；不要重复上一句；
           最多一个问号；候选若冲突可弃用                    150–250 tok
[末尾]     输出格式/语言指令（现有逻辑保留）                  50–100 tok
```

总计约 **2.3–4.2k token**，远小于把 50 条历史全量塞入。要点：

- **不重复**：`最近对话原文` 与 `本轮必须回应` 按 message id 去重；must_answer 可以在末尾再引用一次，但必须标注“同上，这是你要回应的那句”，而不是复制整段历史。
- **账本在前**：must-know 事实放在开头，不依赖中段检索。
- **最后一条在最后**：模型生成前最后看到的是“要回应的那句”，符合位置效应。
- **候选软约束**：候选块改为“优先参考；若与 must_answer 冲突则忽略并说明”，避免为了采用候选而跑题。
- **显式优先级**：在系统块中明确“系统硬约束 > 账本事实 > 检索证据 > 原始聊天文本”。指令层级研究表明，模型默认不会可靠地区分不同来源的优先级，需要在提示词和训练/微调层面显式定义 [29]。
- **节奏规则收敛**：现有“话题节奏/聊天节奏”文字较长，建议压缩成 2–3 条硬规则 + 账本中的 `topics.consecutive_turns` 字段；规则越多越容易互相冲突 [7]。

### 3.9 数据流图

```
[微信/Soul 聊天窗口]
        |
        | 截图
        v
[视觉 OCR] --(bubbles, bbox, raw_order, confidence)--> [对齐器 Reconciler]
                                                          |  1. 归一化
                                                          |  2. 锚点匹配
                                                          |  3. 模糊去重
                                                          |  4. 定序/补漏
                                                          v
                                              [权威事件表 messages]
                                               (append-only, per contact)
                                                          |
              +---------------------------+---------------+---------------------------+
              |                           |                                           |
       [分段 Segmenter]          [事实/状态抽取器]                          [摘要器 Summarizer]
              |                           |                                           |
              v                           v                                           v
      [memory_units + 向量]        [state_ledger]                            [summaries 版本化]
              |                           |                                           |
              +-------------+-------------+-------------------------------------------+
                            |
                    [检索器 Retriever]
                (BM25 + 向量 + recency + 账本过滤)
                            |
                    [提示词组装器]
          (账本 -> 摘要 -> 检索 -> 最近原文 -> must_answer)
                            |
                    [回复模型 draft]
                            |
                    [发送前 Guardrails]
             (G1 回应最后一条 / G2 复读 / G3 矛盾 /
              G4 阶段边界 / G5 格式 / G6 候选冲突)
                    |                   |
                 pass                 fail
                    |                   |
                 [发送]        [定向重写一次 -> 安全回退/不发]
                    |
        [写入 self 消息 + 异步更新账本/摘要/嵌入]
```

### 3.10 存什么、何时存

| 数据 | 何时写 | 关键字段 | 备注 |
|---|---|---|---|
| `messages` | 每次 OCR 批次、每次发送后 | id、source、observed_at、seq、confidence、raw_order、bbox | 只追加；OCR 不覆盖权威内容 |
| `memory_units` | 分段后、发送后异步 | text、embedding、source_msg_ids、valid_from/to | 按主题分段；新消息只影响相邻段 |
| `state_ledger` | 发送后异步、用户纠正时 | key、value_json、confidence、sources、valid_from/to、conflict | 事实必须带证据；冲突保留双版本 |
| `summaries` | 每 20 条或会话间隔 >6h | covers_until_msg_id、summary_json、version、rebuilt_from_raw | 版本化；定期从原文重建 |
| `turn_traces` | 每轮（现有 tracing） | prompt 快照、gate 结果、重写原因 | 用于回放与指标 |

---

## 4. 分阶段落地计划

### P0：最小修复（不动存储 schema，先止血）

目标：消除“同一条消息出现两次、顺序错、最后一句被忽略、复读”四类高频问题。

1. **提示词去重**：在 `generate_reply` 内，先构造 `recent_canonical`（当前窗口 + 最近记忆按内容/角色对齐后的单一序列），再生成提示词；`memory_context` 只保留 `recent_canonical` 之前的消息，或直接改为“摘要 + 更早的少量原文”。确保最近消息只出现一次。
2. **修正标签**：把“历史对话摘要”改名为“较早的聊天记录”，或真正接入摘要；不要让模型误以为逐字日志是摘要。
3. **顺序修复**：若 OCR 结果带 bbox，按 y 排序；若不带，用最近记忆做锚点对齐；无法对齐时在提示词中标注“顺序不确定”。最后一条 must_answer 显式标注并放在末尾。
4. **回复目标字段**：从权威顺序中选 `reply_target`，提示词只要求“回应 must_answer”，而不是“继续这个对话”。
5. **两个确定性 gate**：G1（回应最后一条）+ G2（复读）；失败定向重写一次。
6. **候选改软约束**：候选与 must_answer 冲突时允许弃用。
7. **回放测试集**：从现有 trace 中抽 30–50 个真实回合，标注“最后一条”“必须回应的事实”“是否复读”，作为回归集。

**P0 验收指标**：

- 提示词中重复消息率 = **0**（按 message id 或 norm_hash 统计）。
- 顺序错误率（人工标注 30 个窗口）< **1%**；低置信度窗口必须被标记。
- “must_answer 出现在提示词最后”的比例 = **100%**。
- 最后一条回应率（人工/LLM judge）≥ **95%**。
- 复读率（与最近 3 条 self 余弦 >0.85）< **5%**。
- 不增加额外模型调用（除已有的重写一次）。

### P1：状态账本 + 锚定摘要

目标：从“每轮拼日志”升级为“账本 + 摘要 + 原文窗口”。

1. 新建 SQLite 表（messages/memory_units/state_ledger/summaries），双写现有 `chat_memory.json`，保留回退开关。
2. 实现对齐器（3.3）与 `reply_target` 选择；OCR 只追加证据。
3. 发送后异步抽取账本 patch；强制证据校验；冲突双版本。
4. 实现锚定滚动摘要（3.5），每 20 条或会话间隔触发；每 10 次重建一次。
5. 提示词改为 3.8 的顺序；账本常驻，摘要/检索按预算裁剪。
6. 增加 G3（矛盾）与 G4（阶段/边界）规则引擎的最小版本。

**P1 验收指标**：

- 用 50 条事实探针（姓名、城市、工作、日期、承诺、边界）测试：账本召回 ≥ **95%**，矛盾率 < **2%**。
- 摘要相对原文的事实保留率 ≥ **90%**，精确率 ≥ **95%**；每 5 次更新测一次漂移。
- 未决问题关闭/保留正确率 ≥ **90%**。
- 承诺遗漏率（说过要做但账本没记）< **5%**。
- 回复事实一致率（judge + 人工抽查 20%）≥ **95%**。
- 回复延迟 p95 不高于 P0 + **150ms**（抽取异步，不阻塞主链路）。

### P2：混合检索 + 完整 Guardrails

目标：长历史下的相关记忆召回、矛盾/边界/污染的系统化防御。

1. 记忆单元按主题分段（SeCom 思路 [19]），写入 embedding 与 FTS5。
2. 混合检索（BM25 + 向量 + RRF/加权），加 recency/importance/confidence 排序（3.6）。
3. 时间有效性：旧事实 `valid_to` 标记；检索默认只取有效事实；历史事实可显式查询。
4. Guardrails 全套：G1–G6 + 可选 LLM 评审（SelfCheckGPT/CoVe/SummaC 思路 [25][26][27]）。
5. 检索污染防御：所有检索结果带 source/confidence；与账本冲突时以账本为准；低置信度来源不进入 must-know。
6. 监控看板：每轮 gate 结果、重写原因、检索命中、token/延迟/成本；按联系人维度看异常。

**P2 验收指标**：

- 检索 recall@5 ≥ **90%**（用自己日志构造的 LongMemEval 式探针）。
- 关键事实在“检索失败”情况下仍由账本兜底，回复事实一致率 ≥ **95%**。
- Guardrail 误杀率 < **5%**，回退/不发送率 < **2%**。
- 边界/阶段红队集（50 条）违规 = **0**；人工复核确认。
- 每轮 token 成本不高于 P1 + **30%**；p95 延迟满足产品阈值。
- 回放：100 轮长对话中，跑题率/复读率/矛盾率相对 P0 至少下降 **50%**。

---

## 5. 参考来源

> 标注说明：**P** = 论文/官方技术报告/官方工程博客/官方文档（一手）；**S** = 开源项目文档，作为该项目行为的一手证据、作为通用架构的二手证据。所有 arXiv 摘要均通过 arXiv 官方 API 核对标题与摘要。

1. **[P]** Liu et al., *Lost in the Middle: How Language Models Use Long Contexts*, TACL 2024. https://arxiv.org/abs/2307.03172
2. **[P]** Hong, Troynikov, Huber, *Context Rot: How Increasing Input Tokens Impacts LLM Performance*, Chroma Technical Report, 2025-07-14. https://research.trychroma.com/context-rot
3. **[P]** Wu et al., *LongMemEval: Benchmarking Chat Assistants on Long-Term Interactive Memory*, ICLR 2025. https://arxiv.org/abs/2410.10813
4. **[P]** Maharana et al., *Evaluating Very Long-Term Conversational Memory of LLM Agents* (LoCoMo), ACL 2024. https://arxiv.org/abs/2402.17753
5. **[P]** Sirdeshmukh et al., *MultiChallenge: A Realistic Multi-Turn Conversation Evaluation Benchmark Challenging to Frontier LLMs*, Findings of ACL 2025. https://arxiv.org/abs/2501.17399
6. **[P]** *Multi-IF: Benchmarking LLMs on Multi-Turn and Multilingual Instructions Following*, 2024. https://arxiv.org/abs/2410.15553
7. **[P]** Jiang et al., *FollowBench: A Multi-level Fine-grained Constraints Following Benchmark for Large Language Models*, ACL 2024. https://arxiv.org/abs/2310.20410
8. **[P]** Sharma et al., *Towards Understanding Sycophancy in Language Models*, 2023. https://arxiv.org/abs/2310.13548
9. **[P]** Packer et al., *MemGPT: Towards LLMs as Operating Systems*, 2023. https://arxiv.org/abs/2310.08560
10. **[P]** Letta Docs, *Memory blocks (core memory)* and *Archival memory*. https://docs.letta.com/v1-sdk/memory/memory-blocks ; https://docs.letta.com/v1-sdk/memory/archival-memory
11. **[P]** Chhikara et al., *Mem0: Building Production-Ready AI Agents with Scalable Long-Term Memory*, 2025. https://arxiv.org/abs/2504.19413
12. **[P]** Mem0 Docs, *How Mem0 Works* and *Add Memory*. https://docs.mem0.ai/core-concepts/memory-types ; https://docs.mem0.ai/core-concepts/memory-operations/add
13. **[P]** Rasmussen et al., *Zep: A Temporal Knowledge Graph Architecture for Agent Memory*, 2025. https://arxiv.org/abs/2501.13956
14. **[P]** Graphiti (Zep) README, *A Framework for Building Temporal Knowledge Graphs*. https://github.com/getzep/graphiti
15. **[P]** Park et al., *Generative Agents: Interactive Simulacra of Human Behavior*, 2023. https://arxiv.org/abs/2304.03442
16. **[P]** Zhong et al., *MemoryBank: Enhancing Large Language Models with Long-Term Memory*, 2023. https://arxiv.org/abs/2305.10250
17. **[P]** Sarthi et al., *RAPTOR: Recursive Abstractive Processing for Tree-Organized Retrieval*, 2024. https://arxiv.org/abs/2401.18059
18. **[P]** *Recursively Summarizing Enables Long-Term Dialogue Memory in Large Language Models*, Neurocomputing. https://arxiv.org/abs/2308.15022
19. **[P]** *On Memory Construction and Retrieval for Personalized Conversational Agents* (SeCom), 2025. https://arxiv.org/abs/2502.05589
20. **[P]** Edge et al., *From Local to Global: A Graph RAG Approach to Query-Focused Summarization*, 2024. https://arxiv.org/abs/2404.16130
21. **[P]** Gutiérrez et al., *HippoRAG: Neurobiologically Inspired Long-Term Memory for Large Language Models*, NeurIPS 2024. https://arxiv.org/abs/2405.14831
22. **[P]** Xu et al., *A-MEM: Agentic Memory for LLM Agents*, NeurIPS 2025. https://arxiv.org/abs/2502.12110
23. **[P]** Anthropic Engineering, *Effective context engineering for AI agents*, 2025-09-29. https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents
24. **[P]** Anthropic, *Introducing Contextual Retrieval*, 2024-09-19. https://www.anthropic.com/news/contextual-retrieval
25. **[P]** Laban et al., *SummaC: Re-Visiting NLI-based Models for Inconsistency Detection in Summarization*, TACL. https://arxiv.org/abs/2111.09525
26. **[P]** Manakul et al., *SelfCheckGPT: Zero-Resource Black-Box Hallucination Detection for Generative Large Language Models*, EMNLP 2023. https://arxiv.org/abs/2303.08896
27. **[P]** Dhuliawala et al., *Chain-of-Verification Reduces Hallucination in Large Language Models*, 2023. https://arxiv.org/abs/2309.11495
28. **[P]** Zou et al., *PoisonedRAG: Knowledge Corruption Attacks to Retrieval-Augmented Generation of Large Language Models*, USENIX Security 2025. https://arxiv.org/abs/2402.07867
29. **[P]** Wallace et al., *The Instruction Hierarchy: Training LLMs to Prioritize Privileged Instructions*, 2024. https://arxiv.org/abs/2404.13208
30. **[P]** Zheng et al., *Judging LLM-as-a-Judge with MT-Bench and Chatbot Arena*, NeurIPS 2023. https://arxiv.org/abs/2306.05685
31. **[P]** Holtzman et al., *The Curious Case of Neural Text Degeneration*, ICLR 2020. https://arxiv.org/abs/1904.09751
32. **[P]** *Evaluating Memory in LLM Agents via Incremental Multi-Turn Interactions* (MemoryAgentBench), 2025. https://arxiv.org/abs/2507.05257
33. **[S]** SillyTavern Docs, *World Info*. https://docs.sillytavern.app/usage/core-concepts/worldinfo/
34. **[S]** SillyTavern Docs, *Summarize*. https://docs.sillytavern.app/extensions/summarize/

---

## 6. 明确未验证/不建议当作结论的命题

- **“摘要漂移会按固定速率累积”**：没有找到可引用的同行评审定量基准；本文只把它作为风险，并用“锚定原文 + 定期重建 + 来源校验”缓解。
- **“话题级复读有标准阈值”**：没有找到权威基准；G2 的阈值是工程起点，必须用本项目回放集校准。
- **“OCR 窗口对齐算法有最佳实践”**：没有检索到公开的同行评审方案；3.3 是基于序列对齐/事件溯源的工程推导，需用真实数据验证。
- **“恋爱陪伴场景的关系阶段/同意门禁有学术基准”**：没有找到；这部分应作为产品政策与规则引擎实现，并用红队测试验证，不应引用论文声称有效。
- **“qwen3.8-max 的具体上下文窗口和衰减曲线”**：本文未做模型级实测；Context Rot 报告测试了 Qwen3 系列模型，但具体版本/部署不同，结论只作方向性参考 [2]。