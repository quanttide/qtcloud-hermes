"""整洁度：主干与 references 的归属、断章、吊指针。

INTENT:
  核心目标:    判 SKILL.md 与 references/ 之间是否整洁，输出**嫌疑清单**（不是判决）
  边界:        只读两份文本；不改、不搬、不删
  约束:        断章靠指代词命中判定，必然有假阳性——逐处读上下文再动手
  已知假设:    每份 reference 首行应是一级标题；主干用 `references/<file>.md` 指过去
  不确定性:    指代词表随语料演进（写在 skills.toml 的 refs.broken_markers）
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .rules import SkillsRules, load_rules

POINTER = re.compile(r"references/([\w\-.]+\.md)")
H1 = re.compile(r"^# \S")


@dataclass
class RefIssue:
    ref: str
    kind: str
    detail: str = ""

    def as_dict(self) -> dict:
        return {"ref": self.ref, "kind": self.kind, "detail": self.detail}


@dataclass
class RefReport:
    skill: str
    path: str
    refs: int = 0
    dangling: list[str] = None  # type: ignore[assignment]
    issues: list[RefIssue] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        self.dangling = list(self.dangling or [])
        self.issues = list(self.issues or [])

    @property
    def dirty(self) -> bool:
        return bool(self.issues or self.dangling)

    def as_dict(self) -> dict:
        return {
            "skill": self.skill,
            "path": self.path,
            "refs": self.refs,
            "dangling": self.dangling,
            "issues": [i.as_dict() for i in self.issues],
        }


def check_skill_refs(skill_dir: str | Path, rules: SkillsRules | None = None) -> RefReport:
    """检查一个技能：孤儿、无一级标题、疑似断章、空壳、主干吊指针。"""
    rules = rules or load_rules()
    base = Path(skill_dir)
    main_path = base / "SKILL.md"
    report = RefReport(skill=base.name, path=str(base))
    if not main_path.exists():
        report.issues.append(RefIssue(ref="SKILL.md", kind="缺 SKILL.md"))
        return report

    main = main_path.read_text(encoding="utf-8", errors="replace")
    refs = sorted((base / "references").rglob("*.md")) if (base / "references").is_dir() else []
    report.refs = len(refs)
    pointed = set(POINTER.findall(main))
    report.dangling = sorted(
        p for p in pointed if not (base / "references" / p).exists()
    )
    broken = re.compile("|".join(re.escape(w) for w in rules.broken_markers)) if rules.broken_markers else None

    for ref in refs:
        rel = str(ref.relative_to(base))
        text = ref.read_text(encoding="utf-8", errors="replace")
        first = next((line for line in text.splitlines() if line.strip()), "")
        if not H1.match(first):
            report.issues.append(RefIssue(rel, "无一级标题", first[:60]))
        if broken:
            hit = broken.search(text)
            if hit:
                report.issues.append(RefIssue(rel, "疑似断章", f"出现「{hit.group(0)}」"))
        if ref.name not in pointed:
            report.issues.append(RefIssue(rel, "孤儿（主干没指针）"))
        if len(text.strip()) <= rules.limits.shell_chars:
            report.issues.append(RefIssue(rel, "空壳", f"{len(text)} 字符"))
    return report
