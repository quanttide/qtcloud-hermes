"""导出与命令行的端到端测试：用假 hermes 产出一个带密钥的会话。"""

from __future__ import annotations

import datetime as dt
import json
import stat
from pathlib import Path

import pytest

from qtcloud_hermes import catalog, cli, exporter, redact
from qtcloud_hermes.paths import RULES_PATH

FAKE_HERMES = '''#!/usr/bin/env python3
"""假 hermes：只为测试产出 md 与 jsonl，不碰真库。"""
import json
import pathlib
import sys

args = sys.argv[1:]
if args[:2] != ["sessions", "export"]:
    sys.exit(2)
fmt = args[args.index("--format") + 1]
session_id = args[args.index("--session-id") + 1]
target = pathlib.Path(args[-1])
secret = "sk-" + "feedface1a2b" * 3

if fmt == "md":
    target.mkdir(parents=True, exist_ok=True)
    header = f"---\\nsession_id: \\"{session_id}\\"\\nmessage_count: 1\\n---\\n\\n"
    (target / f"{session_id}-session.md").write_text(
        header + f"# {session_id}\\n\\n助手说：key={secret}\\n", encoding="utf-8"
    )
elif fmt == "jsonl":
    target.write_text(
        json.dumps({"id": session_id, "messages": [{"content": secret}]}, ensure_ascii=False)
        + "\\n",
        encoding="utf-8",
    )
else:
    sys.exit(2)
'''


@pytest.fixture()
def fake_hermes(tmp_path: Path) -> str:
    path = tmp_path / "fake-hermes"
    path.write_text(FAKE_HERMES, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path)


@pytest.fixture(scope="module")
def rules() -> list[redact.Rule]:
    return redact.load_rules(RULES_PATH)


@pytest.fixture()
def candidate() -> catalog.Candidate:
    return catalog.Candidate(
        id="20261021_145515_9737ba30",
        source="weixin",
        title="测试会话",
        chat_type="dm",
        started_at=dt.datetime(2026, 10, 21, 14, 55).timestamp(),
        message_count=3,
        archived=False,
    )


def test_导出两个文件并按口径命名(tmp_path, candidate, rules, fake_hermes):
    out = tmp_path / "archive"
    outcome = exporter.export_session(candidate, out, rules, hermes_bin=fake_hermes)

    assert outcome.md_file == "2026-10-21-20261021_145515_9737ba30.md"
    assert outcome.jsonl_file == "2026-10-21-20261021_145515_9737ba30.jsonl"
    md_text = (out / outcome.md_file).read_text(encoding="utf-8")
    assert "[REDACTED:api_key]" in md_text
    assert "sk-feedface1a2b" not in md_text
    assert "sk-feedface1a2b" not in (out / outcome.jsonl_file).read_text(encoding="utf-8")
    assert outcome.hits == {"api_key": 2}


def test_落盘产物复扫命中为零(tmp_path, candidate, rules, fake_hermes):
    out = tmp_path / "archive"
    exporter.export_session(candidate, out, rules, hermes_bin=fake_hermes)
    assert redact.scan_tree(out, rules) == []


def test_清单记录可覆盖且不重复累加(tmp_path, candidate, rules, fake_hermes):
    out = tmp_path / "archive"
    first = exporter.export_session(candidate, out, rules, hermes_bin=fake_hermes)
    exporter.record(out, candidate, first, rules_file=RULES_PATH, rule_count=len(rules))
    second = exporter.export_session(candidate, out, rules, hermes_bin=fake_hermes)
    manifest = exporter.record(out, candidate, second, rules_file=RULES_PATH, rule_count=len(rules))

    assert len(manifest["sessions"]) == 1
    entry = manifest["sessions"][0]
    assert entry["id"] == candidate.id
    assert entry["redaction"]["hits"] == {"api_key": 2}
    assert entry["md"]["bytes"] > 0
    assert json.loads((out / "manifest.json").read_text(encoding="utf-8"))["schema_version"] == 1


def test_脱敏不通过就不落盘(tmp_path, candidate, fake_hermes):
    # 规则替换出来的串又被自己命中 —— 模拟规则撞自己
    loop_rules = [redact.Rule(id="loop", description="", pattern=r"key=", replacement="key=")]
    out = tmp_path / "archive"
    with pytest.raises(redact.ResidualSecrets):
        exporter.export_session(candidate, out, loop_rules, hermes_bin=fake_hermes)
    assert not (out / f"{candidate.stem}.md").exists()


def test_文件头补归档信息(tmp_path, candidate, rules, fake_hermes):
    out = tmp_path / "archive"
    journal = "data/journal/hermes/2026-10-21.md"
    exporter.export_session(
        candidate, out, rules, hermes_bin=fake_hermes, journal=journal
    )
    md_text = (out / f"{candidate.stem}.md").read_text(encoding="utf-8")
    assert f'journal: "{journal}"' in md_text
    assert f'redaction: "{len(rules)} 条规则，命中 2"' in md_text


def test_导出的md头仍是一块frontmatter(tmp_path, candidate, rules, fake_hermes):
    out = tmp_path / "archive"
    exporter.export_session(candidate, out, rules, hermes_bin=fake_hermes)
    lines = (out / f"{candidate.stem}.md").read_text(encoding="utf-8").splitlines()
    assert lines[0] == "---"
    assert lines.count("---") >= 2
    assert any(line.startswith("redaction:") for line in lines[: lines.index("---", 1) + 1])


def test_命令行导出(monkeypatch, tmp_path, candidate, fake_hermes):
    out = tmp_path / "archive"
    monkeypatch.setattr(catalog, "list_candidates", lambda *a, **kw: [candidate])
    code = cli.main(
        ["export", "--session-id", candidate.id, "--out", str(out), "--hermes-bin", fake_hermes]
    )
    assert code == 0
    assert (out / "manifest.json").exists()


def test_命令行dry_run不写盘(monkeypatch, tmp_path, candidate):
    out = tmp_path / "archive"
    monkeypatch.setattr(catalog, "list_candidates", lambda *a, **kw: [candidate])
    assert cli.main(["export", "--dry-run", "--out", str(out)]) == 0
    assert not out.exists()


def test_命令行无候选返回1(monkeypatch, tmp_path):
    monkeypatch.setattr(catalog, "list_candidates", lambda *a, **kw: [])
    assert cli.main(["export", "--out", str(tmp_path / "archive")]) == 1


def test_check命令_干净目录退0_有密钥退1(tmp_path, rules):
    clean = tmp_path / "clean"
    clean.mkdir()
    (clean / "a.md").write_text("没有密钥\n", encoding="utf-8")
    assert cli.main(["check", str(clean), "--rules", str(RULES_PATH)]) == 0

    dirty = tmp_path / "dirty"
    dirty.mkdir()
    (dirty / "b.md").write_text("token: " + "Zx9" * 8 + "\n", encoding="utf-8")
    assert cli.main(["check", str(dirty), "--rules", str(RULES_PATH)]) == 1
