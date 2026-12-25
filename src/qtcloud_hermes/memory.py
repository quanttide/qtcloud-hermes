"""长期记忆的读侧接口。

INTENT:
  核心目标:    把归档仓与工作日志当长期记忆来查：列清单、全文检索、取单条原文
  边界:        只读；不导出、不脱敏、不写盘
  约束:        输出有稳定 JSON 契约（schema_version），供智能体解析；文本输出给人看
  已知假设:    归档目录的 manifest.json 是索引层；原文与日志都是纯文本
  不确定性:    检索目前是逐行字面量（全部关键词同行命中），不做向量与排序模型
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field
from pathlib import Path

from .paths import MANIFEST_NAME, SCHEMA_VERSION

# 检索作用域的展示顺序：提炼件在前，原文在后
SCOPE_ORDER = {"journal": 0, "archive": 1}


@dataclass(frozen=True)
class ArchiveEntry:
    """manifest 里的一条归档。"""

    id: str
    title: str | None
    source: str | None
    started_at: str | None
    message_count: int
    md_file: str
    md_bytes: int
    jsonl_file: str
    jsonl_bytes: int
    journal: str | None
    hits: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "id": self.id,
            "title": self.title,
            "source": self.source,
            "started_at": self.started_at,
            "message_count": self.message_count,
            "md": {"file": self.md_file, "bytes": self.md_bytes},
            "jsonl": {"file": self.jsonl_file, "bytes": self.jsonl_bytes},
            "journal": self.journal,
            "redaction_hits": self.hits,
        }


def list_archive(out_root: Path) -> list[ArchiveEntry]:
    """读 manifest，列出归档。没有 manifest 时退回按文件名识别。"""
    root = Path(out_root)
    manifest_path = root / MANIFEST_NAME
    entries: list[ArchiveEntry] = []
    if manifest_path.exists():
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        for item in data.get("sessions", []):
            entries.append(
                ArchiveEntry(
                    id=item["id"],
                    title=item.get("title"),
                    source=item.get("source"),
                    started_at=item.get("started_at"),
                    message_count=int(item.get("message_count") or 0),
                    md_file=(item.get("md") or {}).get("file", ""),
                    md_bytes=int((item.get("md") or {}).get("bytes") or 0),
                    jsonl_file=(item.get("jsonl") or {}).get("file", ""),
                    jsonl_bytes=int((item.get("jsonl") or {}).get("bytes") or 0),
                    journal=item.get("journal"),
                    hits=dict((item.get("redaction") or {}).get("hits") or {}),
                )
            )
        return entries
    # 手工归档的老件没有 manifest：按 <YYYY-MM-DD>-<会话id>.md 认出来
    for path in sorted(root.glob("*.md")):
        if path.name.startswith("README"):
            continue
        # 文件名口径 <YYYY-MM-DD>-<会话id>.md：前 10 位是日期，第 11 位是连接符
        stem = path.stem
        date_part, session_id = stem[:10], stem[11:]
        try:
            started_at = dt.date.fromisoformat(date_part).isoformat()
        except ValueError:
            started_at = None
        entries.append(
            ArchiveEntry(
                id=session_id or stem,
                title=None,
                source=None,
                started_at=started_at,
                message_count=0,
                md_file=path.name,
                md_bytes=path.stat().st_size,
                jsonl_file="",
                jsonl_bytes=0,
                journal=None,
            )
        )
    return entries


@dataclass(frozen=True)
class LineHit:
    line: int
    text: str

    def as_dict(self) -> dict:
        return {"line": self.line, "text": self.text}


@dataclass(frozen=True)
class FileHits:
    scope: str
    path: str
    matches: list[LineHit]
    journal: str | None = None

    def as_dict(self) -> dict:
        return {
            "scope": self.scope,
            "path": self.path,
            "journal": self.journal,
            "matches": [hit.as_dict() for hit in self.matches],
        }


def _search_file(
    path: Path, terms: list[str], scope: str, *, per_file: int, journal: str | None = None
) -> FileHits | None:
    matches: list[LineHit] = []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for number, line in enumerate(text.splitlines(), start=1):
        if all(term in line for term in terms):
            matches.append(LineHit(line=number, text=line.strip()[:400]))
            if len(matches) >= per_file:
                break
    if not matches:
        return None
    return FileHits(scope=scope, path=str(path), matches=matches, journal=journal)


def find(
    terms: list[str],
    *,
    archive_root: Path | None,
    journal_root: Path | None,
    per_file: int = 5,
    max_files: int = 20,
) -> dict:
    """在长期记忆里按关键词检索。全部关键词出现在同一行才算命中。"""
    if not terms:
        raise ValueError("检索至少要给一个关键词")
    entries = list_archive(archive_root) if archive_root else []
    journal_by_md = {entry.md_file: entry.journal for entry in entries if entry.md_file}

    results: list[FileHits] = []
    scanned: list[str] = []
    if journal_root and Path(journal_root).exists():
        for path in sorted(Path(journal_root).rglob("*.md")):
            scanned.append(str(path))
            hit = _search_file(path, terms, "journal", per_file=per_file)
            if hit:
                results.append(hit)
    if archive_root and Path(archive_root).exists():
        for path in sorted(Path(archive_root).glob("*.md")):
            if path.name.startswith("README"):
                continue  # 归档目录的说明文件不是记忆
            scanned.append(str(path))
            hit = _search_file(
                path, terms, "archive", per_file=per_file, journal=journal_by_md.get(path.name)
            )
            if hit:
                results.append(hit)

    results.sort(key=lambda item: (SCOPE_ORDER.get(item.scope, 9), item.path))
    return {
        "schema_version": SCHEMA_VERSION,
        "query": " ".join(terms),
        "terms": terms,
        "scanned_files": len(scanned),
        "results": [item.as_dict() for item in results[:max_files]],
    }


def resolve_entry(archive_id: str, out_root: Path) -> ArchiveEntry | None:
    """按会话 id 或唯一前缀找一条归档。"""
    entries = list_archive(out_root)
    exact = [entry for entry in entries if entry.id == archive_id]
    if exact:
        return exact[0]
    prefixed = [entry for entry in entries if entry.id.startswith(archive_id)]
    if len(prefixed) == 1:
        return prefixed[0]
    return None


def frontmatter_head(md_text: str, *, max_lines: int = 20) -> str:
    """取文件头（hermes 的 YAML frontmatter + 标题行），当读摘要用。"""
    lines = md_text.splitlines()
    if lines and lines[0].strip() == "---":
        for index in range(1, len(lines)):
            if lines[index].strip() == "---":
                return "\n".join(lines[: index + 1 + 2])
    return "\n".join(lines[:max_lines])
