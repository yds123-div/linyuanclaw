# 长对话漂移与上下文退化：第二遍研究（增量、纠错与落地细节）

> 范围：只讨论“长对话为什么跑偏/忘事”，以及上下文构造、压缩、记忆与发送前校验。不重复 RPA、发送通道、模型选型。
> 与既有研究的关系：`docs/long-conversation-context-research.md` 已经建立了 Lost in the Middle / Context Rot / LongMemEval / MultiChallenge、摘要漂移、Mem0/Zep、三层架构与 P0–P2 路线。本文是第二遍：补 Anthropic 官方一手材料、persona/roleplay 漂移证据、结构化记忆的实测对比、压缩的理论边界、可执行阈值，并核对仓库当前实现。
> 日期：2026-12-09

---

## TL;DR

1. **“记不住”不是单一容量问题，而是三个叠加机制**：输入越长/干扰越多，检索与推理越不稳定（Lost in the Middle、RULER、NoLiMa、Context Rot）；多轮本身会让模型更不可靠（平均下降 39%，LLMs Get Lost）；持续对话中指令与人格会漂移（8 轮内即可测到 instruction drift）。加长上下文窗口不能同时解决这三件事。
2. **结构化状态是目前证据最强的“抗漂移”手段**。ZifaMem 在固定 judge 协议下，把“session 摘要 + episodic memory +  consolidated user model”与“完整原始对话”直接对比：四骨干模型的情商评分合并提升 **11.4%**（95% CI 6.3–17.1），persona grounding 四个骨干全部提升（Claude 相对 **+42%**）；Mem0、ZifaMem、filtered verbatim retrieval 三种记忆系统都显著优于 raw-history 部署。也就是说，**“少而结构化”比“多而原始”更好**，不是只靠摘要。
3. **Anthropic 官方把上下文当有限预算**：目标是“最小的高信号 token 集”；长任务用 compaction、structured note-taking、sub-agent 三种手段；compaction 要保留架构决策、未解决 bug、实现细节，丢弃冗余 tool 输出，并明确警告“过度压缩会丢掉后来才显得关键的细节”。这是厂商工程经验，不是对照实验，但方向与上面的实测一致。
4. **压缩有理论上限，不能把“摘要”当无损记忆**。Context Compaction Theory 把压缩建模为通信问题，证明固定预算下不存在对所有查询都最优的压缩；C-DIC 与 SeCom 也分别报告了朴素截断/摘要造成的信息损失、误差累积与检索质量下降。因此必须是“账本（事实）+ 锚定摘要（叙事）+ 最近原文（逐字）+ 确定性校验”的组合，而不是一条越来越长的摘要。
5. **重锚定（re-anchoring）有实测收益，但不能消除漂移**。1,200 段 28 轮对话、4 个 LLM 的实验中：重新注入人设降低 35–38% 的漂移，反思式提醒降低 22–27%，行为级具体指令降低 87%；**没有一种方法把漂移降到零**，且“自适应选择干预时机”并不优于固定节奏。结论是：固定节奏 + 具体、可执行的提醒，比“更频繁地重述一大段人设”更有效。
6. **persona 漂移在真实长会话里出现得很早，且不是“模型越大越稳”**。8 轮自聊即可测到 instruction drift；9 个模型的 identity drift 研究发现更大模型漂移更严重，且“给人设”不一定有帮助；100+ 轮 role-play 中 goal-oriented 对话的人格保真度下降最明显，并与指令遵循形成 trade-off。compaction 既不会可靠重置漂移，也不会显著放大漂移；一次性 anchor 可以恢复，但安慰剂对照提示其中一部分只是“语气重置”。
7. **可用的数字阈值**：Anthropic 服务端 compaction 的触发阈值可配置，Bedrock 文档给出的下限是 **50,000 tokens**；Claude Code 在窗口填满前自动 compact（社区报告约 95%，非官方文档）；DashScope/Qwen 上下文缓存最小 **1,024 tokens**，显式缓存创建按 **125%**、命中按 **10%** 计费，隐式缓存命中按 **20%** 计费；本项目当前 145 个 text 回合的平均 prompt 为 **984 tokens**，p95 **1,365**，所以“平均 ≤1.3×”对应 **≤1,279 tokens**。
8. **仓库已经有一半地基**：共享的 `context_builder.build_reply_context`、消息 `id`、`contact_state` 的 `updated_at/previous`、`covers_until_msg_id`、`reply_guard` 的复读/阶段检查、`rhythm.py` 的代码化节奏统计都已存在。真正缺的是：`source_msg_ids`、可重建的锚定摘要、显式事实的矛盾门禁、把 rhythm/boundary 默认打开并用 20 段合成长对话验证，以及把“每 6 轮抽取”改为“每 2–3 轮后台抽取”。

---

## 1. Anthropic API 原语：官方怎么说

### 1.1 上下文工程：context rot、attention budget、最小高信号 token 集

Anthropic 工程博客 [Effective context engineering for AI agents](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents)（2025-09-29）给出了目前最直接的一手表述：

- “LLMs, like humans, lose focus or experience confusion at a certain point”；needle-in-a-haystack 研究揭示了 **context rot**：输入 token 增加时，模型从上下文中准确召回信息的能力下降。
- 上下文应被视为“finite resource with diminishing marginal returns”；LLM 有一个 **attention budget**，每引入一个新 token 都会消耗一部分。
- 原因包括 transformer 的 **n² pairwise relationships**、训练分布中长序列更少、位置编码插值带来的位置理解退化；结果是 **performance gradient rather than a hard cliff**，不是到某个长度突然崩，而是长上下文下检索与长程推理精度逐步下降。
- 工程目标是“**smallest possible set of high-signal tokens** that maximize the likelihood of some desired outcome”；system prompt 要处在“right altitude”，不要把脆弱逻辑硬编码进提示词，也不要用空泛的高层指导；示例应少量、 canonical，而不是把所有 edge case 都塞进去。
- 对长时程任务，Anthropic 明确给出三种手段：**compaction、structured note-taking、multi-agent/sub-agent architectures**。其中 compaction 在 Claude Code 中“preserves architectural decisions, unresolved bugs, and implementation details while discarding redundant tool outputs or messages”，并保留“最近访问的五个文件”。
- 同一篇博客的警告很关键：“**overly aggressive compaction can result in the loss of subtle but critical context whose importance only becomes apparent later**”；实现时先最大化 recall，再优化 precision；最安全的轻量压缩是清理旧 tool results。
- structured note-taking 是“把笔记持久化到上下文窗口之外，之后再拉回”；Anthropic 的 memory tool 让 agent 通过文件系统跨会话存取信息。
- sub-agent 架构中，子 agent 可能消耗数万 token 探索，但只向主 agent 返回 **1,000–2,000 tokens** 的浓缩结果；Anthropic 称这种隔离在多 agent 研究任务上“substantial improvement”（厂商报告，非独立复现）。

这些是厂商工程经验，不是对照实验；但与第 2、3 节的论文方向一致。

### 1.2 长上下文提示：文档放前面、问题放后面、先引用再回答

Anthropic 文档 [Long context prompting tips](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/long-context-tips) 的核心建议是：

- 把长文档/长输入（约 **20K+ tokens**）放在 prompt 顶部，把 query/instructions 放在末尾；
- 用 XML 标签或 Markdown 分节组织文档；
- 要求模型先引用与问题相关的原文，再基于引用回答（ground responses in quotes）。

