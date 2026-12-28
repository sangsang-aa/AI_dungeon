# 文档目录

[项目入口](../START_HERE.md) · [ADR-200 主线](10-design/branch-framework.md) · [看板](00-status/STATE.md) · [待办](00-status/NEXT.md)

| 用途 | 本地文档 |
|---|---|
| 查分支决议 | [索引](00-status/ADR-INDEX.md) · [原文](00-status/DECISIONS.md) · [术语](00-status/GLOSSARY.md) · [会话日志](00-status/SESSION_LOG.md) |
| 查实现与复验 | [代码地图](10-design/code-guide.md) · [游戏接口](10-design/game-api-notes.md) · [引擎物理机制](10-design/engine-physics-notes.md) · [开发规范](40-ops/DEVELOPMENT.md) · [操作手册](40-ops/RUNBOOK.md) |
| 查当前任务依据 | [资产决议](20-tasks/refactor-stage0-inventory.md) · [动作审计](30-reports/adr176-action-audit.md) · [课程](20-tasks/adr177-curriculum.md) · [近敌复核](20-tasks/adr198-near.md) · [已知问题](30-reports/known-issues.md) |
| 查固定房入口 | [控制台](20-tasks/S2.5-console.md) · [固定房](20-tasks/S3-fixed-arena.md) |

## 历史存档

2026-12-27 的[清理前快照](https://github.com/sangsang-aa/AI_dungeon/tree/6901133a0557a7c73aebfd0fb01a89148ae5538d/)保留项目入口和全部 239 个 docs 文件。[逐文件校验清单](https://github.com/sangsang-aa/AI_dungeon/blob/6901133a0557a7c73aebfd0fb01a89148ae5538d/manifest.json)记录 SHA-256 和大小。文档路径保持原样。代码、模型、备份和本地实机数据没有上传到这个独立分支。

[完整决策索引](https://github.com/sangsang-aa/AI_dungeon/blob/6901133a0557a7c73aebfd0fb01a89148ae5538d/docs/00-status/ADR-INDEX.md) · [完整会话记录](https://github.com/sangsang-aa/AI_dungeon/blob/6901133a0557a7c73aebfd0fb01a89148ae5538d/docs/00-status/SESSION_LOG.md) · [早期任务](https://github.com/sangsang-aa/AI_dungeon/tree/6901133a0557a7c73aebfd0fb01a89148ae5538d/docs/20-tasks) · [原始报告](https://github.com/sangsang-aa/AI_dungeon/tree/6901133a0557a7c73aebfd0fb01a89148ae5538d/docs/30-reports) · [论文与证据](https://github.com/sangsang-aa/AI_dungeon/tree/6901133a0557a7c73aebfd0fb01a89148ae5538d/docs/50-references)

本地保留 ADR-175 起的决定、现行设计和验收资料。旧报告目录中的 JSON 仍有脚本依赖，参考资料目录中的 source_manifest.json 供 ADR-174 回归测试读取。复核旧版时可按原路径从快照读取。以下命令只显示文档，不覆盖工作区。

```powershell
git fetch origin refs/heads/archive/docs-adr200-20261227
git show 6901133a0557a7c73aebfd0fb01a89148ae5538d:docs/00-status/DECISIONS.md
```
