"""技能清点：体量、归属、使用史、违规。

INTENT:
  核心目标:    扫技能根目录，产出每个技能的 SkillRecord（体量 / 归属 / 使用史 / 违规清单）
  边界:        只读；不判断内容好坏，语义判据留给人与技能正文
  约束:        唯一成本口径是「触发时进上下文的只有 SKILL.md 正文」；references 总量只作信息项
  已知假设:    Hermes 技能 = 含 SKILL.md 的目录；软链技能是外部套件（os.walk 不跟软链，另扫）
  不确定性:    .usage.json / .bundled_manifest 是 Hermes 私有实现，字段变动在此同步
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from .rules import SkillsRules, load_rules

FRONTMATTER = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.DOTALL)
KEY = re.compile(r"^(name|description)\s*:\s*(.+?)\s*$")
AUX_DIRS = ("references", "scripts", "assets")


@dataclass
class SkillRecord:
    """一个技能目录的实测。"""

    path: str
    name: str
    ownership: str = "local"  # local | stock | link
    description: str = ""
    main_lines: int = 0
    main_chars: int = 0
    total_lines: int = 0
    total_chars: int = 0
    aux: dict[str, int] = field(default_factory=lambda: {k: 0 for k in AUX_DIRS})
    use_count: int = 0
    patch_count: int = 0
    state: str = "active"
    violations: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def clean(self) -> bool:
        return not self.violations

    def as_dict(self) -> dict:
        return {
            "path": self.path,
            "name": self.name,
            "ownership": self.ownership,
            "main_lines": self.main_lines,
            "main_chars": self.main_chars,
            "total_lines": self.total_lines,
            "total_chars": self.total_chars,
            "aux": self.aux,
            "use_count": self.use_count,
            "patch_count": self.patch_count,
            "state": self.state,
            "violations": self.violations,
            "notes": self.notes,
        }


def read_frontmatter(path: Path) -> dict:
    """取 frontmatter 的 name/description（不引 yaml 依赖，够用即可）。"""
    text = path.read_text(encoding="utf-8", errors="replace")
    m = FRONTMATTER.match(text)
    if not m:
        return {"_missing": True}
    found: dict = {}
    for line in m.group(1).splitlines():
        hit = KEY.match(line)
        if hit:
            found[hit.group(1)] = hit.group(2).strip().strip("\"'")
    return found


def _size(path: Path) -> tuple[int, int]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0, 0
    return text.count("\n") + 1, len(text)


def _skill_dirs(root: Path) -> list[Path]:
    """含 SKILL.md 的目录。基准 walk 不跟软链，软链技能在此单独补上。"""
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        if "SKILL.md" in filenames and not os.path.islink(dirpath):
            found.append(Path(dirpath))
        # 顶层与第二层的软链目录：os.walk 不下钻，只能自己判
        if dirpath == str(root) or Path(dirpath).parent == root:
            for name in list(dirnames):
                cand = Path(dirpath) / name
                if os.path.islink(cand) and (cand / "SKILL.md").exists():
                    found.append(cand)
                    dirnames.remove(name)
    return sorted(set(found))


def _manifest_and_usage(root: Path, rules: SkillsRules) -> tuple[set[str], dict]:
    manifest_path = root / rules.bundled_manifest
    stock: set[str] = set()
    if manifest_path.exists():
        for line in manifest_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if ":" in line:
                stock.add(line.split(":", 1)[0].strip())
    usage_path = root / rules.usage_file
    usage: dict = {}
    if usage_path.exists():
        try:
            usage = json.loads(usage_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            usage = {}
    return stock, usage


def _judge(rec: SkillRecord, fm: dict, rules: SkillsRules) -> None:
    lim = rules.limits
    if rec.main_lines > lim.main_lines:
        rec.violations.append(f"正文 {rec.main_lines} 行 > {lim.main_lines}")
    if rec.main_chars > lim.main_chars:
        rec.violations.append(f"正文 {rec.main_chars:,} 字符 > {lim.main_chars:,}")
    if rec.violations and rec.aux["references"] == 0:
        rec.violations.append("超标却没有 references/（未做渐进披露）")
    if fm.get("_missing") or not fm.get("name"):
        rec.violations.append("frontmatter 缺 name")
    desc = rec.description
    if not desc:
        rec.violations.append("frontmatter 缺 description")
    else:
        first = desc.split("。")[0]
        if len(first) > lim.description_first_sentence_chars and len(desc) > lim.description_max_chars:
            rec.violations.append(
                f"description 首句 {len(first)} 字符，触发条件不够前置"
            )
    if rec.total_lines > lim.total_lines_informational:
        rec.notes.append(
            f"整体 {rec.total_lines} 行 > {lim.total_lines_informational}（信息项，不计违规）"
        )


def measure(skill_dir: Path, rules: SkillsRules, usage: dict | None = None,
            stock: set[str] | None = None) -> SkillRecord:
    """量一个技能目录。"""
    main = skill_dir / "SKILL.md"
    fm = read_frontmatter(main)
    lines, chars = _size(main)
    name = fm.get("name") or skill_dir.name
    rec = SkillRecord(
        path=str(skill_dir),
        name=name,
        description=fm.get("description", ""),
        main_lines=lines,
        main_chars=chars,
        total_lines=lines,
        total_chars=chars,
    )
    for kind in AUX_DIRS:
        base = skill_dir / kind
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if path.is_file():
                ln, ch = _size(path)
                rec.aux[kind] += 1
                rec.total_lines += ln
                rec.total_chars += ch
    if os.path.islink(skill_dir):
        rec.ownership = "link"
    elif stock and name in stock:
        rec.ownership = "stock"
    entry = (usage or {}).get(name, {})
    rec.use_count = int(entry.get("use_count", 0) or 0)
    rec.patch_count = int(entry.get("patch_count", 0) or 0)
    rec.state = str(entry.get("state", "active") or "active")
    _judge(rec, fm, rules)
    return rec


def scan(roots: list[str] | None = None, rules: SkillsRules | None = None) -> list[SkillRecord]:
    """扫一个或多个根目录，返回全部技能记录（按正文字符降序）。"""
    rules = rules or load_rules()
    targets = [Path(r).expanduser() for r in (roots or rules.roots)]
    out: dict[str, SkillRecord] = {}
    for root in targets:
        if not root.is_dir():
            continue
        # 归属与使用史都从根目录自己的账本读；没账本时按 local 处理
        stock, usage = _manifest_and_usage(root, rules)
        for skill_dir in _skill_dirs(root):
            if str(skill_dir) in out:
                continue
            if (skill_dir / "SKILL.md").exists():
                out[str(skill_dir)] = measure(skill_dir, rules, usage, stock)
    return sorted(out.values(), key=lambda r: -r.main_chars)
