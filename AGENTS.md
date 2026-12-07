# AGENTS.md

- 开发模式、前置条件与排障：见 [DEV.md](DEV.md)
- 构建/打包：见 [BUILD.md](BUILD.md)
- 环境自检：`python scripts/dev_doctor.py --check`
- 状态/流程观察：`python scripts/dev_status.py [--watch-flow]`
- 启动/停止：`python scripts/dev_run.py start|stop|restart|status`
- 日志：`python/logs/app.log`、`python/logs/type_helper.log`
- 检查：`python -m ruff check --select E9,F63,F7,F82 python scripts tests`、`python -m pytest -q`
- 恋爱军师提示词：运行时内核在 `python/ai/prompts/mentor_skill_core.md`，加载逻辑在 `python/ai/skill_loader.py`；来源与许可见 `NOTICES` 和 `python/ai/prompts/LICENSE.goutoujunshi`