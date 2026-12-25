# 量潮 Hermes 云（qtcloud-hermes）

Hermes 适配的可部署应用：会话归档脱敏、长期记忆读侧与技能治理的命令行工具。

## 装

```bash
uv sync
uv run qtcloud-hermes --help          # 不装也能用
uv tool install .                     # 装成 PATH 上的 qtcloud-hermes
```

## 用

### 会话归档

`export` 把 Hermes 里的会话导出到规定目录，过规则引擎脱敏，记一份清单。

```bash
qtcloud-hermes export --session-id 20261021_124932 --journal <日志文件>
qtcloud-hermes export --dry-run
qtcloud-hermes check
```

产物（文件名口径 `<YYYY-MM-DD>-<会话id>`）：`.md` 是会话全文（正文与工具输出不折叠，文件头补「对应日志路径」与「脱敏口径」）；`.jsonl` 是原始记录（含 messages，`hermes sessions import` 可回灌）；`manifest.json` 是清单（选区、字节数、各规则命中数、导出时间）。

**未脱敏的原文不落地**：导出先到临时目录，规则跑完、复扫为零才写进归档目录。

长期记忆读侧（全部只读、都支持 `--json`）：

```bash
qtcloud-hermes sessions              # 有哪些归档、对应哪篇日志
qtcloud-hermes find <关键词...>       # 关键词检索：日志在前、原文在后
qtcloud-hermes show <会话id>          # 取一条：默认文件头，--raw 全文
```

### 技能治理

`skills` 把「治自己的技能库」里能判死的部分做成检查——体量、归属、整洁度、同一判据多处、拆分验收。

```bash
qtcloud-hermes skills audit
qtcloud-hermes skills refs
qtcloud-hermes skills drift
qtcloud-hermes skills verify-split <改后目录> <改前备份> --extra-pool <案例集>
```

退出码 0／1／2，全部支持 `--json`；口径与同题词在 `data/rules/skills.toml`（改规则不改代码）。判据见 [技能治理](docs/dev-guide/skill-governance.md)，用法见 [治理自己的技能库](docs/user-guide/skills.md)。

## Hermes 插件

`plugins/` 下是本仓维护的两个 Hermes 插件正本（standalone）：`qtprofile-context`（每轮注入长期记忆入口与判断卡提醒，没出卡就想改状态时拦下）与 `qtfounder-report`（回复细节抽成流水写进 `qtcloud-work`，回复尾补定位串）。它们不经 `uv tool install` 安装，软链进 `~/.hermes/plugins/` 再 `hermes plugins enable` 即可；用法与配置见 [插件](docs/user-guide/plugins.md)。

## 配

随包缺省的 `data/config.toml` 只管规则表位置与默认筛选口径，不放个人落点。落点优先级：`--out` > 环境变量 `QTCLOUD_HERMES_OUT` > 配置文件 `output.root` > 报错，**没有兜底默认目录**——导出到哪里是使用者的决定。

个人配置用 `QTCLOUD_HERMES_CONFIG` 指向自己的 `config.toml`，或放在 `~/.config/qtcloud-hermes/config.toml`（存在即生效，优先于随包缺省）。

规则表随包发布：改源仓 `data/rules/` 后要 `uv tool install --force .` 重新装，或临时用 `QTCLOUD_HERMES_DATA=<仓根>/data` 跑。

## 结构

```text
data/                       应用装载的数据资产
├── config.toml             缺省配置（规则表位置与默认口径）
└── rules/
    ├── secrets.toml        脱敏规则表（规则是数据，引擎是代码）
    └── skills.toml         技能治理规则表（阈值、扫描根、同题词）
docs/                       文档（dev-guide / user-guide）
examples/                   可运行的使用示例
plugins/                    Hermes 插件正本（qtprofile-context / qtfounder-report）
scripts/                    开发与运行脚本
src/qtcloud_hermes/         源码（paths / config / catalog / exporter / redact / memory / cli / skills）
tests/                      测试
```

## 文档

- [开发指南](docs/dev-guide/index.md)
- [用户指南](docs/user-guide/index.md)

## 许可

[Apache 2.0](LICENSE)
