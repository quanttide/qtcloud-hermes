# CHANGELOG

## [0.1.0] - 2026-12-25

### Added

- 迁入通用 Hermes CLI 工具（命令 `qtcloud-hermes`）：会话导出与脱敏（`export` / `check`）、长期记忆读侧（`sessions` / `find` / `show`）、技能治理（`skills audit|refs|drift|verify-split`）
- `data/rules/secrets.toml`（脱敏规则表）与 `data/rules/skills.toml`（技能治理规则表）：规则是数据，引擎是代码
- 个人落点配置支持 `QTCLOUD_HERMES_CONFIG` 与 `~/.config/qtcloud-hermes/config.toml`；随包 `data/config.toml` 只留缺省口径，不放个人落点
- 文档：`docs/dev-guide/` 与 `docs/user-guide/`

## [0.0.1] - 2026-10-12

初始版本。
