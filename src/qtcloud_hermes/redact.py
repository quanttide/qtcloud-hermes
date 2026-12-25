"""密钥脱敏规则引擎。

INTENT:
  核心目标:    读规则表 -> 扫描文本 -> 替换密钥 -> 报出命中（规则是数据，引擎是代码）
  边界:        只处理文本内容；不判断该不该导出、不落盘到归档目录
  约束:        代码里不写死任何密钥形态；命中报告不出现密钥原文（只给字符数）
  已知假设:    规则表是 TOML 的 [[rule]] 数组；pattern 是 Python 正则
  不确定性:    正则的边界写法要随真实误报演进，改规则不改引擎
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

REDACT_PREFIX = "[REDACTED:"


@dataclass(frozen=True)
class Rule:
    """一条脱敏规则。"""

    id: str
    description: str
    pattern: str
    replacement: str
    skip_inline_code: bool = False
    benign_if: str = ""


@dataclass(frozen=True)
class Hit:
    """一次命中。刻意只记字符数，不记密钥原文。"""

    rule_id: str
    path: str
    line: int
    chars: int


class ResidualSecrets(RuntimeError):
    """替换后仍能被规则命中——产物不可归档。"""

    def __init__(self, hits: list[Hit]) -> None:
        super().__init__(f"脱敏后仍有 {len(hits)} 处命中")
        self.hits = hits


def load_rules(path: Path) -> list[Rule]:
    """读规则表。缺字段、正则编译不过，都在这里就报错，不留到扫描时。"""
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    rules: list[Rule] = []
    for index, item in enumerate(data.get("rule", []), start=1):
        try:
            rule = Rule(
                id=item["id"],
                description=item.get("description", ""),
                pattern=item["pattern"],
                replacement=item.get("replacement", f"{REDACT_PREFIX}{item['id']}]"),
                skip_inline_code=bool(item.get("skip_inline_code", False)),
                benign_if=item.get("benign_if", ""),
            )
        except KeyError as exc:
            raise ValueError(f"{path} 第 {index} 条规则缺字段：{exc}") from exc
        try:
            re.compile(rule.pattern)
        except re.error as exc:
            raise ValueError(f"{path} 第 {index} 条规则（{rule.id}）正则有误：{exc}") from exc
        rules.append(rule)
    if not rules:
        raise ValueError(f"{path} 里没有规则，脱敏等于没做")
    return rules


def _line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _in_inline_code(text: str, offset: int) -> bool:
    """命中处是否落在行内代码里（单反引号包住）。

    讨论密钥形态的文字爱把示例串放进反引号，那不是密钥。围栏代码块（``` 起头）不算——
    环境变量 dump、配置文件片段都在围栏里，那里必须照抓。
    """
    line_start = text.rfind("\n", 0, offset) + 1
    line_end = text.find("\n", offset)
    line = text[line_start : line_end if line_end != -1 else len(text)]
    if line.lstrip().startswith("```"):
        return False
    return line.count("`", 0, offset - line_start) % 2 == 1


def _is_benign(rule: Rule, matched: str) -> bool:
    """命中串是否良性（比如「全小写加连字符」的英文词，不是密钥）。"""
    if not rule.benign_if:
        return False
    return re.search(rule.benign_if, matched) is not None


def _skip(rule: Rule, text: str, match: re.Match[str]) -> bool:
    if rule.skip_inline_code and _in_inline_code(text, match.start()):
        return True
    return _is_benign(rule, match.group(0))


def _matches(text: str, rules: list[Rule], path: str, *, replacement: bool) -> tuple[str, list[Hit]]:
    """按顺序套规则；replacement=True 时同时替换（后一条规则看到的是前一条替换后的文本）。"""
    hits: list[Hit] = []
    for rule in rules:
        regex = re.compile(rule.pattern)
        if not replacement:
            for match in regex.finditer(text):
                if _skip(rule, text, match):
                    continue
                hits.append(
                    Hit(
                        rule_id=rule.id,
                        path=path,
                        line=_line_of(text, match.start()),
                        chars=len(match.group(0)),
                    )
                )
            continue
        pieces: list[str] = []
        cursor = 0
        for match in regex.finditer(text):
            pieces.append(text[cursor : match.start()])
            if _skip(rule, text, match):
                pieces.append(match.group(0))
            else:
                pieces.append(match.expand(rule.replacement))
                hits.append(
                    Hit(
                        rule_id=rule.id,
                        path=path,
                        line=_line_of(text, match.start()),
                        chars=len(match.group(0)),
                    )
                )
            cursor = match.end()
        pieces.append(text[cursor:])
        text = "".join(pieces)
    hits.sort(key=lambda hit: (hit.line, hit.rule_id))
    return text, hits


def redact_text(text: str, rules: list[Rule], *, path: str = "") -> tuple[str, list[Hit]]:
    """替换密钥，返回（新文本, 命中）。"""
    return _matches(text, rules, path, replacement=True)


def scan_text(text: str, rules: list[Rule], *, path: str = "") -> list[Hit]:
    """只扫不换。"""
    _, hits = _matches(text, rules, path, replacement=False)
    return hits


def scan_file(path: Path, rules: list[Rule]) -> list[Hit]:
    return scan_text(Path(path).read_text(encoding="utf-8", errors="replace"), rules, path=str(path))


def redact_file(path: Path, rules: list[Rule]) -> list[Hit]:
    """就地脱敏一个文本文件，返回命中。"""
    source = Path(path)
    text = source.read_text(encoding="utf-8")
    redacted, hits = redact_text(text, rules, path=str(source))
    residual = scan_text(redacted, rules, path=str(source))
    if residual:
        raise ResidualSecrets(residual)
    if redacted != text:
        source.write_text(redacted, encoding="utf-8")
    return hits


def scan_tree(root: Path, rules: list[Rule], *, pattern: str = "*") -> list[Hit]:
    """递归扫目录下的文件（跳过隐藏文件与非普通文件）。"""
    base = Path(root)
    if base.is_file():
        return scan_file(base, rules)
    hits: list[Hit] = []
    for path in sorted(base.rglob(pattern)):
        if not path.is_file() or path.name.startswith("."):
            continue
        hits.extend(scan_file(path, rules))
    return hits
