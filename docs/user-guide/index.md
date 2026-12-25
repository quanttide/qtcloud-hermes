# 用户指南

面向使用者：装法与日常用法。

## 装

```bash
cd qtcloud-hermes
uv sync
uv run qtcloud-hermes --help          # 不装也能用
uv tool install .          # 装成 PATH 上的 qtcloud-hermes
```

## 配

随包缺省的 `data/config.toml` 只管规则表位置与默认筛选口径；**导出到哪**属于个人落点，用 `QTCLOUD_HERMES_CONFIG` 指向自己的 `config.toml`，或放在 `~/.config/qtcloud-hermes/config.toml`（存在即生效）：

```toml
[output]
root = "<归档目录>"

[memory]
journal_root = "<工作日志目录>"

[rules]
file = "data/rules/secrets.toml"
```

临时改落点用 `--out <目录>`，或用环境变量 `QTCLOUD_HERMES_OUT`。

## 用

导出今天有活动的会话（含脱敏、清单）：

```bash
qtcloud-hermes export
```

指定会话（id 可以只给唯一前缀），并记下对应的工作日志：

```bash
qtcloud-hermes export --session-id 20261021_124932 --journal data/journal/hermes/2026-10-21.md
```

先看会导出什么，不写盘：

```bash
qtcloud-hermes export --dry-run --date 2026-10-21 --source weixin
```

复扫归档目录，确认没有漏网密钥：

```bash
qtcloud-hermes check
```

退出码：`0` 成功（含「命中 0」）／`1` 没候选、或有命中未通过／`2` 用法错。

## 长期记忆接口

归档 + 工作日志合起来是智能体的长期记忆。三个只读入口（都支持 `--json`，契约稳定）：

```bash
qtcloud-hermes sessions              # 有哪些归档：id / 日期 / 来源 / 消息数 / 脱敏命中 / 对应日志
qtcloud-hermes find 脱敏 假阳性        # 关键词检索，日志（提炼件）在前、归档原文在后
qtcloud-hermes show 20261021_1455    # 取一条：默认给文件头，--raw 全文，--json 结构化
```

分工：会话里每轮注入的工作记忆只放指针与口径；正文与来龙去脉进这份长期记忆，靠 `qtcloud-hermes find` 现场取。

- `find` 是**全部关键词同行**命中，不做向量、不做排序模型——查得准靠关键词选得好；
- 每条归档结果带 `journal` 字段，指回对应的工作日志；
- 归档目录里的 `README.md` 不当记忆，跳过。

## 一次归档的完整顺序

1. 写工作日志（`data/journal/<域>/<日期>.md`）——提炼件；
2. `qtcloud-hermes export --session-id <id> --journal data/journal/<域>/<日期>.md`——原文留档；
3. `qtcloud-hermes check` 确认命中 0；
4. 提交并推送归档仓；
5. 推送之后才删 `state.db` 里的会话行（`hermes sessions delete`）。

顺序不能倒：**先推归档，再删库**。归档没推就删，原文就没了。
