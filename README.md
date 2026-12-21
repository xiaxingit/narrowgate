# 窄门 Narrow Gate

窄门是面向个人 A 股研究与盘中决策的本地系统：研究提供依据，每日决策明确当天的判断与计划，盯盘跟踪计划中的条件和事实，收盘后回写复盘。

OpenWatch 是窄门的采集与即时通知子系统，负责公开账号与资讯的新内容采集、去重、原文推送和本机管理入口。

## 仓库结构

| 路径 | 内容 |
| --- | --- |
| `openwatch/` | OpenWatch 全部源码、`OpenWatch Collector` Chrome 扩展、测试与安装说明，见 [openwatch/README.md](openwatch/README.md) |
| `docs/requirements/` | 窄门产品需求 |
| `docs/design/` | 观点中心（Opinion Center）设计 |
| `docs/plans/` | 观点中心实施计划 |

## 文档

- [窄门产品需求](docs/requirements/narrowgate-product-requirements.md)
- [观点中心设计](docs/design/2026-11-08-opinion-center-design.md)
- [观点中心实施计划](docs/plans/2026-11-08-opinion-center.md)
- [OpenWatch 安装与使用](openwatch/README.md)

## 快速开始

按 [openwatch/README.md](openwatch/README.md) 安装依赖、加载 Chrome 扩展、配置通知渠道，并启用需要监控的来源。

平台级 LLM 提供方（OpenAI 兼容接口 / 本机 Codex CLI / 本机 Qoder CLI）通过 `python3 openwatch.py llm` 统一配置与切换；详见 [openwatch/README.md](openwatch/README.md) 的「平台 LLM 配置（llm）」。
