"""候选挑选测试：日期窗口、来源、已归档与 id 前缀。"""

from __future__ import annotations

import datetime as dt
import sqlite3
from pathlib import Path

import pytest

from qtcloud_hermes import catalog, config, paths

SCHEMA = """
CREATE TABLE sessions (
    id TEXT PRIMARY KEY, source TEXT, title TEXT, chat_type TEXT,
    started_at REAL, last_activity_at REAL, message_count INTEGER,
    hidden INTEGER DEFAULT 0, archived INTEGER DEFAULT 0
);
"""


@pytest.fixture()
def db(tmp_path: Path) -> Path:
    path = tmp_path / "state.db"
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    day = dt.date(2026, 10, 21)
    noon = dt.datetime.combine(day, dt.time(12), tzinfo=dt.UTC).timestamp()
    yesterday = noon - 86400
    conn.executemany(
        "INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?)",
        [
            ("20261021_120000_aaaaaa", "weixin", "今天的会话", "dm", noon, noon + 60, 12, 0, 0),
            ("20261021_130000_bbbbbb", "feishu", "已归档的", "dm", noon, noon + 120, 5, 0, 1),
            ("20261020_120000_cccccc", "weixin", "昨天的", "dm", yesterday, yesterday + 60, 8, 0, 0),
        ],
    )
    conn.commit()
    conn.close()
    return path


def test_按日期窗口只取当天(db: Path):
    found = catalog.list_candidates(dt.date(2026, 10, 21), db_path=db)
    assert [cand.id for cand in found] == ["20261021_120000_aaaaaa"]


def test_默认排除已归档(db: Path):
    found = catalog.list_candidates(dt.date(2026, 10, 21), db_path=db)
    assert "20261021_130000_bbbbbb" not in [cand.id for cand in found]
    with_archived = catalog.list_candidates(
        dt.date(2026, 10, 21), include_archived=True, db_path=db
    )
    assert "20261021_130000_bbbbbb" in [cand.id for cand in with_archived]


def test_按来源过滤(db: Path):
    found = catalog.list_candidates(dt.date(2026, 10, 20), source="feishu", db_path=db)
    assert found == []


def test_按id前缀取会话(db: Path):
    found = catalog.list_candidates(None, session_ids=["20261020"], db_path=db)
    assert [cand.id for cand in found] == ["20261020_120000_cccccc"]


def test_装载目录优先取仓库检出(tmp_path: Path):
    checkout = tmp_path / "checkout"
    packaged = tmp_path / "packaged"
    checkout.mkdir()
    packaged.mkdir()
    (checkout / "config.toml").write_text("", encoding="utf-8")
    (packaged / "config.toml").write_text("", encoding="utf-8")
    assert paths.data_dir_from(None, checkout, packaged) == checkout


def test_装成命令后取随包副本(tmp_path: Path):
    checkout = tmp_path / "checkout"
    packaged = tmp_path / "packaged"
    checkout.mkdir()
    packaged.mkdir()
    (packaged / "config.toml").write_text("", encoding="utf-8")
    assert paths.data_dir_from(None, checkout, packaged) == packaged


def test_环境变量优先于两者(tmp_path: Path):
    override = tmp_path / "override"
    override.mkdir()
    assert paths.data_dir_from(str(override), tmp_path, tmp_path) == override


def test_两处都没有就报错说清怎么办(tmp_path: Path):
    with pytest.raises(SystemExit) as exc:
        paths.data_dir_from(None, tmp_path / "a", tmp_path / "b")
    assert "QTCLOUD_HERMES_DATA" in str(exc.value)


def test_仓库里的装载资产齐备():
    """仓库自身必须带 config.toml 与规则表，否则装出来的包也是残的。"""
    assert paths.CONFIG_PATH.exists()
    assert paths.RULES_PATH.exists()


def test_配置路径优先级(tmp_path: Path):
    data_config = tmp_path / "data.toml"
    user_config = tmp_path / "user.toml"
    override = tmp_path / "override.toml"
    assert paths.config_path_from(None, data_config, user_config) == data_config
    user_config.write_text("", encoding="utf-8")
    assert paths.config_path_from(None, data_config, user_config) == user_config
    assert paths.config_path_from(str(override), data_config, user_config) == override


def test_配置里的相对路径按装载根解析(tmp_path: Path):
    config_file = tmp_path / "config.toml"
    config_file.write_text('[rules]\nfile = "data/rules/secrets.toml"\n', encoding="utf-8")
    loaded = config.load_config(config_file)
    assert loaded.rules_file == paths.DATA_ROOT / "data/rules/secrets.toml"


def test_没有配置文件时用缺省规则表(tmp_path: Path):
    loaded = config.load_config(tmp_path / "不存在.toml")
    assert loaded.rules_file == paths.RULES_PATH
    assert loaded.output_root is None


def test_落点优先级_命令行压环境变量(tmp_path: Path, monkeypatch):
    monkeypatch.setenv(config.OUT_ENV, str(tmp_path / "env"))
    assert config.resolve_output_root(str(tmp_path / "cli"), config.Config()) == tmp_path / "cli"
    assert config.resolve_output_root(None, config.Config()) == tmp_path / "env"


def test_三处都没有落点就报错(tmp_path: Path, monkeypatch):
    monkeypatch.delenv(config.OUT_ENV, raising=False)
    with pytest.raises(SystemExit) as exc:
        config.resolve_output_root(None, config.Config())
    assert config.OUT_ENV in str(exc.value)


def test_文件名主干含本地日期():
    cand = catalog.Candidate(
        id="20261021_145515_9737ba30",
        source="weixin",
        title="t",
        chat_type="dm",
        started_at=dt.datetime(2026, 10, 21, 14, 55).timestamp(),
        message_count=332,
        archived=False,
    )
    assert cand.stem == "2026-10-21-20261021_145515_9737ba30"
