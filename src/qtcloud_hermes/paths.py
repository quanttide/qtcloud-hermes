"""路径与常量。

INTENT:
  核心目标:    集中本仓库的路径、Hermes 主目录与默认口径
  边界:        不做 IO、不解析数据（只探测装载目录是否存在）
  约束:        只在此处定义，其他模块不得硬编码路径
  已知假设:    装载资产在 data/：仓库检出时是仓库根的 data/，安装运行时是随包发布的同目录副本
  不确定性:    Hermes state.db 的 schema 是私有实现，升级可能变动
"""

from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CHECKOUT_DATA = PROJECT_ROOT / "data"
PACKAGED_DATA = Path(__file__).resolve().parent / "data"
DATA_ENV = "QTCLOUD_HERMES_DATA"
CONFIG_ENV = "QTCLOUD_HERMES_CONFIG"

# 导出产物的结构变更时递增（写进 manifest）
SCHEMA_VERSION = 1

# 默认来源：留空 = 不过滤来源
DEFAULT_SOURCE = ""

# Hermes 主目录：state.db 只读读取；hermes CLI 走同一环境变量
HERMES_HOME = Path(os.environ.get("HERMES_HOME", Path.home() / ".hermes")).expanduser()
STATE_DB = HERMES_HOME / "state.db"

# 文件名口径：<YYYY-MM-DD>-<会话id>.md / .jsonl
MD_SUFFIX = ".md"
JSONL_SUFFIX = ".jsonl"
MANIFEST_NAME = "manifest.json"


def data_dir_from(override: str | None, checkout: Path, packaged: Path) -> Path:
    """装载目录：QTCLOUD_HERMES_DATA > 仓库检出的 data/ > 随包发布的 data/。

    仓库检出优先，改规则表立刻生效；装成命令后包内带一份同源副本，工具才不会找不到规则。
    """
    if override:
        return Path(override).expanduser()
    if (checkout / "config.toml").exists():
        return checkout
    if (packaged / "config.toml").exists():
        return packaged
    raise SystemExit(
        f"找不到装载资产（config.toml 与 rules/）：把它们放到 {packaged}，或用 {DATA_ENV} 指定目录。"
    )


DATA_DIR = data_dir_from(os.environ.get(DATA_ENV), CHECKOUT_DATA, PACKAGED_DATA)
# 配置里的相对路径按装载目录的上一级解析（仓库检出=仓库根，安装后=包目录），
# 这样 config.toml 写 "data/rules/secrets.toml" 两种形态都对得上。
DATA_ROOT = DATA_DIR.parent
RULES_PATH = DATA_DIR / "rules" / "secrets.toml"

USER_CONFIG = (
    Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")).expanduser()
    / "qtcloud-hermes"
    / "config.toml"
)


def config_path_from(override: str | None, data_config: Path, user_config: Path) -> Path:
    """配置文件：QTCLOUD_HERMES_CONFIG > 用户配置（存在时）> 随包发布的 data/config.toml。"""
    if override:
        return Path(override).expanduser()
    if user_config.exists():
        return user_config
    return data_config


CONFIG_PATH = config_path_from(
    os.environ.get(CONFIG_ENV), DATA_DIR / "config.toml", USER_CONFIG
)
