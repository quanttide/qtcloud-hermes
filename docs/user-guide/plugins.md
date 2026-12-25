# Hermes 插件

`plugins/` 下是本仓维护的两个 Hermes 插件正本（standalone）。插件是 Hermes 运行时的一部分，不经 `uv tool install` 安装。

## 装

把插件目录软链进 Hermes 的插件目录，再启用：

```bash
ln -s "$(pwd)/plugins/qtfounder-report" ~/.hermes/plugins/qtfounder-report
hermes plugins enable qtfounder-report
hermes plugins doctor qtfounder-report
```

停用或重载：

```bash
hermes plugins disable <名> && hermes plugins enable <名>   # 改代码后热载
```

## qtprofile-context

每轮注入长期记忆入口（`qtcloud-hermes` 的归档清单与查法）与四段判断卡提醒；本会话还没出过判断卡就要写文件／跑改状态的命令时，用 `pre_tool_call` 拦下。

长期记忆的归档目录按下面的顺序取，取不到就不注入：

1. 环境变量 `QTPROFILE_CONTEXT_ARCHIVE_DIR`；
2. `qtcloud-hermes` 的配置 `output.root`（配置位置同 CLI：`QTCLOUD_HERMES_CONFIG` > `~/.config/qtcloud-hermes/config.toml`）。

## qtfounder-report

回复只留「意义」：按段落判细节，把细节写进 `qtcloud-work` 的产物（默认工作空间 `hermes`、类别 `journal`），回复尾补一行定位串（`量潮办公云 · 工作空间 hermes · 类别 journal · 文件 <产物名>`）。

- 裁剪默认**关闭**：回复原样发出、整条进流水；只有显式的 `<!--report-->` 仍按标记切。设 `QTFOUNDER_REPORT_TRIM=1` 并热载才恢复裁剪。
- 写云上走 `qtcloud-work` CLI 的产物命令；令牌取 `QTCLOUD_WORK_TOKEN`（进程没带就从 `~/.hermes/.env` 兜底读）。写不出去只记警告，不改用户看到的回复。
- 可覆盖的环境变量：`QTFOUNDER_JOURNAL_WORKSPACE`、`QTFOUNDER_JOURNAL_CATEGORY`、`QTFOUNDER_QTCLOUD_WORK_CLI`、`QTFOUNDER_OFFICE_CLOUD`、`QTFOUNDER_REPORT_TRIM`。
