# src

应用源码。按模块分目录，模块边界确定后落具体结构。

## qtcloud_hermes

```text
paths.py      路径与常量（装载目录、配置路径、Hermes 主目录、文件名口径）
config.py     装载配置与落点解析
catalog.py    只读查 state.db，定候选会话
exporter.py   调 hermes 导出 → 脱敏 → 落盘 → 写清单
redact.py     脱敏规则引擎（规则是数据，引擎是代码）
memory.py     长期记忆读侧（列清单 / 检索 / 取单条）
skills/       技能治理（inventory / refs / drift / split / rules）
cli.py        qtcloud-hermes 命令行（export / check / sessions / find / show / skills）
```
