"""技能治理规则表（data/rules/skills.toml）。

INTENT:
  核心目标:    把阈值、扫描根、归属来源、同题词读成 SkillsRules
  边界:        只解析 TOML，不扫目录、不判违规
  约束:        缺项一律按缺省值工作；表里写了的优先于代码缺省
  已知假设:    装载目录与 secrets.toml 同一套（QTCLOUD_HERMES_DATA > 检出 data/ > 包内 data/）
  不确定性:    同题词清单会随发现累积，属数据演进
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from ..paths import DATA_DIR

RULES_NAME = "skills.toml"


@dataclass(frozen=True)
class Limits:
    main_lines: int = 200
    main_chars: int = 10_000
    description_first_sentence_chars: int = 30
    description_max_chars: int = 80
    total_lines_informational: int = 500
    shell_chars: int = 40


@dataclass(frozen=True)
class DriftTopic:
    """一条同题词。

    match="any"（缺省）：任一 word 命中即算这个技能讲了这件事——适合独特术语；
    match="all"：所有 word 同时出现才算——适合「分层提交 + CHANGELOG」这类宽词组合，
    否则词一宽就几十个技能全命中，报几次就没人看了。
    """

    name: str
    words: tuple[str, ...]
    match: str = "any"


@dataclass(frozen=True)
class SkillsRules:
    limits: Limits = field(default_factory=Limits)
    roots: tuple[str, ...] = ("~/.hermes/skills",)
    broken_markers: tuple[str, ...] = ("上表", "上述", "如上", "见上文", "下节", "前文", "同下")
    topics: tuple[DriftTopic, ...] = ()
    bundled_manifest: str = ".bundled_manifest"
    usage_file: str = ".usage.json"


def _expand_all(items: list[str]) -> tuple[str, ...]:
    return tuple(str(Path(item).expanduser()) for item in items)


def load_rules(path: Path | None = None) -> SkillsRules:
    """读规则表；文件不在时返回缺省（判据仍成立，只是阈值走缺省值）。"""
    target = Path(path) if path else DATA_DIR / "rules" / RULES_NAME
    if not target.exists():
        return SkillsRules()
    data = tomllib.loads(target.read_text(encoding="utf-8"))
    limits_raw = data.get("limits", {})
    limits = Limits(
        main_lines=int(limits_raw.get("main_lines", Limits.main_lines)),
        main_chars=int(limits_raw.get("main_chars", Limits.main_chars)),
        description_first_sentence_chars=int(
            limits_raw.get("description_first_sentence_chars", 30)
        ),
        description_max_chars=int(limits_raw.get("description_max_chars", 80)),
        total_lines_informational=int(limits_raw.get("total_lines_informational", 500)),
        shell_chars=int(limits_raw.get("shell_chars", 40)),
    )
    roots_raw = data.get("roots", {})
    roots: list[str] = []
    if roots_raw.get("hermes_skills"):
        roots.append(str(Path(roots_raw["hermes_skills"]).expanduser()))
    if roots_raw.get("profiles"):
        roots.append(str(Path(roots_raw["profiles"]).expanduser()))
    roots.extend(_expand_all(list(roots_raw.get("repo_globs", []))))
    ownership = data.get("ownership", {})
    topics = tuple(
        DriftTopic(
            name=str(t.get("name", "")),
            words=tuple(str(w) for w in t.get("words", [])),
            match=str(t.get("match", "any")),
        )
        for t in data.get("drift", {}).get("topic", [])
    )
    return SkillsRules(
        limits=limits,
        roots=tuple(roots) if roots else SkillsRules.roots,
        broken_markers=tuple(data.get("refs", {}).get("broken_markers", SkillsRules.broken_markers)),
        topics=topics,
        bundled_manifest=str(ownership.get("bundled_manifest", ".bundled_manifest")),
        usage_file=str(ownership.get("usage_file", ".usage.json")),
    )