Anthropic 更早的量化案例 [Prompting Claude's long context window](https://www.anthropic.com/news/prompting-long-context) 提供了更细的实测：在 70K/95K token 的拼接文档上，**把 instructions 放末尾**很重要；`<scratchpad>` 里先摘录相关引文在所有 head-to-head 对比中都有帮助，代价是少量延迟；位置效应并非统一——Claude Instant 1.2 大致表现为“相关段落离问题/末尾越远越差”的单调关系，Claude 2 在 95K 时只有“middle 小幅下降”。这提示：**“中间一定最差”是过度概括**，位置效应取决于任务、模型和 prompt 结构。

### 1.3 Compaction：服务端阈值压缩的机制与边界

Anthropic 文档把压缩分成两类（见 [Compaction overview](https://platform.claude.com/docs/en/build-with-claude/compaction)、[Compaction at a token threshold](https://platform.claude.com/docs/en/build-with-claude/compaction-threshold)）：

- **threshold compaction**：对话接近 token 阈值时，API 在请求内总结较早的上下文；
- **on-demand compaction**：应用显式请求时，用摘要替换较早消息；还有 background、keep-tail、preserved thinking 等变体。

AWS Bedrock 的 Claude 文档给出了可核对的具体行为（[Compaction](https://docs.aws.amazon.com/bedrock/latest/userguide/claude-messages-compaction.html)）：

- 触发阈值可配置，**最小 50,000 tokens**；
- 压缩会额外增加一次 sampling 步骤，计入 rate limit 与计费；
- 默认摘要 prompt 要求保留“state、next steps、learnings”，并包在 `<summary>` 中；自定义 instructions 会**完全替换**默认 prompt；
- 后续请求会自动丢弃 compaction block 之前的所有 message block，从摘要继续；
- 压缩 block 上可以做 cache breakpoint，但 **compaction 触发时可能导致下一次请求 cache miss**；
- 多次压缩时，最后一个 compaction block 反映最终状态，之前的摘要被替换。

这套机制适合“聊天要持续很久”的场景，但它不是免费午餐：摘要本身是一次额外的模型调用，且会改变前缀、影响缓存。

### 1.4 Prompt caching：前缀稳定才有效，压缩/账本更新会打断缓存

Anthropic 的 [Prompt caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching) 以“前缀匹配”为核心：缓存从 prompt 开头到 cache breakpoint 的内容；5 分钟 TTL 是默认，1 小时 TTL 可用但写入更贵；cache write 约为标准输入价的 **1.25×**（5 分钟）或 **2×**（1 小时），cache read 约为 **0.1×**。最小可缓存前缀因模型而异；AWS Bedrock 文档给出的范围是 **512–4,096 tokens**（[Bedrock prompt caching](https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-caching.html)）。任何在 breakpoint 之前的改动都会使后续缓存失效；因此“稳定 persona/system → 账本 → 最近对话”这个顺序，天然与缓存存在张力：账本每 2–3 轮更新一次，就会让账本之后的缓存段失效。

本项目实际用的是 DashScope/OpenAI 兼容端点，Anthropic 缓存并不直接生效；但阿里云 [Context Cache](https://help.aliyun.com/zh/model-studio/context-cache) 的机制同样值得按前缀设计：

- 显式缓存：最小 **1,024 tokens**，创建按标准输入价 **125%**、命中按 **10%** 计费，默认 5 分钟，命中后重置；单请求最多 **4 个缓存标记**，前缀匹配只回看最近约 **20 个 content block**。
- 隐式缓存：自动开启，最小 1,024 tokens，命中按 **20%** 计费；不保证命中。
- **qwen3.8-max 是特例**：创建仍为 125%，但命中价格不是标准的 10%，具体按地域/模型定价；因此不能把 Anthropic 的 0.1× 直接套到本项目。
- 官方明确建议多轮聊天“在每次请求最后一个 content 上加缓存标记”，从第二轮开始命中上一轮前缀；role-play/few-shot 场景因前缀重复也适合缓存。

对本项目的含义：**把稳定的人设/硬约束放最前，把易变的账本/摘要/最近消息放后**；如果要用显式缓存，cache marker 应放在“稳定前缀”之后，而不是把整个 prompt 当一个块缓存。账本每 2–3 轮变化会让账本之后的缓存失效，这是可接受的，因为账本本身只有几百 token；不要把“缓存命中率”当作比“上下文正确性”更高的目标。

### 1.5 Context editing 与 memory tool：短清理 vs 长持久化

Anthropic 还有两个常被忽略的原语（官方文档索引见 [llms.txt](https://docs.claude.com/llms.txt)）：

- [Context editing](https://platform.claude.com/docs/en/build-with-claude/context-editing)：随着对话增长，清理选定的旧内容，例如旧 tool results、旧 thinking blocks；它解决的是“短期上下文里的低价值噪声”，不是长期事实。
- [Memory tool](https://platform.claude.com/docs/en/agents-and-tools/tool-use/memory-tool)：让 Claude 通过目录中的 memory files 跨会话存储/读取信息；它解决的是“窗口外的持久化”。

对本项目的类比：**账本 = memory tool 的角色；清理重复/低价值 raw 段落 = context editing 的角色**；两者不能互相替代。

---

## 2. 上下文退化证据：哪些是已确立的，哪些被夸大

### 2.1 位置效应：存在，但不是“中间永远最差”

- [Lost in the Middle](https://arxiv.org/abs/2307.03172)（Liu et al., TACL 2024）在 multi-document QA 和 key-value retrieval 上发现：相关信息在开头或结尾时表现最好，在中间时显著下降，即使模型支持长上下文。这是“位置效应”的经典证据。
- 但 [Context Rot](https://research.trychroma.com/context-rot)（Chroma, 2025-07）在 18 个模型上做的 NIAH 变体中，**没有发现 needle 位置带来显著差异**；他们强调的是“输入长度、needle-question 语义相似度、distractor、haystack 结构”这些因素。Anthropic 自己的长上下文案例也显示位置效应随模型/任务变化（Claude Instant 单调距离效应，Claude 2 只有轻微 middle dip）。

**结论**：位置效应是真实存在的现象，但不能把它简化成“中间一定最差”的固定规则。可靠的工程做法是“重要信息放两端、不要依赖中段检索”，而不是用某个固定的“中间惩罚”做设计。

### 2.2 长度与干扰：证据很硬，且不是均匀下降

- [RULER](https://arxiv.org/abs/2404.06654)（2024）评测 17 个长上下文模型、13 类任务：尽管 vanilla NIAH 接近满分，**几乎所有模型随上下文变长出现大幅性能下降**；宣称支持 32K 以上的模型中，只有一半能在 32K 维持 satisfactory performance。
- [NoLiMa](https://arxiv.org/abs/2502.05167)（ICML 2025）去掉了 needle 与问题之间的字面重叠，要求模型做潜在关联：13 个宣称 ≥128K 的模型中，**11 个在 32K 时跌破短上下文基线的 50%**；GPT-4o 从 **99.3% 降到 69.7%**。
- [Context Rot](https://research.trychroma.com/context-rot)：18 个模型，**性能随输入长度一致下降**；needle-question 相似度越低下降越快；**即使只加一个 distractor 也会降低性能**，四个 distractor 进一步累积；反直觉的是，**打乱 haystack 的逻辑顺序反而提升性能**（模型对结构化叙事更敏感，插入的 needle 更容易破坏其连贯性）；在 LongMemEval 的 **113K token full input** 上，模型相对 focused prompt 一致下降，Claude 家族因不确定性下的 abstention 下降尤其明显。
- [LongMemEval](https://arxiv.org/abs/2410.10813)（ICLR 2025）：500 个问题，覆盖信息抽取、跨会话推理、时间推理、知识更新、拒答；商业聊天助手和长上下文 LLM 在持续交互中出现 **30% 的准确率下降**。
- [LoCoMo](https://arxiv.org/abs/2402.17753)（ACL 2024）：平均 **300 轮、约 9K tokens、最多 35 个 session**；长上下文 LLM 和 RAG 都能改善，但仍显著落后人类。

### 2.3 多轮本身：不是“长度”一个变量

- [LLMs Get Lost In Multi-Turn Conversation](https://arxiv.org/abs/2505.06120)（2025）：所有测试的顶尖开源/闭源模型在多轮中都比单轮差，**平均下降 39%**（六类生成任务，20 万+ 模拟对话）；分解后是“能力小幅下降 + 不可靠性显著上升”。模型常在早期轮次做假设并过早给出最终方案，然后过度依赖该方案——“走错一步后不会恢复”。
- [MultiChallenge](https://arxiv.org/abs/2501.17399)（Findings ACL 2025）：四类真实多轮挑战（instruction retention、inference memory、versioned editing、self-coherence），所有前沿模型平均 **低于 50%**，最好的 Claude 3.5 Sonnet 也只有 **41.4%**。

**对本项目的含义**：用户说“记不住/跑偏”，很可能同时包含“事实没被召回”“早期假设被固化”“指令/人设漂移”“多轮不可靠性放大”四种机制；只加长历史或只换更大模型，不能分别解决。

---

## 3. 缓解手段与真实证据

### 3.1 滚动摘要 / compaction：有效，但默认是有损的

- Anthropic 的官方实践（见 1.1）明确：compaction 要保留“架构决策、未解决 bug、实现细节”，丢弃冗余 tool 输出；先 recall 后 precision；过度压缩会丢关键细节。
- Claude Code 的官方最佳实践（[Claude Code best practices](https://www.anthropic.com/engineering/claude-code-best-practices)）说：长会话会在窗口填满前自动 compact；`/compact` 可以带 focus（例如“保留 API 改动和测试命令”），但**长会话上的 `/compact` 本身就是一个大请求**，因为它要读完整段对话来总结；如果同一处已经纠正两次仍错，继续纠正只会把两次失败也留在上下文里，`/clear` + 一条新 prompt 往往更好。
- Claude Code 的自动触发比例没有在官方文档中给出统一数字；GitHub issue [#43981](https://github.com/anthropics/claude-code/issues/43981) 称“约 95% 硬编码、不可配置”，这属于社区报告，不应当成官方规格。
- OpenAI 的 ChatGPT memory 官方帮助文档（[Memory in ChatGPT](https://help.openai.com/en/articles/8590148-memory-in-chatgpt)）明确承认：“Memory does not retain every detail from every conversation”；memory summary “may omit details”；chat history 没有单独的存储上限，但关闭后相关记忆会在 30 天内安排删除；删除原聊天不自动删除单独的 saved memory。
- OpenAI 2026-06-04 的 [Dreaming](https://openai.com/index/chatgpt-memory-dreaming/) 把“saved memories”描述为“took a few notes, but still forgot everything that wasn’t written down”，并说 saved memories 会 stale；新系统用后台进程从多段对话合成 memory state。这是厂商产品说明，没有公开可复现的数值评测。
- LangChain 的 [Short-term memory](https://docs.langchain.com/oss/python/langchain/short-term-memory) 把方案分成 trim/delete/summarize：trim 的问题是“可能丢信息”，summarize 是更 sophisticated 的方案；但文档没有给出“何时必须摘要”的统一 token 阈值，只建议按模型上下文窗口和 token 计数决定。
- MemGPT/Letta 的分层虚拟上下文（核心记忆常驻 + archival 按需检索）见既有研究文档 [9][10]；其核心不是“摘要”，而是“把记忆分层并让模型通过工具在层间搬数据”。

**失败模式（有证据的部分）**：

- **信息损失/误差累积**：[C-DIC](https://arxiv.org/abs/2606.12411) 明确说 naive truncation/summarization 会降低 fidelity，且现有压缩器缺少跨轮 memory sharing/revision，导致“information loss and compounding errors in long dialogues”。
- **摘要粒度本身有局限**：[SeCom](https://arxiv.org/abs/2502.05589) 比较 turn-level、session-level、summarization-based 三种记忆，发现三者在检索准确率和检索内容的语义质量上“each exhibit limitations”；按主题分段的 segment-level 记忆更稳。
- **递归摘要没有无损保证**：[Recursively Summarizing](https://arxiv.org/abs/2308.15022) 证明“旧 memory + 新上下文 → 新 memory”能提升长对话一致性，也能与长上下文/RAG 互补；但论文没有证明无限递归不会漂移。
- **固定预算存在理论下界**：[Context Compaction Theory](https://arxiv.org/abs/2608.01326)（2026）把 compaction 分成“选择子集”和“生成摘要”两类，证明后者与 one-way communication complexity 等价；在固定预算下，不存在对所有查询都最优的压缩，某些查询用“生成”需要比“选择”更少的预算，另一些则相反。换句话说，**“摘要总能保留所有重要信息”在理论上不成立**。
- **产品层的承认**：OpenAI 说 summary 可能省略细节；Anthropic 说过度压缩会丢后来才重要的细节；SillyTavern 文档也警告摘要可能丢细节/幻觉（既有研究文档 [34]）。三者互相独立，结论一致。

### 3.2 结构化状态 / working memory 外置：目前最强的实测证据

这是与“恋爱军师”最相关的部分：用户的关系状态不是一段叙事，而是一组会变化的事实、边界、承诺、未决问题和阶段。

- [ZifaMem](https://arxiv.org/abs/2607.17564)（2026-07）把对话组织成 **session summaries + episodic memories + consolidated user model**，并在固定 LLM-as-judge 协议、route audit 下，与“提供完整原始对话历史”的 deployment-honest comparator 对比：
  - 四个骨干模型的 pooled emotional-intelligence 分数提升 **11.4%**（95% CI **6.3%–17.1%**）；
  - persona grounding 在四个骨干上全部提升，Claude **相对 +42%**；
  - 多轮 affect context 相对单轮 snapshot 获得 **+39% net preference**（探索性）；
  - 额外 emotion state machine 在五个 endpoint 上没有可测增益；
  - 在相同预注册协议下，ZifaMem、Mem0、filtered verbatim retrieval 三种系统都显著优于 raw-history 部署；ZifaMem 与 Mem0 在主要 preference endpoint 上统计等价（±5 点内）。
- [Mem0](https://arxiv.org/abs/2504.19413)（2025）在 LoCoMo 上与六类基线比较（含 full-context、RAG、OpenAI memory 等）：相对 OpenAI 的 LLM-as-Judge 指标 **+26%**，p95 延迟 **-91%**，token 成本 **-90%+**；图记忆版本再高约 2%。
- [Zep](https://arxiv.org/abs/2501.13956) 用时间感知知识图（事实带有效期）在 DMR 上 **94.8% vs MemGPT 93.4%**，在 LongMemEval 上最高 **+18.5%**、延迟 -90%。这支持“事实要有 valid time，旧值不能直接覆盖删除”。

**结论**：对本项目，优先级应是 **cross-session 结构化账本（事实/边界/承诺/未决问题/阶段）> 滚动摘要 > 最近原文窗口**。这不是因为“摘要没用”，而是因为账本承载的是“必须每次都在”的 must-know，摘要只承载“背景叙事”。ZifaMem 的实测支持“结构化记忆优于 raw history”，但它评估的是情商/persona 指标，不是“恋爱建议是否跑偏”；迁移到本场景仍需自己的 20 段合成长对话验证。

### 3.3 检索 vs 全量上下文：检索不是万能，但全量也不是

- LongMemEval 把长期记忆拆成 indexing / retrieval / reading 三阶段，并给出三项有效优化：session decomposition、fact-augmented key expansion、time-aware query expansion（[论文](https://arxiv.org/abs/2410.10813)）。
- LoCoMo 显示长上下文与 RAG 都能改善，但仍显著落后人类（[论文](https://arxiv.org/abs/2402.17753)）。
- SeCom 显示 turn/session/summary 三种粒度各有局限，按主题分段的 segment-level 更稳（[论文](https://arxiv.org/abs/2502.05589)）。
- Mem0 的 full-context 基线在准确率上并非不可用，但延迟/token 成本远高；记忆系统在效率上有数量级优势（[论文](https://arxiv.org/abs/2504.19413)）。
- Anthropic 的 Contextual Retrieval（既有研究文档 [24]）说明“上下文嵌入 + Contextual BM25 + rerank”能显著降低失败检索；这条不重复展开。

**结论**：本项目的单联系人语料小，不需要 GraphRAG；**账本兜底 + BM25/向量混合检索 + 时间衰减**足够。检索只用于“补充相关旧事”，must-know 不依赖检索。

### 3.4 滑动窗口 / recency：简单有效，但会丢“早期承诺”

- LangChain 文档明确：trim/delete 简单，但“may lose information from culling of the message queue”；summarize 更复杂但仍有损（[Short-term memory](https://docs.langchain.com/oss/python/langchain/short-term-memory)）。
- Chroma 的实验说明：不是“越短越好”，而是“无关内容越少越好”；distractor 和结构都会影响性能（[Context Rot](https://research.trychroma.com/context-rot)）。
- Generative Agents 的 recency/importance/relevance 三因子排序（既有研究文档 [15]）仍是可用的工程起点；但 recency 衰减不能用于“承诺/边界/事实”，这些应按有效性而不是时间衰减。

**结论**：最近原文窗口保留 **10–20 条**足够；早期承诺/边界必须进账本，不能靠“窗口刚好没滑出去”。

### 3.5 重锚定（re-anchoring）：有实测，但要“具体”而不是“更多”

- [Prompting Against Persona Drift](https://arxiv.org/abs/2609.24532)（2026-09）：1,200 段 28 轮对话、4 个 LLM、两种 persona 强度；相对无干预，**re-injection 降低 35–38%** 的 LLM-rated drift，**reflective reminder 降低 22–27%**，**behavior-specific instruction 降低 87%**；**没有一种方法消除 drift**；**没有证据表明 adaptive timing 优于 static scheduling**。作者结论：monitoring 更适合决定“纠正什么”，而不是“何时纠正”。
- [ContextEcho](https://arxiv.org/abs/2605.24279)（2026-05）：57 段真实长 agentic coding session、23 个模型；persona drift 跨 provider 出现且很早；**in-session compaction 既不可靠地重置也不显著放大 drift**；一次性 anchor 能恢复原始 assistant persona，但 placebo 对照提示其中一部分是“generic register-reset effect”；drifted prefix 在同任务续写中反而提升 tool-call fidelity（作者归因于保留的任务上下文），但在无工具聊天中会破坏输出格式/增加长度。

**结论**：重锚定要写“本轮具体要做什么/不要做什么”，而不是重复整段人设；固定节奏（例如每 N 轮或每轮系统块）比“让模型自己判断何时需要提醒”更可靠。对本项目，这意味着把“3 连问/同话题 3 条”做成代码统计后的确定指令，而不是让模型自己数。

### 3.6 子 agent / 上下文隔离：把“读得多”留在子上下文

Anthropic 工程博客明确：子 agent 可以消耗数万 token 探索，但只返回 **1,000–2,000 tokens** 的浓缩结果；Claude Code 最佳实践也建议“让子 agent 做宽搜索/长输出，主对话只要短摘要”，并给子 agent 更少的工具（例如只读 reviewer）。对本项目的类比：**OCR/截图识别、候选评分、账本抽取都可以是“子上下文”任务**，不要把它们的原始中间产物全部塞进最终回复 prompt。当前 `script_lookup` 的候选评分、`vision_analyzer` 的识别结果已经有一定隔离；账本抽取也应保持“后台小模型 + 结构化 patch”，而不是把抽取过程写进回复 prompt。

### 3.7 缓存与压缩的相互作用

- Anthropic 文档明确 compaction 可能导致下一次请求 cache miss；压缩 block 本身可以做 cache breakpoint，但摘要生成是一次额外 sampling（[Bedrock Compaction](https://docs.aws.amazon.com/bedrock/latest/userguide/claude-messages-compaction.html)）。
- DashScope 文档说明：显式缓存按前缀匹配，任何微小变化都可能导致无法命中；最多 4 个 marker，回看最近 20 个 content block；多轮聊天应在最后一个 content 加 marker（[Context Cache](https://help.aliyun.com/zh/model-studio/context-cache)）。
- 因此，**“每轮都重写账本/摘要”会持续打断缓存**；正确做法是：稳定 system/persona 前缀尽量不变，账本按 2–3 轮更新一次，最近对话每轮变化的部分放在最后。缓存优化不能反过来约束“事实必须最新”。

---

## 4. Persona / roleplay / 陪伴聊天：产品与研究

### 4.1 产品侧：三层记忆是共同方向，但技术细节不公开

- **Character.AI**：官方博客 [Smarter Memory for Smarter Chats](https://blog.character.ai/memory/)（2026-05-21）宣布 Story Memory、Facts、Memory Usage、Pin to Memory 等能力，媒体/社区普遍将其描述为“三层记忆系统”；官方没有公开 token 预算、摘要算法或独立评测。此前社区流传的“约 3,000 token 上下文”是用户估算，不是官方规格，不能当事实引用。
- **Replika**：官方帮助中心 [How does Replika's memory work?](https://help.replika.com/hc/en-us/articles/37208679176077-How-does-Replika-s-memory-work) 说记忆“built on layers”：一部分在 Memory tab 可见，另一部分属于更深的、基于模式的系统。官方没有给出可复现的评测或具体压缩策略。
- **OpenAI ChatGPT**：saved memories + reference chat history + dreaming 的后台合成；官方明确 memory 不会保留每个细节、summary 可能省略信息（[Memory in ChatGPT](https://help.openai.com/en/articles/8590148-memory-in-chatgpt)）。这是产品行为说明，不是长期对话保真度的实验报告。

**判断**：这些产品都走向“显式可见记忆 + 后台合成 + 用户可编辑”，但没有一家公开“长对话漂移率”的对照数据。不能把产品营销当成技术证据；可借用的是**产品形态**（可查看/可修正的 memory、分层、facts/pins），不是具体算法。

### 4.2 研究侧：persona/instruction drift 是稳定复现的现象

- [Measuring and Controlling Instruction (In)Stability in Language Model Dialogs](https://arxiv.org/abs/2402.10962)（2024）：用两个被指令的 chatbot 自聊，LLaMA2-chat-70B、GPT-3.5 等在 **8 轮内**出现显著 instruction drift；作者把原因部分归因于 transformer attention 在长交换中的衰减，并提出 split-softmax。
- [Examining Identity Drift in Conversations of LLM Agents](https://arxiv.org/abs/2412.00804)（2024-12）：9 个 LLM 的多轮个人主题对话；三个发现：**更大模型 identity drift 更严重**；模型差异存在但不如参数规模影响大；**assigning a persona may not help to maintain identity**。这直接反驳“模型越大/人设写得越长越稳”的直觉。
- [Persistent Personas? Role-Playing, Instruction Following, and Safety in Extended Interactions](https://arxiv.org/abs/2512.12775)（2025-12）：100+ 轮 persona 对话、7 个开源/闭源模型；persona fidelity 随对话推进下降，**goal-oriented 对话最明显**（模型要同时维持人格和指令遵循）；存在 **fidelity vs instruction-following trade-off**；对话后期 persona 回答越来越像 baseline。
- [Prompting Against Persona Drift](https://arxiv.org/abs/2609.24532) 与 [ContextEcho](https://arxiv.org/abs/2605.24279) 的数字见 3.5。
- [ZifaMem](https://arxiv.org/abs/2607.17564) 提供了“结构化记忆 vs raw history”的正向结果（见 3.2），是目前最接近“陪伴聊天长期连续性”的实测。

**对本项目的含义**：恋爱军师不是“扮演一个固定角色”那么简单，它还要维持“用户的关系阶段/目标/边界”这一层状态。Persona 漂移研究说明“重复人设”只能部分缓解；真正的稳定器是**结构化状态 + 具体行为指令 + 确定性检查**。

---

## 5. 实用数字、阈值与评估结果

### 5.1 有出处的阈值/数字

| 项目 | 数字 | 性质 | 来源 |
|---|---|---|---|
| Anthropic 服务端 compaction 最小触发 | **50,000 tokens** | 官方云文档（可配置） | [AWS Bedrock Claude compaction](https://docs.aws.amazon.com/bedrock/latest/userguide/claude-messages-compaction.html) |
| Anthropic compaction 统一默认值 | 未在官方页面确认；二手来源称 150K | 未采信 | — |
| Claude Code 自动 compact | 窗口填满前触发；社区称约 95% | 官方行为 + 社区数字 | [Claude Code best practices](https://www.anthropic.com/engineering/claude-code-best-practices)、[issue #43981](https://github.com/anthropics/claude-code/issues/43981) |
| Anthropic prompt cache 计费 | 5 分钟写入 1.25×、读取 0.1×；1 小时写入 2× | 官方文档/云文档 | [Prompt caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching)、[Bedrock caching](https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-caching.html) |
| Anthropic 最小可缓存前缀 | 512–4,096 tokens（模型相关） | 云文档 | [Bedrock caching](https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-caching.html) |
| DashScope 缓存最小 | **1,024 tokens** | 官方文档 | [Context Cache](https://help.aliyun.com/zh/model-studio/context-cache) |
| DashScope 显式缓存 | 创建 125%，命中 10%，5 分钟，最多 4 marker | 官方文档 | 同上 |
| DashScope 隐式缓存 | 命中 20%，不保证命中 | 官方文档 | 同上 |
| LongMemEval 下降 | **30%** | 论文实测 | [LongMemEval](https://arxiv.org/abs/2410.10813) |
| LoCoMo 规模 | 300 轮、9K tokens、35 sessions | 论文实测 | [LoCoMo](https://arxiv.org/abs/2402.17753) |
| 多轮平均下降 | **39%**（六类任务） | 论文实测 | [LLMs Get Lost](https://arxiv.org/abs/2505.06120) |
| MultiChallenge 前沿模型 | **<50%**，最好 41.4% | 论文实测 | [MultiChallenge](https://arxiv.org/abs/2501.17399) |
| NoLiMa 32K | 11/13 模型 <50% 基线；GPT-4o 99.3→69.7 | 论文实测 | [NoLiMa](https://arxiv.org/abs/2502.05167) |
| RULER 32K | 仅一半模型 satisfactory | 论文实测 | [RULER](https://arxiv.org/abs/2404.06654) |
| 人格漂移（28 轮） | reinjection -35–38%；reflective -22–27%；behavior-specific -87%；均未归零 | 论文实测 | [Prompting Against Persona Drift](https://arxiv.org/abs/2609.24532) |
| Instruction drift | **8 轮内**可测到 | 论文实测 | [2402.10962](https://arxiv.org/abs/2402.10962) |
| 结构化记忆 vs raw history | EQ **+11.4%**；Claude persona grounding **+42% relative** | 论文实测 | [ZifaMem](https://arxiv.org/abs/2607.17564) |
| Mem0 vs full-context/OpenAI | 准确率 +26%、p95 延迟 -91%、token -90%+ | 论文实测 | [Mem0](https://arxiv.org/abs/2504.19413) |

### 5.2 摘要式记忆的失败模式

1. **信息损失**：Anthropic 明确警告过度压缩会丢“后来才重要”的细节；C-DIC 报告朴素截断/摘要导致 fidelity 下降（[C-DIC](https://arxiv.org/abs/2606.12411)）。
2. **误差累积**：递归摘要把旧摘要继续喂给模型，错误会沿链累积；Recursively Summarizing 只证明“有帮助”，没有证明“不漂移”（[论文](https://arxiv.org/abs/2308.15022)）。
3. **粒度不匹配**：SeCom 显示 turn/session/summary 三种粒度各有检索质量缺陷（[论文](https://arxiv.org/abs/2502.05589)）。
4. **摘要省略/幻觉**：OpenAI 说 summary 可能 omit details（[帮助文档](https://help.openai.com/en/articles/8590148-memory-in-chatgpt)）；SillyTavern 文档也警告摘要可能丢细节/幻觉（既有研究文档 [34]）。
5. **“摘要的摘要”不可控**：没有 `covers_until_msg_id` 与原文锚点的摘要，无法判断它覆盖了什么、什么时候该重建；Context Compaction Theory 说明固定预算下不存在对所有查询都最优的压缩（[论文](https://arxiv.org/abs/2608.01326)）。
6. **压缩打断缓存/增加成本**：compaction 是额外 sampling，且可能造成下一次 cache miss（[Bedrock](https://docs.aws.amazon.com/bedrock/latest/userguide/claude-messages-compaction.html)）；`/compact` 本身要读完整对话（[Claude Code best practices](https://www.anthropic.com/engineering/claude-code-best-practices)）。

### 5.3 本项目当前基线（从 `data/traces.db` 读，只读）

截至 2026-12-09，`data/traces.db` 有 150 条 trace，其中 145 条 text 模式记录了有效 `prompt_tokens`：

- 平均 **983.7**，p50 **987**，p90 **1,334**，p95 **1,365**，最大 **1,532**；
- 时间范围 2026-12-07 20:49 至 2026-12-09 00:12；
- 5 条 mode 为空的 trace 没有 token 记录；当前库里也没有 unified 模式的 token 记录，需要确认 unified 路径是否写入（`generate_unified_reply` 已有 usage 记录代码，但 trace_store 统计口径要核对）。

按“平均 ≤1.3×”的预算，目标平均 **≤1,279 tokens**；如果保留当前 50 条原文窗口，再叠加账本/摘要/指令，几乎必然超预算。因此 1.3× 的前提是：**把 raw window 缩到 12–20 条，并去掉重复的“历史摘要 + 当前窗口”双份内容**。这不是拍脑袋：Chroma 的长度/干扰实验与 LangChain 的 trim 警告都支持“更短、更高信号”的方向（[Context Rot](https://research.trychroma.com/context-rot)、[LangChain](https://docs.langchain.com/oss/python/langchain/short-term-memory)）。

---

## 6. 对本仓库的建议（按已定决策对齐）

### 6.1 一个共享 context builder，两个生成路径都消费

现状（已核实源码）：

- `python/ai/context_builder.py::build_reply_context` 已经被 `generate_reply` 和 `generate_unified_reply` 共用，返回 `messages/transcript/context_text/latest_other/covers_until_ts/covers_until_msg_id/dropped`。
- 但 `state_context` 仍由两个 generator 各自调用 `build_state_prompt` 注入；摘要、节奏指令、候选、知识库等块仍各自拼装。也就是说，“上下文构造”还没有真正统一。
- unified 路径仍把 `context_text` 标成“历史对话摘要（按时间顺序；截图只用于识别最新消息…）”，实际是逐字 transcript；`unified_history_boundary` 默认 `False`，分界指令尚未生效。

建议：

1. 在 `context_builder.py` 增加 `build_prompt_context(contact, *, is_group, max_messages, char_budget, messages)`，返回结构化 sections：
   - `stable_system`（人设/硬约束/表达要求，尽量稳定，便于缓存）
   - `ledger`（`build_state_prompt` 的结果）
   - `summary`（锚定摘要，见 6.3）
   - `raw_transcript`（最近 12–20 条，带 msg id/时间戳）
   - `must_answer`（最后一条未回复的 other 消息，末尾再引用一次）
   - `directives`（代码统计出的节奏/边界指令）
   - `covers_until_ts` / `covers_until_msg_id`
2. `generate_reply` 与 `generate_unified_reply` 只负责“取 sections → 拼消息 → 调模型”，不再各自读取 state/摘要/节奏。
3. unified 路径把“历史对话摘要”改名为“权威历史记录（逐字）”；真正摘要放在 `summary` 段，并明确“截图只用于识别 T 之后的新消息”。
4. 保留 `context_text` 作为兼容字段，避免一次性改动预览/模拟接口。

### 6.2 账本：补 `source_msg_ids`、显式冲突日志、可回滚

现状（已核实源码）：

- `python/ai/chat_memory.py` 已给消息加 `id`（`new_message_id()`，加载旧数据时回填）；`merge_ocr_messages` 仍以 `(role, content)` 做序列对齐。
- `python/ai/contact_state.py::_merge_facts` 已实现：`updated_at`、`previous`、explicit 覆盖 explicit、inferred 不覆盖 explicit，inferred 与 explicit 冲突时记录日志；`maybe_update_state` 已写 `covers_until_msg_id`。
- 但 `source` 仍是“对话原话”字符串，不是 `source_msg_ids`；explicit→explicit 的改口没有冲突日志；`summary` 仍是一个 300 字字符串，没有独立的 `covers_until_msg_id`/版本/重建标记。

建议：

1. 抽取 prompt 要求模型对每条 fact/self_claim/open_loop/boundary/commitment 返回 `source_msg_ids`（写成 JSON 数组）；合并时校验这些 id 存在于权威 messages，不存在则拒绝写入或降级为 `inferred`。这借鉴 Mem0 的“抽取事实 + 冲突消解”，但增加证据校验，防止模型自说自话（[Mem0](https://arxiv.org/abs/2504.19413)）。
2. explicit→explicit 改口也写日志（old/new/updated_at/previous），并在 `build_state_prompt` 中对“刚改口”的事实加一条“最近更新”提示；这对应 LongMemEval 的 knowledge updates 能力（[论文](https://arxiv.org/abs/2410.10813)）。
3. 账本写入保持“独立抽取步骤”，回复模型不直接写账本；抽取失败保留旧状态（现状已经是这样）。
4. 频率：把 `context_state_update_every` 从默认 6 改为 **2–3**，但仍在后台线程执行；每轮只做增量 patch，首次/回填才看 200 条。**诚实说明**：2–3 轮没有直接实验依据，是在“知识更新要及时”与“调用成本”之间的工程选择；LongMemEval 只证明 knowledge update 重要，没有给出最优频率（[论文](https://arxiv.org/abs/2410.10813)）。

### 6.3 锚定滚动摘要：只覆盖 raw window 之前，从原文重建

现状：`contact_state` 的 `summary` 是“旧状态 + 最近 transcript”每次更新时生成，存在 summary-of-summary 风险；没有独立的 `covers_until_msg_id` 和重建标记。

建议：

1. 新建 `summary` 对象（可放在 `contact_states.json` 的 `summary_state`，或单独 SQLite 表）：
   ```json
   {
     "text": "3–5 句叙事摘要",
     "covers_until_msg_id": "m_220",
     "covers_until_ts": "2026-12-09T21:02:00",
     "rebuilt_from_raw": true,
     "version": 3,
     "updated_at": "..."
   }
   ```
2. 摘要只覆盖 **raw window 之前的消息**；raw window 内的消息逐字保留，不重复摘要。每次生成时输入“旧摘要（仅作背景）+ 待覆盖原文 + 账本快照”，输出必须带 `covers_until_msg_id`。
3. **禁止 summary-of-summary**：每 N 次（例如 5–10 次）或检测到摘要与账本冲突时，从原始 messages 重建，而不是继续把旧摘要当事实源。这直接对应 Anthropic 的“过度压缩会丢细节”警告与 SillyTavern 的可回滚设计（既有研究文档 [34]）。
4. 摘要中的事实句尽量带 `source_msg_ids`；无法带来源的只放 prose，不进入账本。

### 6.4 把“模型自己数”改成“代码统计 + 确定指令 + 确定校验”

现状（已核实源码）：

- `python/ai/rhythm.py` 已实现 `analyze_rhythm`（最近 6 条 self，统计连续问句；最近 3 条 self 的 bigram 交集判断 topic streak）和 `build_rhythm_directive`；但 `context_rhythm_from_code` 默认 `False`，仍走“让模型自己看记录数”的旧提示。
- `python/ai/reply_quality.py::chat_rhythm` 只做发送后分析（连续问句计数），没有把结果回灌到本轮 prompt。
- `python/ai/reply_guard.py::check_reply` 已有：最新问题是问句却只回“嗯/好/哈哈” → `latest_question_unanswered`；与最近 3 条 self 的 bigram 重叠 ≥0.85 → `repeat_self`；阶段/边界/生病/私密空间规则。**没有**“与账本 explicit 事实矛盾”的检查。

建议：

1. 在 `rhythm.py` 中把 topic streak 的输入从“只看 self”改为“self + other 的最近窗口”，并优先使用账本里的 `topics.consecutive_turns`；bigram 交集容易误判（“今天/哈哈/什么”已列入 stopword，但仍需测试）。默认开关保持 `False`，用 20 段合成长对话评估误报后再打开。
2. `reply_guard` 增加确定性的 `fact_contradiction` 检查：对账本中 `confidence=explicit` 的姓名/城市/职业/日期/承诺/边界，用规则 + 轻量 NLI（或字符/实体匹配）检查草稿是否说出相反值；命中则记录原因并触发一次定向重写。LLM judge 暂缓，先做便宜、可解释的规则。
3. 增加 `topic_repeat` 检查：如果本轮草稿与最近 3 条 self 的主题词高度重叠，且账本 `topics` 显示同一话题已连续 ≥3，则要求换话题或改写；这与 `rhythm` 的统计共用一套定义。
4. 所有检查结果写入 tracing（现有 `trace_store` 有 payload），便于从 `data/traces.db` 做只读统计。

### 6.5 Unified 路径：显式分界，避免重复回答截图里的旧消息

现状：`generate_unified_reply` 仍把 raw transcript 标成“历史对话摘要”，并把截图与历史一起给模型；`unified_history_boundary` 默认 `False`；`covers_until_ts` 取的是保留窗口最后一条消息的时间戳。

建议：

1. 打开 `unified_history_boundary`（或在 shared builder 中默认生成该段），指令明确到 id/时间：
   > 历史记录已覆盖到 `{covers_until_ts}`（最后一条 `{covers_until_msg_id}`）。截图中早于/等于该时间的消息已经在历史里，是重复内容，**不要重新回应**；只回复该时间之后的新消息。
2. OCR 侧对截图气泡做归一化去重：同 role + 同 norm_hash + 位置相邻 → 视为历史重复；不要只靠“内容完全相等”。
3. `covers_until_ts` 用“历史最后一条”的时间，而不是“截图识别时间”；这两者当前可能混淆（`add_message` 写的是 `datetime.now()`，OCR 识别时间不等于发送时间）。如果无法获得真实发送时间，至少用“首次 observed_at + 顺序”并在 prompt 中标注“时间可能不精确”。

### 6.6 两批发布：先零行为变化，再开行为开关

结合当前代码，建议明确成两批：

**Batch 1（零行为变化 / 地基）**

- 共享 `build_prompt_context`，但输出与旧版逐字一致；`context_rhythm_from_code=False`、`unified_history_boundary=False`、`context_char_budget=0`。
- 补 `source_msg_ids` 字段、`summary_state` 的 `covers_until_msg_id`、explicit→explicit 冲突日志、`previous` 回滚字段；只写不读，或读但 prompt 不变。
- 补 unified 路径的 `prompt_tokens`/`cached_tokens` 记录；补 20 段合成长对话的固定回放脚本。
- 验证：同一批 trace 重放，prompt 文本与旧版 diff 为空（或仅多出未启用的字段）。

**Batch 2（行为变化 / 开关）**

- `context_state_update_every=2–3`（后台）。
- `context_rhythm_from_code=True`（先小流量/合成集）。
- `unified_history_boundary=True`。
- `context_char_budget` 设为能保证平均 ≤1.3× 的值（从 1,200–1,400 字符起调，按 token 实测校准）。
- 打开 `fact_contradiction` / `topic_repeat` 门禁；失败只允许一次定向重写，再回退到短确认或不发送。

### 6.7 评估：只读 stats + 20 段合成/脱敏长对话

按已定决策，不把真实用户内容送出去；评估分两层：

**A. 只读统计（`data/traces.db`）**

- 每个 mode 的 `prompt_tokens` 均值/p50/p90/p95；当前 text 基线 984/987/1,334/1,365。
- 目标：平均 ≤1.3×（≤1,279）；p95 只监控，不作为硬门槛（因为长对话尾部天然更长）。
- 统计 gate 触发率、重写率、不发送率、复读率（`reply_guard.repeat_score`）、`latest_question_unanswered` 率。
- 统计缓存命中：`usage.prompt_tokens_details.cached_tokens`（DashScope 返回）；当前 trace_store 没有该字段，需要补。

**B. 20 段合成/脱敏长对话**

- 每段 50–100 轮，覆盖：姓名/城市/职业/日期等稳定事实；承诺（“周日打电话”）；未决问题；边界/软拒绝；知识更新（改口）；话题重复；连续追问。
- 指标（沿用既有研究文档的工程目标，但标注为“目标”而非文献结论）：
  - 账本事实召回 ≥95%，矛盾率 <2%；
  - 摘要事实保留率 ≥90%，精确率 ≥95%；
  - 未决问题关闭/保留正确率 ≥90%；
  - 跑题率/复读率相对基线下降 ≥50%（人工/本地 judge）；
  - 平均 prompt ≤1.3× 基线；p95 延迟不高于基线 +150ms（抽取异步）。
- 评估脚本只读 `data/traces.db` 和合成对话文件，不调用外部服务；judge 可用本地规则或人工抽样。

### 6.8 成本与预算的算术

当前 text 回合平均 984 tokens；1.3× = 1,279。一个可行的分配（仅估算，需用真实 tokenizer 校准）：

| 块 | 目标 tokens | 说明 |
|---|---|---|
| 稳定 system/persona/表达要求 | 500–650 | 尽量稳定，便于缓存 |
| 账本（facts/loops/boundaries/commitments/stage） | 250–400 | 每 2–3 轮更新 |
| 锚定摘要 | 100–200 | 只覆盖 raw window 之前 |
| 最近原文（12–20 条） | 250–450 | 比 50 条大幅缩短 |
| must_answer + 代码指令 | 80–150 | 最后一条 + 节奏/边界 |
| 合计 | 1,180–1,850 | 需要靠“砍 raw window + 去重复块”压到 ≤1,279 平均 |

如果保留 50 条原文，再加上账本/摘要，平均会明显超过 1.3×；因此**缩窗口是预算成立的前提**，不是可选项。ZifaMem/Mem0 的结果支持“结构化记忆替代大部分 raw history”，但它们的 token 统计口径与本研究不同，不能直接拿 90% 节省来套本项目（[ZifaMem](https://arxiv.org/abs/2607.17564)、[Mem0](https://arxiv.org/abs/2504.19413)）。

---

## 7. 哪些是 folklore，哪些是证据支持的

| 说法 | 判断 | 依据 |
|---|---|---|
| “上下文窗口够大 = 不会忘” | **folklore** | 长上下文下检索/推理下降，且多轮不可靠性独立存在（RULER、NoLiMa、Context Rot、LLMs Get Lost） |
| “相关信息放中间一定最差” | **过度概括** | Lost in the Middle 支持位置效应；Chroma 的 NIAH 未发现显著位置差异；Anthropic 案例显示模型/任务相关（[Lost in the Middle](https://arxiv.org/abs/2307.03172)、[Context Rot](https://research.trychroma.com/context-rot)、[Anthropic](https://www.anthropic.com/news/prompting-long-context)） |
| “上下文越长，性能一定单调下降” | **方向对，细节不对** | Chroma 明确说下降“often surprising and non-uniform”；RULER/NoLiMa 也显示任务差异（[Context Rot](https://research.trychroma.com/context-rot)） |
| “摘要能保留关键事实” | **不成立为通则** | SeCom 的粒度局限、C-DIC 的误差累积、Anthropic 的过度压缩警告、OpenAI 的 summary 省略（[SeCom](https://arxiv.org/abs/2502.05589)、[C-DIC](https://arxiv.org/abs/2606.12411)、[Anthropic](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents)、[OpenAI](https://help.openai.com/en/articles/8590148-memory-in-chatgpt)） |
| “结构化记忆比 raw history 好” | **有实测支持（特定指标）** | ZifaMem：EQ +11.4%、persona grounding +42% relative；Mem0：+26% vs OpenAI、延迟 -91%、token -90%+（[ZifaMem](https://arxiv.org/abs/2607.17564)、[Mem0](https://arxiv.org/abs/2504.19413)） |
| “模型越大，persona 越稳” | **反例** | 9 模型 identity drift：更大模型漂移更严重；persona 赋值不一定有帮助（[2412.00804](https://arxiv.org/abs/2412.00804)） |
| “多写几条‘必须/不要’就能防跑偏” | **不成立** | 多轮 instruction retention 很差；约束叠加会冲突；drift 8 轮内可测（MultiChallenge、2402.10962） |
| “自适应重锚定优于固定节奏” | **无证据** | 1,200 段 28 轮实验：未发现 adaptive timing 优于 static scheduling（[2609.24532](https://arxiv.org/abs/2609.24532)） |
| “compaction 会重置 persona drift” | **不成立/不确定** | ContextEcho：compaction 既不可靠重置也不显著放大；一次性 anchor 有效但含 placebo 成分（[2605.24279](https://arxiv.org/abs/2605.24279)） |
| “Character.AI 上下文只有 3K token” | **社区估算，非官方** | 官方博客没有公开该数字；只能作为传闻（[Character.AI blog](https://blog.character.ai/memory/)） |
| “Replika 会记住一切” | **厂商表述，需打折** | 官方说分层记忆、Memory tab 可见一部分；没有独立评测（[Replika help](https://help.replika.com/hc/en-us/articles/37208679176077-How-does-Replika-s-memory-work)） |
| “压缩后 token 少就一定更好” | **不一定** | Context Compaction Theory 证明固定预算下不存在对所有查询最优的压缩；Chroma 显示干扰/结构也重要（[2608.01326](https://arxiv.org/abs/2608.01326)） |

---

## 8. 与既有研究文档的差异（diff）

1. **新增 Anthropic 一手材料**：既有文档引用了 context engineering 博客与 Contextual Retrieval，但没有展开 compaction 的服务端机制、最小 50K 阈值、cache miss、cache 定价、context editing/memory tool；本文补上，并给出可核对 URL。
2. **新增 persona/roleplay 证据**：既有文档没有覆盖 instruction drift、identity drift、Persistent Personas、Prompting Against Persona Drift、ContextEcho；本文给出“8 轮内漂移、100+ 轮 goal-oriented 更差、重锚定有效但不归零、adaptive timing 无优势”的实测结论。
3. **新增结构化记忆的直接对比**：既有文档把 ZifaMem/Mem0 放在“业界方案”表里，但没有给出“结构化 vs raw history”的实测数字；本文给出 ZifaMem 的 +11.4% / +42% relative，以及“三种记忆系统都优于 raw-history”的结论。
4. **新增压缩的理论边界**：Context Compaction Theory 说明固定预算下不存在万能压缩；这比“摘要可能有损”的工程直觉更强，直接支持“账本 + 摘要 + 原文 + 校验”的组合。
5. **纠错 1：位置效应不要过度概括**。既有文档用 Lost in the Middle 支持“中段最容易被忽略”，并据此排序；本文保留“重要信息放两端”的工程建议，但明确位置效应任务/模型相关，Chroma 的 NIAH 未发现显著位置差异，Anthropic 案例也不是统一 U 形。
6. **纠错 2：摘要频率/20 条/6 小时不是文献结论**。既有文档把这些写成推荐值；本文把它们标为“工程起点”，没有找到同行评审的最优阈值。真正有出处的数字是 Anthropic 的 50K 最小触发、DashScope 的 1,024 最小缓存、LongMemEval 的 30% 下降等。
7. **纠错 3：1.3× 预算必须配合缩窗口**。既有文档没有给 token 预算；本文用 `data/traces.db` 的 145 个 text 回合算出平均 984 tokens，指出“保留 50 条原文 + 叠加账本/摘要”会超 1.3×，所以 raw window 必须降到 12–20 条。
8. **仓库演进**：既有文档写作时还没有 `context_builder.py`、消息 `id`、`contact_state.updated_at/previous/covers_until_msg_id`、`rhythm.py`、`unified_history_boundary`；本文按当前源码描述“已有什么/缺什么”，避免建议已经实现的东西。
9. **架构判断不变**：既有文档的“单一事实源、三层上下文、确定性优先、可回滚”仍然成立；本文只是把“账本优先、摘要锚定、代码统计、确定校验”落到具体文件和字段。

---

## 9. 来源清单

### Anthropic 官方

1. Anthropic Engineering, *Effective context engineering for AI agents*, 2025-09-29. https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents
2. Anthropic Docs, *Long context prompting tips*. https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/long-context-tips
3. Anthropic, *Prompting Claude's long context window*. https://www.anthropic.com/news/prompting-long-context
4. Anthropic Docs, *Prompt caching*. https://platform.claude.com/docs/en/build-with-claude/prompt-caching
5. Anthropic Docs, *Compaction overview*. https://platform.claude.com/docs/en/build-with-claude/compaction
6. Anthropic Docs, *Compaction at a token threshold*. https://platform.claude.com/docs/en/build-with-claude/compaction-threshold
7. Anthropic Docs, *Context editing*. https://platform.claude.com/docs/en/build-with-claude/context-editing
8. Anthropic Docs, *Memory tool*. https://platform.claude.com/docs/en/agents-and-tools/tool-use/memory-tool
9. Anthropic Engineering, *Claude Code best practices*. https://www.anthropic.com/engineering/claude-code-best-practices
10. AWS Bedrock Docs, *Compaction* (Claude Messages API). https://docs.aws.amazon.com/bedrock/latest/userguide/claude-messages-compaction.html
11. AWS Bedrock Docs, *Prompt caching*. https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-caching.html
12. GitHub anthropics/claude-code issue #43981, *Configurable auto-compact threshold percentage*. https://github.com/anthropics/claude-code/issues/43981

### OpenAI / 阿里云 / LangChain

13. OpenAI Help Center, *Memory in ChatGPT*. https://help.openai.com/en/articles/8590148-memory-in-chatgpt
14. OpenAI, *Dreaming: Better memory for a more helpful ChatGPT*, 2026-06-04. https://openai.com/index/chatgpt-memory-dreaming/
15. 阿里云百炼, *上下文缓存（Context Cache）*. https://help.aliyun.com/zh/model-studio/context-cache
16. LangChain Docs, *Short-term memory*. https://docs.langchain.com/oss/python/langchain/short-term-memory
17. LangChain Docs, *Memory overview*. https://docs.langchain.com/oss/python/concepts/memory

### 论文 / 技术报告

18. Liu et al., *Lost in the Middle: How Language Models Use Long Contexts*, TACL 2024. https://arxiv.org/abs/2307.03172
19. Hsieh et al., *RULER: What's the Real Context Size of Your Long-Context Language Models?*, 2024. https://arxiv.org/abs/2404.06654
20. Modarressi et al., *NoLiMa: Long-Context Evaluation Beyond Literal Matching*, ICML 2025. https://arxiv.org/abs/2502.05167
21. Hong, Troynikov, Huber, *Context Rot: How Increasing Input Tokens Impacts LLM Performance*, Chroma Technical Report, 2025-07-14. https://research.trychroma.com/context-rot
22. Wu et al., *LongMemEval: Benchmarking Chat Assistants on Long-Term Interactive Memory*, ICLR 2025. https://arxiv.org/abs/2410.10813
23. Maharana et al., *Evaluating Very Long-Term Conversational Memory of LLM Agents* (LoCoMo), ACL 2024. https://arxiv.org/abs/2402.17753
24. Laban et al., *LLMs Get Lost In Multi-Turn Conversation*, 2025. https://arxiv.org/abs/2505.06120
25. Sirdeshmukh et al., *MultiChallenge: A Realistic Multi-Turn Conversation Evaluation Benchmark Challenging to Frontier LLMs*, Findings ACL 2025. https://arxiv.org/abs/2501.17399
26. Packer et al., *MemGPT: Towards LLMs as Operating Systems*, 2023. https://arxiv.org/abs/2310.08560
27. Chhikara et al., *Mem0: Building Production-Ready AI Agents with Scalable Long-Term Memory*, 2025. https://arxiv.org/abs/2504.19413
28. Rasmussen et al., *Zep: A Temporal Knowledge Graph Architecture for Agent Memory*, 2025. https://arxiv.org/abs/2501.13956
29. *On Memory Construction and Retrieval for Personalized Conversational Agents* (SeCom), 2025. https://arxiv.org/abs/2502.05589
30. *Recursively Summarizing Enables Long-Term Dialogue Memory in Large Language Models*, 2023. https://arxiv.org/abs/2308.15022
31. *Context Compaction Theory*, 2026. https://arxiv.org/abs/2608.01326
32. *Context-Driven Incremental Compression for Multi-Turn Dialogue Generation* (C-DIC), 2026. https://arxiv.org/abs/2606.12411
33. *MaxIM: Maximally Informative Incremental Summarization via Reinforcement Learning*, 2026. https://arxiv.org/abs/2611.12825
34. *Measuring and Controlling Instruction (In)Stability in Language Model Dialogs*, 2024. https://arxiv.org/abs/2402.10962
35. *Examining Identity Drift in Conversations of LLM Agents*, 2024. https://arxiv.org/abs/2412.00804
36. *Persistent Personas? Role-Playing, Instruction Following, and Safety in Extended Interactions*, 2025. https://arxiv.org/abs/2512.12775
37. *Prompting Against Persona Drift: Comparing Intervention Timing and Content in LLM-Simulated Conversations*, 2026. https://arxiv.org/abs/2609.24532
38. *ContextEcho: A Benchmark for Persona Drift in Long Agentic-Coding Sessions*, 2026. https://arxiv.org/abs/2605.24279
39. *ZifaMem: Structured Memory for Persona, Preference, and Emotional Continuity in AI Companions*, 2026. https://arxiv.org/abs/2607.17564
40. *Evaluating Memory in LLM Agents via Incremental Multi-Turn Interactions* (MemoryAgentBench), 2025. https://arxiv.org/abs/2507.05257

### 产品文档

41. Character.AI Blog, *Smarter Memory for Smarter Chats*, 2026-05-21. https://blog.character.ai/memory/
42. Replika Help Center, *How does Replika's memory work?*. https://help.replika.com/hc/en-us/articles/37208679176077-How-does-Replika-s-memory-work