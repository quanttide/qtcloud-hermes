"""装载配置。

INTENT:
  核心目标:    读 data/config.toml，产出 Config；解析导出落点与规则表路径
  边界:        只解析配置，不查库、不写盘
  约束:        落点优先级 --out > QTCLOUD_HERMES_OUT > config.output.root > 报错，不设兜底目录
  说明:        配置文件取 QTCLOUD_HERMES_CONFIG > ~/.config/qtcloud-hermes/config.toml > 随包 data/config.toml
  已知假设:    配置用 TOML（stdlib tomllib），因此本项目零第三方依赖
  不确定性:    配置项随使用演进，缺项一律按缺省值工作
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

from .paths import CONFIG_PATH, DATA_ROOT, RULES_PATH

OUT_ENV = "QTCLOUD_HERMES_OUT"


@dataclass(frozen=True)
class Config:
    """装载配置：缺项按缺省值。"""

    output_root: Path | None = None
    rules_file: Path = RULES_PATH
    source: str = ""
    include_archived: bool = False
    journal_root: Path | None = None


def _resolve(path_text: str) -> Path:
    """相对路径按装载目录的上一级解析，绝对路径与 ~ 原样展开。"""
    path = Path(path_text).expanduser()
    return path if path.is_absolute() else DATA_ROOT / path


def load_config(path: Path | None = None) -> Config:
    """读配置文件；文件不存在时返回缺省配置。"""
    path = path or CONFIG_PATH
    if not Path(path).exists():
        return Config()
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    output = data.get("output", {})
    rules = data.get("rules", {})
    select = data.get("select", {})
    memory = data.get("memory", {})
    root_text = output.get("root")
    journal_text = memory.get("journal_root")
    return Config(
        output_root=_resolve(root_text) if root_text else None,
        rules_file=_resolve(rules["file"]) if rules.get("file") else RULES_PATH,
        source=select.get("source", ""),
        include_archived=bool(select.get("include_archived", False)),
        journal_root=_resolve(journal_text) if journal_text else None,
    )


def resolve_output_root(override: str | None, config: Config) -> Path:
    """按 --out > QTCLOUD_HERMES_OUT > 配置 > 报错 的顺序定导出目录。"""
    if override:
        return _resolve(override)
    env_value = os.environ.get(OUT_ENV)
    if env_value:
        return _resolve(env_value)
    if config.output_root:
        return config.output_root
    raise SystemExit(
        f"未指定导出目录：用 --out <目录>，或设 {OUT_ENV}，或在 config.toml 写 output.root。"
    )


def resolve_rules_file(override: str | None, config: Config) -> Path:
    return _resolve(override) if override else config.rules_file
