"""同一判据一处：同题词在几个技能里各有一份。

INTENT:
  核心目标:    按规则表里的同题词扫全库，报「同一条判据在多处各存一份」
  边界:        只报重复位置与命中词，不判谁该是正本（那是人的决定）
  约束:        宁少不宁多——同题词写宽了会天天假阳性，报几次就没人看了
  已知假设:    判据可能写在 SKILL.md，也可能写在 references/，两处都扫
  不确定性:    「同一件事」的判定靠词面，语义级重复（换了说法）抓不到，需人工抽查补词
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .inventory import SkillRecord
from .rules import SkillsRules, load_rules


@dataclass
class DriftHit:
    skill: str
    path: str
    words: list[str] = field(default_factory=list)
    where: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"skill": self.skill, "path": self.path, "words": self.words, "where": self.where}


@dataclass
class DriftReport:
    topic: str
    hits: list[DriftHit] = field(default_factory=list)

    @property
    def duplicated(self) -> bool:
        return len(self.hits) >= 2

    def as_dict(self) -> dict:
        return {
            "topic": self.topic,
            "duplicated": self.duplicated,
            "hits": [h.as_dict() for h in self.hits],
        }


def _texts(skill_dir: Path, include_refs: bool) -> list[tuple[str, str]]:
    """(位置, 文本)：主干一份，references 各一份。"""
    out: list[tuple[str, str]] = []
    main = skill_dir / "SKILL.md"
    if main.exists():
        out.append(("SKILL.md", main.read_text(encoding="utf-8", errors="replace")))
    if include_refs:
        refs = skill_dir / "references"
        if refs.is_dir():
            for path in sorted(refs.rglob("*.md")):
                out.append((f"references/{path.name}", path.read_text(encoding="utf-8", errors="replace")))
    return out


def find_drift(records: list[SkillRecord], rules: SkillsRules | None = None,
               include_refs: bool = True) -> list[DriftReport]:
    """对每个同题词，列出讲了这件事的技能；≥2 个就是一处重复。"""
    rules = rules or load_rules()
    reports: list[DriftReport] = []
    for topic in rules.topics:
        if not topic.words:
            continue
        report = DriftReport(topic=topic.name)
        patterns = [(w, re.compile(re.escape(w))) for w in topic.words]
        for rec in records:
            skill_dir = Path(rec.path)
            words: list[str] = []
            where: list[str] = []
            for label, text in _texts(skill_dir, include_refs):
                for word, pattern in patterns:
                    if pattern.search(text):
                        if word not in words:
                            words.append(word)
                        if label not in where:
                            where.append(label)
            if topic.match == "all" and len(words) < len(topic.words):
                words, where = [], []
            if words:
                report.hits.append(DriftHit(skill=rec.name, path=rec.path,
                                            words=words, where=where))
        reports.append(report)
    return reports
