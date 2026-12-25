# 开发指南

面向维护者：模块职责、规则引擎的口径、验证命令。

## 模块职责

| 模块 | 管什么 | 不管什么 |
|---|---|---|
| `paths.py` | 仓库路径、Hermes 主目录、文件名口径常量 | 不做 IO |
| `config.py` | 读 `data/config.toml`，解析落点与规则表 | 不查库、不写盘 |
| `catalog.py` | 只读查 `state.db`，定「哪些会话该导出」 | 不导出、不写盘 |
| `exporter.py` | 调 `hermes sessions export`，脱敏后落盘，写清单 | 不挑会话、不定规则 |
| `redact.py` | 规则引擎：读规则表 → 扫描 → 替换 → 报命中 | 不判断该不该导出 |
| `memory.py` | 长期记忆读侧：列清单、全文检索、取单条 | 不导出、不脱敏、不写盘 |
| `cli.py` | `qtcloud-hermes export/sessions/find/show/check` 的参数与打印 | 不含业务逻辑 |

依赖方向：`cli → exporter / memory / catalog / config → redact → paths`。

## 长期记忆接口的契约

写侧（`export`）与读侧（`sessions`/`find`/`show`）分开，读侧一律只读、都可 `--json`，JSON 里带 `schema_version`（结构变了就递增）。退出码三档：`0` 成功 / `2` 用法错 / `3` 未找到（读侧无结果也走 3）——智能体靠退出码判分支，比解析文本稳。

索引层是归档目录的 `manifest.json`：`id / started_at / source / message_count / md / jsonl / journal / redaction.hits / exported_at`。手工归档的老件没有 manifest，`list_archive` 按 `<YYYY-MM-DD>-<会话id>.md` 认出来（id 取会话 id，日期取前 10 位）。

检索是逐行字面量、全部关键词同行命中（`find` 的 `--per-file` / `--max-files` 只是限流）。**没有向量、没有排序模型**——查得准靠关键词选得准，别用「读懂层」这类自造概念包装它。要做语义检索是另一件事，先有真实需求再说。

## 为什么导出走 hermes CLI 而不是直读库

正文渲染（工具输出不折叠、思维链折叠、frontmatter 元数据）已经在 `hermes sessions export` 里实现。本工具只做上游没做的三件事：**按口径挑会话**、**按规则表脱敏并报命中**、**落规定目录并记清单**。渲染自己写一份就是第二个真相源。

`state.db` 仍然只读用它一处：`catalog.py` 查候选（渠道、日期窗口、归档标记）。写入一律经 hermes。

## 落点口径

`--out` > 环境变量 `QTCLOUD_HERMES_OUT` > 配置文件的 `output.root`（优先 `QTCLOUD_HERMES_CONFIG` 与 `~/.config/qtcloud-hermes/config.toml`，否则随包 `data/config.toml`）> 报错退出。**没有兜底默认目录**——导到哪里是使用者的决定。

## 规则引擎

规则是数据（`data/rules/secrets.toml` 的 `[[rule]]` 数组），引擎是代码（`redact.py`）。加一类密钥只改规则表，不动 Python。

- 每条规则：`id` / `description` / `pattern`（Python 正则）/ `replacement`（`re.sub` 替换串，可用 `\1`）；
  两个可选判据：`skip_inline_code`（落在单反引号包住的行内代码里就不算密钥）、
  `benign_if`（命中串本身匹配这个正则就算良性，如 `^[a-z-]+$` = 全小写英文词）；
- 命中报告只记「哪条规则、第几行、几个字符」，**不记密钥原文**；
- 替换后立刻复扫，命中不为零就抛 `ResidualSecrets`，该会话不落盘并让命令退出码为 1。

### 两条硬纪律

1. **左边界必须有**。实测踩过：`sk-` 规则把 `delegate-task-concurrency-diagnosis.md` 当成 API key。被字母、数字、连字符、反引号包住的串不算密钥，规则里用 `(?<![A-Za-z0-9_-])` 这类左边界挡住。
2. **假阳性先查再改规则**。`qtcloud-hermes check` 报命中时，先确认是真密钥还是讨论密钥的文字，别直接放宽规则——改规则要有一次真实误报作依据。

### 一次真实误报：复扫 15 → 0

第一版规则在真归档目录上复扫出 15 处命中，全在原会话「讨论脱敏规则」的段落里：

- 反引号与引号里的 `sk-concurrency-diagnosis`（文件名片段，19/24 字符）——光有左边界挡不住，因为它前面是引号或反引号；
- 文档里的占位符 `scheme://user:pass@host`。

两条判据各治一类，都写成规则表字段而不是代码分支：`skip_inline_code`（行内代码是引用语境；**围栏代码块不豁免**——环境变量 dump 都在围栏里）与 `benign_if`（全小写加连字符的是英文词，真密钥必有数字或大小写混合）。加完复扫归零。

代价要说清：全小写、无数字的串不再当 api_key 报。真密钥几乎都含数字或大写，这个口子换掉了「复扫永远不为零」，划算；但若哪天出现纯小写十六进制的密钥形态，这条判据要跟着改。

规则只拦技术密钥。人员、客户、内部私有信息按原样保留（留在使用者自己的归档空间，不外发）。这条口径归使用者，不由工具替他决定。

## 验证

```bash
uv sync
uv run ruff check .
uv run pytest          # 76 例：规则命中与两类假阳性判据、装载目录解析、候选筛选、端到端导出与清单、记忆读侧与技能治理、两个插件
```

真机验证（不碰归档目录，落 scratch）：

```bash
uv run qtcloud-hermes export --dry-run --session-id <前缀>
uv run qtcloud-hermes export --session-id <前缀> --out /tmp/qtcloud-hermes-e2e
uv run qtcloud-hermes check /tmp/qtcloud-hermes-e2e     # 期望「命中 0」，退出码 0
```

测试里的 hermes 用假可执行文件顶上（`tests/test_exporter.py` 的 `FAKE_HERMES`），所以测试不依赖真库、也不会写进归档目录。

## 已知边界

- 会话正在被使用时导出，之后新产生的消息不在这次导出里——用完再导出；
- 删除不属于本工具：归档推送之后要删库，走 `hermes sessions delete`，本工具不做破坏性动作。
