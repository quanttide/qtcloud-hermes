"""规则引擎测试：命中、边界、替换后复扫为零。"""

from __future__ import annotations

from pathlib import Path

import pytest

from qtcloud_hermes import redact
from qtcloud_hermes.paths import RULES_PATH


@pytest.fixture(scope="module")
def rules() -> list[redact.Rule]:
    return redact.load_rules(RULES_PATH)


def _fake_key() -> str:
    return "sk-" + "a1b2c3d4" * 4


def test_每条规则都能命中自己的形态(rules):
    samples = {
        "api_key": _fake_key(),
        "github_token": "ghp_" + "A1b2C3d4" * 5,
        "aws_access_key": "AKIA" + "Q7RT2N4M6P8S" + "1X3Z",
        "slack_token": "xoxb-" + "1234567890-abcdefghij",
        "private_key": "-----BEGIN RSA PRIVATE KEY-----\nMIIEow\n-----END RSA PRIVATE KEY-----",
        "bearer": "Bearer " + "eyJhbGciOiJIUzI1NiJ9.payload.sig",
        "credentials": "api_key=" + "Zx9" * 8,
        "url_credentials": "https://alice:hunter2xyz@example.com/path",
    }
    for rule in rules:
        sample = samples[rule.id]
        hits = redact.scan_text(sample, rules)
        assert any(hit.rule_id == rule.id for hit in hits), rule.id


def test_假阳性_文件名里的sk不算密钥(rules):
    """实测踩过：delegate-task-concurrency-diagnosis.md 被 sk- 规则误伤。"""
    text = "见 delegate-task-concurrency-diagnosis.md 与 task-concurrency-diagnosis 两处。"
    assert redact.scan_text(text, rules) == []


def test_替换后复扫为零(rules):
    text = f"key={_fake_key()}\nAuthorization: Bearer abcdef1234567890xyz\n"
    redacted, hits = redact.redact_text(text, rules)
    assert hits
    assert redact.scan_text(redacted, rules) == []
    assert "[REDACTED:api_key]" in redacted
    assert _fake_key() not in redacted


def test_命中不泄露原文(rules):
    secret = _fake_key()
    _, hits = redact.redact_text(f" token: {secret}", rules)
    for hit in hits:
        assert secret not in repr(hit)
        assert hit.chars > 0


def test_私钥整块替换(rules):
    body = "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXk\n-----END OPENSSH PRIVATE KEY-----"
    redacted, _ = redact.redact_text(body, rules)
    assert redacted.strip() == "[REDACTED:private_key]"


def test_url凭据只替换用户密码段(rules):
    redacted, _ = redact.redact_text("连接 postgres://u:p4ssw0rd@db.local:5432/x", rules)
    assert redacted == "连接 postgres://[REDACTED:url_credentials]@db.local:5432/x"


def test_行内代码里的示例不算密钥(rules):
    """讨论规则本身时示例串在反引号里——真实踩到 15 处，全在归档的讨论文字里。"""
    text = (
        "把示例 `sk-concurrency-diagnosis` 与 `scheme://user:pass@host` 写进文档即可。\n"
        "规则表里 `api_key=aaaaaaaaaaaaaaaaaaaa` 也只是举例。\n"
    )
    assert redact.scan_text(text, rules) == []


def test_围栏代码块里的真密钥照抓(rules):
    """环境变量 dump 都在围栏里，那里不能因为反引号就放过。"""
    text = "```\nOPENAI_API_KEY=" + _fake_key() + "\n```\n"
    hits = redact.scan_text(text, rules)
    assert [hit.rule_id for hit in hits] == ["api_key"]


def test_普通赋值行照抓(rules):
    text = "OPENAI_API_KEY=" + _fake_key() + "\n"
    assert redact.scan_text(text, rules)


def test_全小写的词不算密钥(rules):
    """真实踩到：归档里被引号包住的 sk-concurrency-diagnosis 被当密钥报了 6 次。"""
    text = 'the match "sk-concurrency-diagnosis" 是文件名片段，不是密钥。\n'
    assert redact.scan_text(text, rules) == []


def test_带数字或大小写混合照抓(rules):
    for sample in ("sk-proj-A1b2C3d4E5f6G7h8", "sk-" + "a1b2c3d4" * 4, "sk-ant-api03-Xy9Zk2Lm4" + "Q7" * 6):
        assert redact.scan_text(f"key: {sample}\n", rules), sample


def test_行号指向命中所在行(rules):
    text = "第一行\n第二行\n" + _fake_key() + "\n"
    _, hits = redact.redact_text(text, rules)
    assert hits[0].line == 3


def test_规则表有问题就报错(tmp_path: Path):
    broken = tmp_path / "broken.toml"
    broken.write_text('[[rule]]\nid = "x"\npattern = "(["\n', encoding="utf-8")
    with pytest.raises(ValueError):
        redact.load_rules(broken)


def test_空规则表等于没做_直接报错(tmp_path: Path):
    empty = tmp_path / "empty.toml"
    empty.write_text("# 一条规则都没有\n", encoding="utf-8")
    with pytest.raises(ValueError):
        redact.load_rules(empty)


def test_替换产物再被命中视为失败(tmp_path: Path):
    """规则自己撞自己时，redact_file 必须拒绝写盘。"""
    loop_rules = [redact.Rule(id="loop", description="", pattern=r"\[REDACTED:loop\]", replacement="[REDACTED:loop]")]
    target = tmp_path / "a.md"
    target.write_text("[REDACTED:loop]\n", encoding="utf-8")
    with pytest.raises(redact.ResidualSecrets):
        redact.redact_file(target, loop_rules)
