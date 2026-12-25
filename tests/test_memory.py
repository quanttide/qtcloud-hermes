"""长期记忆读侧接口的测试：列清单、检索、取单条。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from qtcloud_hermes import cli, memory

MANIFEST = {
    "schema_version": 1,
    "sessions": [
        {
            "id": "20261021_145515_9737ba30",
            "title": "归档与脱敏",
            "source": "weixin",
            "started_at": "2026-10-21T14:55:15+08:00",
            "message_count": 332,
            "journal": "data/journal/hermes/2026-10-21.md",
            "md": {"file": "2026-10-21-20261021_145515_9737ba30.md", "bytes": 670484},
            "jsonl": {"file": "2026-10-21-20261021_145515_9737ba30.jsonl", "bytes": 1316847},
            "redaction": {"rule_count": 8, "hits": {"api_key": 2}},
        }
    ],
}


@pytest.fixture()
def archive(tmp_path: Path) -> Path:
    root = tmp_path / "sessions"
    root.mkdir()
    (root / "manifest.json").write_text(json.dumps(MANIFEST, ensure_ascii=False), encoding="utf-8")
    (root / MANIFEST["sessions"][0]["md"]["file"]).write_text(
        "---\nsession_id: \"20261021_145515_9737ba30\"\ntitle: \"归档与脱敏\"\n---\n\n"
        "# 归档与脱敏\n\n规则引擎只改规则表。\n假阳性先查再改规则。\n",
        encoding="utf-8",
    )
    return root


@pytest.fixture()
def journals(tmp_path: Path) -> Path:
    root = tmp_path / "journal"
    root.mkdir()
    (root / "2026-10-21.md").write_text(
        "# 工作日志\n\n脱敏只拦技术密钥。\n归档顺序：先推再删。\n", encoding="utf-8"
    )
    return root


def test_读清单给出归档条目(archive: Path):
    entries = memory.list_archive(archive)
    assert len(entries) == 1
    entry = entries[0]
    assert entry.id == "20261021_145515_9737ba30"
    assert entry.journal == "data/journal/hermes/2026-10-21.md"
    assert entry.hits == {"api_key": 2}
    assert entry.md_bytes == 670484


def test_没有manifest时按文件名认出老归档(tmp_path: Path):
    root = tmp_path / "old"
    root.mkdir()
    (root / "2026-10-21-20261021_145515.md").write_text("正文\n", encoding="utf-8")
    entries = memory.list_archive(root)
    assert [entry.id for entry in entries] == ["20261021_145515"]
    assert entries[0].started_at == "2026-10-21"


def test_检索同时覆盖日志与原文(archive: Path, journals: Path):
    outcome = memory.find(["脱敏"], archive_root=archive, journal_root=journals)
    scopes = [item["scope"] for item in outcome["results"]]
    assert scopes == ["journal", "archive"]
    assert outcome["scanned_files"] == 2


def test_检索是全部关键词同行(archive: Path, journals: Path):
    assert memory.find(["假阳性", "改规则"], archive_root=archive, journal_root=None)["results"]
    assert memory.find(["假阳性", "不存在的词"], archive_root=archive, journal_root=None)[
        "results"
    ] == []


def test_检索结果带日志指针(archive: Path):
    outcome = memory.find(["规则引擎"], archive_root=archive, journal_root=None)
    assert outcome["results"][0]["journal"] == "data/journal/hermes/2026-10-21.md"


def test_返回结构有schema版本(archive: Path):
    outcome = memory.find(["脱敏"], archive_root=archive, journal_root=None)
    assert outcome["schema_version"] == 1
    assert outcome["terms"] == ["脱敏"]


def test_按前缀取归档(archive: Path):
    assert memory.resolve_entry("20261021", archive).id == "20261021_145515_9737ba30"
    assert memory.resolve_entry("不存在", archive) is None


def test_命令行sessions(archive: Path, capsys):
    code = cli.main(["sessions", "--out", str(archive)])
    assert code == 0
    assert "20261021_145515_9737ba30" in capsys.readouterr().out


def test_命令行sessions_json(archive: Path, capsys):
    assert cli.main(["sessions", "--out", str(archive), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    assert payload["sessions"][0]["redaction_hits"] == {"api_key": 2}


def test_命令行find_没命中退3(archive: Path, capsys):
    assert cli.main(["find", "肯定没有这个词", "--out", str(archive), "--scope", "archive"]) == 3


def test_命令行find_json(archive: Path, capsys):
    assert cli.main(["find", "脱敏", "--out", str(archive), "--scope", "archive", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["results"][0]["matches"][0]["line"] > 0


def test_命令行show_默认给文件头(archive: Path, capsys):
    assert cli.main(["show", "20261021", "--out", str(archive)]) == 0
    out = capsys.readouterr().out
    assert "session_id" in out
    assert "--raw" in out


def test_命令行show_raw给全文(archive: Path, capsys):
    assert cli.main(["show", "20261021", "--out", str(archive), "--raw"]) == 0
    assert "规则引擎只改规则表" in capsys.readouterr().out


def test_命令行show_找不到退3(archive: Path):
    assert cli.main(["show", "99999999", "--out", str(archive)]) == 3
