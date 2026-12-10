# 回复管线与链路导航

改回复生成、候选评分、话题/聊天节奏或链路时，先看这里，避免整文件通读。

## 入口与门禁

- `python/core/chat_replier.py`
  - `process_message`：识别、黑名单/白名单、转人工、刷屏、冷却、群聊过滤
  - `_generate_and_send_reply`：候选、技能、模式选择、发送、记忆写入
  - `_handle_unified_mode`：全模态（截图）分支
- `python/core/chat_recognizer.py`：`_recognize_current_chat`、`_should_reply`

## 生成与提示词

- `python/ai/reply_generator.py`
  - `generate_reply`：文本生成、提示词组装、后处理
  - `generate_unified_reply`：全模态生成
  - 提示词块：`【长期记忆】`、`【最近对话】`、`【必须回应的最新一条对方消息】`、`【话题节奏】`、`【聊天节奏】`、`【话术候选素材（优先参考，不是必须）】`、`【表达要求】`
  - 上下文只来自 `chat_memory`：`OCR → merge_ocr_messages → format_transcript`；不再单独塞一份“当前窗口”
- `python/ai/prompts/mentor_skill_core.md`：恋爱军师内核；加载在 `python/ai/skill_loader.py`

## 上下文与长期记忆

- `python/ai/chat_memory.py`
  - `merge_ocr_messages`：以记忆为权威，用序列对齐把 OCR 窗口合并成唯一、有序的记录；人工发送的 self 消息也会入库
  - `format_transcript`：统一的带时间戳对话格式
  - `build_context_for_reply`：兼容旧接口，内部委托 `ai.context_builder`
  - 每条消息带稳定 `id`（`new_message_id()`）；旧数据在 `load_memory()` 时自动补齐，供账本/摘要锚定
- `python/ai/context_builder.py`：两条生成路径共用的上下文构造
  - `build_reply_context`：取最近 N 条 → 可选字符预算截断（`context_char_budget`，0=不限）→ 输出 transcript / context_text / latest_other / covers_until_ts / covers_until_msg_id
  - `trim_to_budget`：从最旧开始丢，始终保留最近 6 条；丢弃数量写日志
- `python/ai/rhythm.py`：代码化节奏统计（`context_rhythm_from_code`，默认关）
  - `analyze_rhythm`：连续提问数、最近 3 条自己消息的重复话题关键词
  - `build_rhythm_directive`：把统计结论写成“系统已统计，不要自行重数”的指令
- `python/ai/contact_state.py`
  - `contact_states.json`：每联系人结构化事实账本（facts / self_claims / open_loops / boundaries / commitments / topics / stage / summary）
  - facts 带 `updated_at`、`source`、`previous`（上一次值）；新 explicit 覆盖旧 explicit，inferred 不覆盖 explicit 但会记冲突日志
  - `maybe_update_state`：每 `context_state_update_every` 轮后台抽取一次；合并后写 `covers_until_msg_id` / `last_state_update_at`
  - `build_state_prompt`：把账本渲染成 prompt；推断信息标注“推断”，禁止当事实说
- 上下文开关（`DEFAULT_CONFIG`，默认全部关闭/不限）：
  - `context_char_budget`（int，0=不限）
  - `context_rhythm_from_code`（bool）
  - `unified_history_boundary`（bool，全模态路径注入“历史覆盖到 T，截图中早于 T 的是重复”）
  - `context_fact_guard`（bool，发送前检查与账本 explicit 事实/自我声明冲突）
- `scripts/backfill_contact_state.py`：手动回填某个联系人的状态

## 发送前门禁

- `python/ai/reply_guard.py`
  - `detect_ai_suspicion`：对方试探“是不是 AI/机器人”时暂停自动回复（`ai_suspicion_handoff`）
  - `filter_candidates`：未见面阶段过滤私密邀约；对方生病/软拒绝时过滤继续邀约的候选
  - `stage_warning_for_prompt`：把本轮硬性约束注入 system prompt
  - `check_reply`：发送前检查；违反时去候选、加约束重生成一次，仍违反则放弃发送

## 候选与评分

- `python/ai/script_lookup.py`
  - `fetch_candidates`：抓 2 组话术 + 1 条导师
  - `filter_candidates_with_report`：本地淘汰（重复/凭空词/红线）并返回原因
  - `score_candidates`：逐条四维评分 + 理由
  - `prepare_candidates`：抓取 → 过滤 → 评分 → 只保留 `> min_score` 的候选
- 权重：`SCORE_WEIGHTS`（context 0.40 / intent 0.20 / natural 0.25 / safe 0.15）
- 门槛：`script_lookup_min_score`（默认 0.85，严格 `>`）；评分默认用视觉/Flash 模型，可用 `script_lookup_score_model` 覆盖

## 质量分析

- `python/ai/reply_quality.py`
  - `style_check`：字数、问句数、AI 腔词
  - `adoption_check`：最终回复与入选候选的相似度
  - `chat_rhythm`：最近自己连续问句数、本轮是否问句、是否触发 3 连问上限

## 链路

- `python/core/tracing.py`：回合级 API、脱敏、payload
- `python/core/trace_store.py`：SQLite 写入/查询/保留
- `python/api/routes_trace.py`：列表/详情/重放/导出/清空
- 数据：`data/traces.db`（开发）；打包后 `%APPDATA%\LinYuanClaw\data\traces.db`
- 前端：`frontend/index.html` 的 `view-trace`、`loadTraces`、`loadTraceDetail`、`traceCandidatesBlock`

## 模拟与验证

- `POST /api/simulate-message`
  - `message`、`contact_name`、`is_group`
  - 可选 `history`：`[{"role": "self|other", "content": "..."}]`，不含本次 `message`
  - 只生成、不发送、不写记忆
- 链路页：侧栏「链路」tab；详情可看候选评分、风格、聊天节奏、重放结果