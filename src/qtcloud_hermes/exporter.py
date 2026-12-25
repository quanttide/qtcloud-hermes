"""导出与落盘。

INTENT:
  核心目标:    把候选会话经 hermes CLI 导出（md + jsonl），过规则引擎，落规定目录并记清单
  边界:        只做导出与落盘；挑选在 catalog，脱敏规则在 redact，命令行在 cli
  约束:        导出先到临时目录，脱敏复扫通过才写进归档目录——未脱敏的原文不落地
  已知假设:    hermes 在 PATH 上，支持 sessions export --format md/jsonl
  不确定性:    hermes 导出的文件名与格式由上游决定，这里只认 <id>-session.md 与显式 jsonl 路径
"""

from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from . import redact
from .catalog import Candidate
from .paths import HERMES_HOME, JSONL_SUFFIX, MANIFEST_NAME, MD_SUFFIX, SCHEMA_VERSION


@dataclass(frozen=True)
class Outcome:
    """一个会话的导出结果。"""

    session_id: str
    md_file: str
    md_bytes: int
    jsonl_file: str
    jsonl_bytes: int
    hits: dict[str, int] = field(default_factory=dict)
    journal: str | None = None

    @property
    def hit_total(self) -> int:
        return sum(self.hits.values())


def annotate(md_text: str, *, journal: str | None, rule_count: int, hit_total: int) -> str:
    """在 hermes 导出的 md 头（YAML frontmatter）里补归档信息。

    归档口径要求文件头记「对应日志路径」与「脱敏口径」——hermes 的导出头只有会话本身的事实，
    这两项由本工具补进去。
    """
    if not md_text.startswith("---\n"):
        return md_text
    end = md_text.find("\n---\n", 3)
    if end == -1:
        return md_text
    extra = []
    if journal:
        extra.append(f'journal: "{journal}"')
    extra.append(f'redaction: "{rule_count} 条规则，命中 {hit_total}"')
    return md_text[:end] + "\n" + "\n".join(extra) + md_text[end:]


def _run_export(hermes_bin: str, args: list[str]) -> None:
    env = os.environ.copy()
    env["HERMES_HOME"] = str(HERMES_HOME)
    completed = subprocess.run(
        [hermes_bin, "sessions", "export", *args],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"hermes sessions export 失败（{completed.returncode}）：{completed.stderr.strip()}"
        )


def _stage(candidate: Candidate, stage_dir: Path, hermes_bin: str) -> tuple[Path, Path]:
    """导出到临时目录，返回（md, jsonl）路径。"""
    md_dir = stage_dir / "md"
    md_dir.mkdir(parents=True, exist_ok=True)
    _run_export(hermes_bin, ["--format", "md", "--yes", "--session-id", candidate.id, str(md_dir)])
    jsonl_path = stage_dir / "rows.jsonl"
    _run_export(
        hermes_bin,
        ["--format", "jsonl", "--yes", "--session-id", candidate.id, str(jsonl_path)],
    )

    expected = md_dir / f"{candidate.id}-session.md"
    if expected.exists():
        md_path = expected
    else:
        found = sorted(md_dir.glob("*-session.md")) or sorted(md_dir.glob("*.md"))
        if not found:
            raise RuntimeError(f"hermes 未产出 {candidate.id} 的 md 导出")
        md_path = found[0]
    if not jsonl_path.exists() or jsonl_path.stat().st_size == 0:
        raise RuntimeError(f"hermes 未产出 {candidate.id} 的 jsonl 导出")
    return md_path, jsonl_path


def _apply(text: str, rules: list[redact.Rule], path: str) -> tuple[str, list[redact.Hit]]:
    redacted, hits = redact.redact_text(text, rules, path=path)
    residual = redact.scan_text(redacted, rules, path=path)
    if residual:
        raise redact.ResidualSecrets(residual)
    return redacted, hits


def export_session(
    candidate: Candidate,
    out_root: Path,
    rules: list[redact.Rule],
    *,
    hermes_bin: str = "hermes",
    journal: str | None = None,
) -> Outcome:
    """导出单个会话并落盘，返回结果（含各规则命中数）。"""
    target = Path(out_root)
    target.mkdir(parents=True, exist_ok=True)
    stem = candidate.stem
    md_out = target / f"{stem}{MD_SUFFIX}"
    jsonl_out = target / f"{stem}{JSONL_SUFFIX}"

    with tempfile.TemporaryDirectory(prefix="qtcloud-hermes-") as tmp:
        md_src, jsonl_src = _stage(candidate, Path(tmp), hermes_bin)
        md_raw = md_src.read_text(encoding="utf-8")
        jsonl_raw = jsonl_src.read_text(encoding="utf-8")

    md_text, md_hits = _apply(md_raw, rules, md_out.name)
    jsonl_text, jsonl_hits = _apply(jsonl_raw, rules, jsonl_out.name)

    hits: dict[str, int] = {}
    for hit in [*md_hits, *jsonl_hits]:
        hits[hit.rule_id] = hits.get(hit.rule_id, 0) + 1
    md_text = annotate(
        md_text,
        journal=journal,
        rule_count=len(rules),
        hit_total=sum(hits.values()),
    )

    md_out.write_text(md_text, encoding="utf-8")
    jsonl_out.write_text(jsonl_text, encoding="utf-8")

    return Outcome(
        session_id=candidate.id,
        md_file=md_out.name,
        md_bytes=md_out.stat().st_size,
        jsonl_file=jsonl_out.name,
        jsonl_bytes=jsonl_out.stat().st_size,
        hits=hits,
        journal=journal,
    )


def _iso(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")


def load_manifest(out_root: Path) -> dict:
    path = Path(out_root) / MANIFEST_NAME
    if not path.exists():
        return {"schema_version": SCHEMA_VERSION, "sessions": []}
    return json.loads(path.read_text(encoding="utf-8"))


def record(
    out_root: Path,
    candidate: Candidate,
    outcome: Outcome,
    *,
    rules_file: Path,
    rule_count: int,
) -> dict:
    """把一次导出写进清单：同 id 覆盖，其余保留。"""
    manifest = load_manifest(out_root)
    entries = [item for item in manifest.get("sessions", []) if item.get("id") != candidate.id]
    entries.append(
        {
            "id": candidate.id,
            "title": candidate.title,
            "source": candidate.source,
            "chat_type": candidate.chat_type,
            "started_at": _iso(candidate.started_at),
            "message_count": candidate.message_count,
            "journal": outcome.journal,
            "md": {"file": outcome.md_file, "bytes": outcome.md_bytes},
            "jsonl": {"file": outcome.jsonl_file, "bytes": outcome.jsonl_bytes},
            "redaction": {"rule_count": rule_count, "hits": outcome.hits},
            "exported_at": _iso(dt.datetime.now().timestamp()),
        }
    )
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": _iso(dt.datetime.now().timestamp()),
        "output_root": str(Path(out_root)),
        "rules": {"file": str(rules_file), "count": rule_count},
        "sessions": sorted(entries, key=lambda item: item["started_at"]),
    }
    (Path(out_root) / MANIFEST_NAME).write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest
