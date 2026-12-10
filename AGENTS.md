# AGENTS.md

- 开发模式、前置条件与排障：见 [DEV.md](DEV.md)
- 构建/打包：见 [BUILD.md](BUILD.md)
- 环境自检：`python scripts/dev_doctor.py --check`
- 状态/流程观察：`python scripts/dev_status.py [--watch-flow]`
- 启动/停止：`python scripts/dev_run.py start|stop|restart|status`
- 日志：`python/logs/app.log`、`python/logs/type_helper.log`；**直接 tail/grep 会乱码**，一律用 `python scripts/tail_log.py app --tail 200`（UTF-8）
- 运行时配置：`python/config/config.json`；平台配置在 `platforms.<name>`（根 `config/` 不是运行时配置）
- 网页平台发送/窗口适配与校准：见 [docs/web-platform.md](docs/web-platform.md)
- 交互桌面会话运行：`scripts/dev_session_run.ps1`（见 DEV.md）
- 代码审查规则：见 [CODING_STANDARDS.md](CODING_STANDARDS.md)
- 检查：`python scripts/check.py`（自动使用 python/venv；含 ruff、pytest、compileall、前端语法）
- 重启并冒烟：`python scripts/dev_smoke.py`
- 回复生成/候选评分/话题或聊天节奏/链路：见 [docs/reply-pipeline.md](docs/reply-pipeline.md)
- 删除/重构功能前：见 [docs/refactor-checklist.md](docs/refactor-checklist.md)
- 恋爱军师提示词：运行时内核在 `python/ai/prompts/mentor_skill_core.md`，加载逻辑在 `python/ai/skill_loader.py`；来源与许可见 `NOTICES` 和 `python/ai/prompts/LICENSE.goutoujunshi`
- MCP 适配层：设计见 [docs/mcp-server-design.md](docs/mcp-server-design.md)，使用见 [docs/mcp-server.md](docs/mcp-server.md)；启动 `python mcp_server.py`；相关测试 `tests/test_mcp_*.py`、`tests/test_ext_routes.py`；路由清单用 `python scripts/gen_mcp_manifest.py` 重新生成
- RPA 停止检查：`core/app_init.py::_check_should_stop`；外部编排点击需 `api/routes_ext.py::_allow_rpa_clicks` 临时放行