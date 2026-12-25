"""技能治理：体量、归属、整洁度、同一判据一处。

INTENT:
  核心目标:    把创始人对自己技能库的治理判据做成可跑的检查，输出能判死的事实
  边界:        只读技能目录与 .usage.json / .bundled_manifest；不改任何技能文件
  约束:        零第三方依赖；口径全部来自 data/rules/skills.toml；每项检查给退出码
  已知假设:    Hermes 的技能库就是「含 SKILL.md 的目录」，软链技能另判（os.walk 不跟软链）
  不确定性:    Hermes 的 .usage.json 字段是私有实现，字段变动在 inventory 同步
"""

from .drift import DriftReport, find_drift
from .inventory import SkillRecord, scan
from .refs import RefIssue, check_skill_refs
from .rules import SkillsRules, load_rules
from .split import SplitReport, verify_split

__all__ = [
    "DriftReport",
    "RefIssue",
    "SkillRecord",
    "SkillsRules",
    "SplitReport",
    "check_skill_refs",
    "find_drift",
    "load_rules",
    "scan",
    "verify_split",
]
