"""测试环境隔离：不读本机用户配置与外部装载目录，只用仓库自带的 data/。"""

from __future__ import annotations

import os
import tempfile

# 在导入 qtcloud_hermes.paths 之前生效（paths 在 import 时解析配置路径）。
os.environ.pop("QTCLOUD_HERMES_CONFIG", None)
os.environ.pop("QTCLOUD_HERMES_DATA", None)
os.environ["XDG_CONFIG_HOME"] = tempfile.mkdtemp(prefix="qtcloud-hermes-test-config-")
