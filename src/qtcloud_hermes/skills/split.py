"""拆分验收：拿改前备份逐行比对拆分结果。

INTENT:
  核心目标:    判「把 SKILL.md 拆进 references」之后内容有没有丢，并报体量前后
  边界:        只比对文本覆盖与体量；不判断内容对错、不改文件
  约束:        体量与内容两条都要过——体量过但内容丢 = 白改
  已知假设:    备份目录里是同名技能目录的改前原样（SKILL.md + references/）
  不确定性:    标题升级、按主题拆成两份 references 会报假命中，需逐处看
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .rules import SkillsRules, load_rules


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _lines(text: str) -> list[str]:
    out = []
    for line in text.splitlines():
        s = line.strip()
        if len(s) < 12 or s.startswith(("#", "|---")):
            continue
        out.append(s)
    return out


def _windows(line: str, width: int = 8, step: int = 4) -> list[str]:
    compact = re.sub(r"\s+", "", line)
    return [compact[i:i + width] for i in range(0, max(1, len(compact) - width + 1), step)]


@dataclass
class SplitReport:
    skill: str
    before_lines: int = 0
    before_chars: int = 0
    main_lines: int = 0
    main_chars: int = 0
    ref_lines: int = 0
    ref_chars: int = 0
    checked: int = 0
    missing: list[str] = field(default_factory=list)
    rewritten: int = 0
    size_ok: bool = False

    @property
    def content_ok(self) -> bool:
        return not self.missing

    @property
    def ok(self) -> bool:
        return self.size_ok and self.content_ok

    def as_dict(self) -> dict:
        return {
            "skill": self.skill,
            "before": {"lines": self.before_lines, "chars": self.before_chars},
            # 体量只算 SKILL.md 正文（触发成本）；references 按需加载，只作信息项
            "after": {
                "main": {"lines": self.main_lines, "chars": self.main_chars},
                "references": {"lines": self.ref_lines, "chars": self.ref_chars},
            },
            "size_ok": self.size_ok,
            "content_ok": self.content_ok,
            "checked_lines": self.checked,
            "rewritten_lines": self.rewritten,
            "missing": self.missing,
        }


def verify_split(skill_dir: str | Path, backup_dir: str | Path,
                 rules: SkillsRules | None = None,
                 extra_pool: tuple[str, ...] = ()) -> SplitReport:
    """比对改前备份与改后目录：体量是否过线、内容有没有丢行。

    extra_pool 是要一并算作「改后落点」的目录或文件——内容搬到 gallery 案例集时，
    只比 SKILL.md + references 会把搬对的全报成丢失。
    """
    rules = rules or load_rules()
    skill = Path(skill_dir)
    backup = Path(backup_dir)
    report = SplitReport(skill=skill.name)

    old_main = backup / "SKILL.md"
    new_main = skill / "SKILL.md"
    if not old_main.exists():
        report.missing.append(f"备份里没有 SKILL.md：{old_main}")
        return report
    if not new_main.exists():
        report.missing.append(f"改后没有 SKILL.md：{new_main}")
        return report

    old_text = _read(old_main)
    report.before_lines = old_text.count("\n") + 1
    report.before_chars = len(old_text)

    new_text = _read(new_main)
    report.main_lines = new_text.count("\n") + 1
    report.main_chars = len(new_text)
    refs_dir = skill / "references"
    ref_texts = [_read(p) for p in sorted(refs_dir.rglob("*.md"))] if refs_dir.is_dir() else []
    report.ref_lines = sum(t.count("\n") + 1 for t in ref_texts)
    report.ref_chars = sum(len(t) for t in ref_texts)
    # 只有正文算体量：references 按需加载，把它们的量算进阈值只会逼着人删内容
    report.size_ok = (
        report.main_lines <= rules.limits.main_lines
        and report.main_chars <= rules.limits.main_chars
    )

    pool_texts = [new_text, *ref_texts]
    for spec in extra_pool:
        target = Path(spec).expanduser()
        if target.is_dir():
            pool_texts.extend(_read(p) for p in sorted(target.rglob("*.md")))
        elif target.exists():
            pool_texts.append(_read(target))
    pool = re.sub(r"\s+", "", "\n".join(pool_texts))
    for line in _lines(old_text):
        report.checked += 1
        windows = _windows(line)
        hits = [w for w in windows if w in pool]
        if not hits:
            report.missing.append(line[:120])
        elif len(hits) < len(windows):
            report.rewritten += 1
    return report
