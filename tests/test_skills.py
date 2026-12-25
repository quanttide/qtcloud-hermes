"""技能治理检查的测试：每一条判据都拿一个造出来的反例验一遍。"""

from __future__ import annotations

import json

from qtcloud_hermes import cli
from qtcloud_hermes.skills import drift, inventory, refs, rules, split

OVERLONG = "\n".join(f"第 {i} 行内容，用来把正文撑到超线。" for i in range(260))


def make_skill(root, name, body="正文足够短。", frontmatter=True, refs_map=None):
    d = root / name
    d.mkdir(parents=True)
    head = f"---\nname: {name}\ndescription: \"测技能：触发条件写在第一句\"\n---\n\n" if frontmatter else ""
    (d / "SKILL.md").write_text(head + body, encoding="utf-8")
    if refs_map:
        rd = d / "references"
        rd.mkdir()
        for fname, text in refs_map.items():
            (rd / fname).write_text(text, encoding="utf-8")
    return d


def test_audit_flags_overlong_skill(tmp_path):
    make_skill(tmp_path, "big", body=OVERLONG)
    make_skill(tmp_path, "small")
    records = inventory.scan([str(tmp_path)], rules.load_rules())
    by_name = {r.name: r for r in records}
    assert any("行 >" in v for v in by_name["big"].violations)
    assert by_name["small"].violations == []
    assert cli.main(["skills", "audit", "--root", str(tmp_path)]) == 1


def test_audit_clean_tree_exits_zero(tmp_path, capsys):
    make_skill(tmp_path, "small")
    assert cli.main(["skills", "audit", "--root", str(tmp_path), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["total"] == 1 and payload["violating"] == 0


def test_audit_flags_missing_frontmatter(tmp_path):
    make_skill(tmp_path, "nofm", frontmatter=False)
    rec = inventory.scan([str(tmp_path)], rules.load_rules())[0]
    assert any("frontmatter 缺" in v for v in rec.violations)


def test_audit_ownership_stock_and_link(tmp_path):
    (tmp_path / ".bundled_manifest").write_text("stocky:deadbeef\n", encoding="utf-8")
    make_skill(tmp_path, "stocky")
    target = make_skill(tmp_path, "upstream-elsewhere")
    (tmp_path / "linked").symlink_to(target)
    (tmp_path / ".usage.json").write_text(json.dumps({"stocky": {"use_count": 7}}), encoding="utf-8")
    scanned = inventory.scan([str(tmp_path)], rules.load_rules())
    by_name = {r.name: r for r in scanned}
    by_dir = {r.path.rsplit("/", 1)[-1]: r for r in scanned}
    assert by_name["stocky"].ownership == "stock"
    assert by_name["stocky"].use_count == 7
    # 软链技能的 name 取自它自己的 frontmatter，按目录名找
    assert by_dir["linked"].ownership == "link"


def test_refs_reports_orphan_without_h1_and_shell(tmp_path):
    d = make_skill(tmp_path, "s", refs_map={
        "orphan.md": "## 二级标题起头\n" + "内容" * 40 + "\n",
        "shell.md": "短\n",
    })
    report = refs.check_skill_refs(d, rules.load_rules())
    kinds = {i.kind for i in report.issues}
    assert "孤儿（主干没指针）" in kinds
    assert "无一级标题" in kinds
    assert "空壳" in kinds


def test_refs_reports_dangling_pointer(tmp_path):
    d = make_skill(tmp_path, "s", body="详见 references/not-there.md\n")
    report = refs.check_skill_refs(d, rules.load_rules())
    assert report.dangling == ["not-there.md"]
    assert cli.main(["skills", "refs", "--root", str(tmp_path)]) == 1


def test_drift_flags_two_skills_same_topic(tmp_path):
    rules_file = tmp_path / "skills.toml"
    rules_file.write_text(
        '[[drift.topic]]\nname = "T"\nwords = ["独特术语甲"]\n', encoding="utf-8"
    )
    loaded = rules.load_rules(rules_file)
    make_skill(tmp_path, "a", body="这里讲独特术语甲。")
    make_skill(tmp_path, "b", body="这里也讲独特术语甲。")
    make_skill(tmp_path, "c", body="无关内容。")
    records = inventory.scan([str(tmp_path)], loaded)
    report = drift.find_drift(records, loaded, include_refs=False)[0]
    assert report.duplicated
    assert {h.skill for h in report.hits} == {"a", "b"}


def test_drift_match_all_requires_every_word(tmp_path):
    rules_file = tmp_path / "skills.toml"
    rules_file.write_text(
        '[[drift.topic]]\nname = "T"\nmatch = "all"\nwords = ["甲词", "乙词"]\n',
        encoding="utf-8",
    )
    loaded = rules.load_rules(rules_file)
    make_skill(tmp_path, "only-a", body="只有甲词。")
    make_skill(tmp_path, "only-b", body="只有乙词。")
    records = inventory.scan([str(tmp_path)], loaded)
    report = drift.find_drift(records, loaded, include_refs=False)[0]
    assert not report.duplicated
    make_skill(tmp_path, "both", body="甲词与乙词同时出现。")
    records = inventory.scan([str(tmp_path)], loaded)
    report = drift.find_drift(records, loaded, include_refs=False)[0]
    assert [h.skill for h in report.hits] == ["both"]


def test_verify_split_detects_lost_content(tmp_path):
    old = tmp_path / "old"
    new = tmp_path / "new"
    for d in (old, new):
        d.mkdir()
    (old / "SKILL.md").write_text("原来这一整段讲的是怎么验证据链条的完整性。\n", encoding="utf-8")
    (new / "SKILL.md").write_text("改后只剩一句无关的话。\n", encoding="utf-8")
    rep = split.verify_split(new, old, rules.load_rules())
    assert rep.missing and not rep.content_ok and not rep.ok


def test_verify_split_extra_pool_clears_missing(tmp_path):
    old = tmp_path / "old"
    new = tmp_path / "new"
    pool = tmp_path / "gallery"
    for d in (old, new, pool):
        d.mkdir()
    line = "原来这一整段讲的是怎么验证据链条的完整性。\n"
    (old / "SKILL.md").write_text(line, encoding="utf-8")
    (new / "SKILL.md").write_text("正文已改成指针。\n", encoding="utf-8")
    (pool / "case.md").write_text(line, encoding="utf-8")
    without = split.verify_split(new, old, rules.load_rules())
    assert without.missing
    with_pool = split.verify_split(new, old, rules.load_rules(), extra_pool=(str(pool),))
    assert not with_pool.missing and with_pool.content_ok


def test_rules_missing_file_falls_back_to_defaults(tmp_path):
    loaded = rules.load_rules(tmp_path / "absent.toml")
    assert loaded.limits.main_lines == 200
    assert loaded.limits.main_chars == 10_000


def test_verify_split_ignores_references_size(tmp_path):
    """references 按需加载，不该算进正文体量阈值。"""
    old = tmp_path / "old"
    new = tmp_path / "new"
    for d in (old, new):
        d.mkdir()
    line = "原来这一段讲的是怎么验证据链条的完整性。\n"
    (old / "SKILL.md").write_text(line, encoding="utf-8")
    (new / "SKILL.md").write_text("改后正文很短，内容已下沉。\n", encoding="utf-8")
    rd = new / "references"
    rd.mkdir()
    (rd / "big.md").write_text(line + "填充" * 8000, encoding="utf-8")
    rep = split.verify_split(new, old, rules.load_rules())
    assert rep.size_ok, "references 再大也不该判正文超线"
    assert rep.ref_chars > 10_000
    assert rep.content_ok
