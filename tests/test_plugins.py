"""plugins/ 下 Hermes 插件的测试：配置解析、判断卡闸门与细节判据。"""

from __future__ import annotations

import importlib.util
import json
from datetime import date
from pathlib import Path

import pytest

PLUGINS = Path(__file__).resolve().parents[1] / "plugins"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(
        f"plugin_{name.replace('-', '_')}", PLUGINS / name / "__init__.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def context_plugin(monkeypatch):
    monkeypatch.delenv("QTPROFILE_CONTEXT_ARCHIVE_DIR", raising=False)
    monkeypatch.delenv("QTCLOUD_HERMES_CONFIG", raising=False)
    return _load("qtprofile-context")


@pytest.fixture()
def report_plugin():
    return _load("qtfounder-report")


def _archive(tmp_path: Path) -> Path:
    root = tmp_path / "sessions"
    root.mkdir()
    (root / "manifest.json").write_text(
        json.dumps(
            {
                "sessions": [
                    {"id": "20261021_145515_9737ba30", "started_at": "2026-10-21T14:55:15+08:00"}
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return root


def _write_config(path: Path, root: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'[output]\nroot = "{root}"\n', encoding="utf-8")


def test_archive_dir_from_qtcloud_config(tmp_path, context_plugin, monkeypatch):
    archive = _archive(tmp_path)
    config = tmp_path / "custom.toml"
    _write_config(config, archive)
    monkeypatch.setenv("QTCLOUD_HERMES_CONFIG", str(config))
    assert context_plugin.archive_dir() == archive
    block = context_plugin.memory_block()
    assert "20261021_145515_9737ba30" in block
    assert str(archive) in block


def test_archive_dir_from_user_config(tmp_path, context_plugin, monkeypatch):
    archive = _archive(tmp_path)
    xdg = tmp_path / "xdg"
    _write_config(xdg / "qtcloud-hermes" / "config.toml", archive)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))
    assert context_plugin.archive_dir() == archive


def test_archive_dir_env_override(tmp_path, context_plugin, monkeypatch):
    archive = _archive(tmp_path)
    monkeypatch.setenv("QTPROFILE_CONTEXT_ARCHIVE_DIR", str(archive))
    assert context_plugin.archive_dir() == archive


def test_archive_dir_missing_config_returns_none(tmp_path, context_plugin, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "empty"))
    assert context_plugin.archive_dir() is None
    assert context_plugin.memory_block() == ""


def test_judgment_card_gate(context_plugin):
    blocked = context_plugin.on_pre_tool_call(tool_name="write_file", args={}, session_id="s1")
    assert blocked and blocked["action"] == "block"
    context_plugin.on_post_llm_call(
        assistant_response="角色：维护者；输入：仓；输出：提交；约束：不写绝对路径。",
        session_id="s1",
    )
    assert context_plugin.on_pre_tool_call(tool_name="write_file", args={}, session_id="s1") is None
    assert context_plugin.on_pre_tool_call(
        tool_name="terminal", args={"command": "git status"}, session_id="s2"
    ) is None
    mutating = context_plugin.on_pre_tool_call(
        tool_name="terminal", args={"command": "rm -rf build"}, session_id="s2"
    )
    assert mutating and mutating["action"] == "block"


def test_profile_context_injects_memory_and_reminder(tmp_path, context_plugin, monkeypatch):
    archive = _archive(tmp_path)
    monkeypatch.setenv("QTPROFILE_CONTEXT_ARCHIVE_DIR", str(archive))
    result = context_plugin.on_pre_llm_call(user_message="x", session_id="s3")
    assert result is not None
    assert "<long-term-memory>" in result["context"]
    assert "<judgment-card>" in result["context"]


def test_report_signal_and_detail(report_plugin):
    assert report_plugin.hanzi_count("中文abc") == 2
    assert report_plugin.is_detail("实测 12 条 → 7 条，报了 3 处") is True
    assert report_plugin.is_detail("这一步先想清楚要交付什么，再决定怎么改。") is False


def test_split_hoists_decision_paragraph(report_plugin):
    visible, detail = report_plugin.split_within(
        "先讲意义：这件事会让你少抄一次路径。\n\n实测 12 条 → 7 条，报了 3 处。\n\n"
        "这一版要不要上线？等你拍板。"
    )
    assert "先讲意义" in visible
    assert "要不要上线" in visible
    assert "实测" in detail


def test_report_locator_and_artifact_name(report_plugin):
    day = date(2026, 10, 21)
    assert report_plugin.artifact_name("20261021_145515_9737ba30", today=day) == (
        "2026-10-21-session-9737ba30.md"
    )
    locator = report_plugin.report_locator("20261021_145515_9737ba30", today=day)
    assert "量潮办公云" in locator
    assert "工作空间 hermes" in locator
    assert "类别 journal" in locator


def test_transform_passes_judgment_card_through(report_plugin):
    text = "角色：维护者；输入：仓；输出：提交；约束：不写绝对路径。\n\n其余段落。"
    assert report_plugin.on_transform_llm_output(response_text=text, session_id="s4") is None
