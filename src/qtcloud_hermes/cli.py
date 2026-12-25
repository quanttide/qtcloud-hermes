"""qtcloud-hermes 命令行。

INTENT:
  核心目标:    export 导出并脱敏、check 复扫漏网密钥；skills 治理技能库
  边界:        只做参数解析与打印，业务在 catalog / exporter / redact
  约束:        导出目录与规则表都可覆盖；不打印密钥原文
  已知假设:    hermes CLI 在本机可用；默认配置在 data/config.toml
  不确定性:    命令面随使用演进；加动作前先问「用户真会单独做这一步吗」
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

from . import catalog, config, exporter, memory, redact
from .paths import CONFIG_PATH, SCHEMA_VERSION
from .skills import drift as skills_drift
from .skills import inventory as skills_inventory
from .skills import refs as skills_refs
from .skills import rules as skills_rules
from .skills import split as skills_split


def _parse_date(text: str | None) -> dt.date | None:
    if not text:
        return None
    try:
        return dt.date.fromisoformat(text)
    except ValueError as exc:
        raise SystemExit(f"日期格式应为 YYYY-MM-DD：{text}") from exc


def _kb(chars: int) -> str:
    return f"{chars / 1024:.0f} KB"


def _print_candidates(candidates: list[catalog.Candidate]) -> None:
    for cand in candidates:
        print(
            f"  {cand.stem} | {cand.message_count} 条消息 | {cand.source}"
            f" | {cand.display_title}"
        )


def _cmd_export(args: argparse.Namespace) -> int:
    loaded = config.load_config()
    rules_file = config.resolve_rules_file(args.rules, loaded)
    rules = redact.load_rules(rules_file)
    source = args.source if args.source is not None else loaded.source
    include_archived = args.include_archived or loaded.include_archived

    candidates = catalog.list_candidates(
        _parse_date(args.date),
        session_ids=args.session_id,
        source=source,
        include_archived=include_archived,
    )
    if not candidates:
        print("没有符合条件的会话，未导出。")
        return 1

    out_root = config.resolve_output_root(args.out, loaded)
    if args.dry_run:
        print(f"候选 {len(candidates)} 个（dry-run，未写盘）：")
        _print_candidates(candidates)
        print(f"目标目录 {out_root}")
        return 0

    print(f"导出 {len(candidates)} 个会话 -> {out_root}")
    failures = 0
    for cand in candidates:
        try:
            outcome = exporter.export_session(
                cand, out_root, rules, hermes_bin=args.hermes_bin, journal=args.journal
            )
        except redact.ResidualSecrets as exc:
            failures += 1
            print(f"  {cand.stem} 未落盘：脱敏后仍有 {len(exc.hits)} 处命中")
            for hit in exc.hits:
                print(f"    {hit.rule_id} 行 {hit.line}（{hit.chars} 字符）")
            continue
        except RuntimeError as exc:
            failures += 1
            print(f"  {cand.stem} 未落盘：{exc}")
            continue
        exporter.record(
            out_root,
            cand,
            outcome,
            rules_file=rules_file,
            rule_count=len(rules),
        )
        print(f"  {outcome.md_file}  {_kb(outcome.md_bytes)}")
        print(f"  {outcome.jsonl_file}  {_kb(outcome.jsonl_bytes)}")
        if outcome.hits:
            detail = "、".join(f"{rule}×{count}" for rule, count in sorted(outcome.hits.items()))
            print(f"    脱敏命中：{detail}")
        else:
            print("    脱敏命中：0")
    print(f"manifest -> {out_root / 'manifest.json'}")
    if failures:
        print(f"{failures} 个会话未导出，按上面原因处理。")
        return 1
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    loaded = config.load_config()
    rules_file = config.resolve_rules_file(args.rules, loaded)
    rules = redact.load_rules(rules_file)

    targets = [Path(item) for item in args.path] if args.path else []
    if not targets:
        targets = [config.resolve_output_root(None, loaded)]
    hits: list[redact.Hit] = []
    for target in targets:
        if not target.exists():
            print(f"{target} 不存在，跳过。")
            continue
        hits.extend(redact.scan_tree(target, rules, pattern=args.pattern))
    if not hits:
        print(f"复扫 {len(targets)} 处，命中 0（规则 {len(rules)} 条，来自 {rules_file}）")
        return 0
    print(f"复扫 {len(targets)} 处，命中 {len(hits)}：")
    for hit in hits:
        print(f"  {hit.path}:{hit.line} {hit.rule_id}（{hit.chars} 字符）")
    print("命中先查是不是假阳性，别急着改规则——改规则要有一次真实误报作依据。")
    return 1


def _cmd_sessions(args: argparse.Namespace) -> int:
    loaded = config.load_config()
    out_root = config.resolve_output_root(args.out, loaded)
    entries = memory.list_archive(out_root)
    if args.json:
        print(
            json.dumps(
                {
                    "schema_version": SCHEMA_VERSION,
                    "archive_root": str(out_root),
                    "count": len(entries),
                    "sessions": [entry.as_dict() for entry in entries],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    if not entries:
        print(f"{out_root} 里没有归档。")
        return 3
    print(f"{len(entries)} 条归档 —— {out_root}")
    for entry in entries:
        journal = f" | 日志 {entry.journal}" if entry.journal else ""
        hits = "、".join(f"{k}×{v}" for k, v in sorted(entry.hits.items())) or "0"
        print(
            f"  {entry.id} | {entry.started_at or '—'} | {entry.source or '—'}"
            f" | {entry.message_count} 条 | 脱敏命中 {hits}{journal}"
        )
        if entry.title:
            print(f"    {entry.title}")
    return 0


def _cmd_find(args: argparse.Namespace) -> int:
    loaded = config.load_config()
    archive_root = Path(args.out).expanduser() if args.out else config.resolve_output_root(None, loaded)
    journal_root = None
    if args.scope in ("all", "journal") and loaded.journal_root:
        journal_root = loaded.journal_root
    if args.scope == "archive":
        journal_root = None
    outcome = memory.find(
        args.term,
        archive_root=archive_root if args.scope in ("all", "archive") else None,
        journal_root=journal_root,
        per_file=args.per_file,
        max_files=args.max_files,
    )
    if args.json:
        print(json.dumps(outcome, ensure_ascii=False, indent=2))
    elif not outcome["results"]:
        print(f"没找到：{' '.join(args.term)}（扫了 {outcome['scanned_files']} 个文件）")
    else:
        total = sum(len(item["matches"]) for item in outcome["results"])
        print(f"命中 {total} 处 / {len(outcome['results'])} 个文件（扫了 {outcome['scanned_files']} 个）")
        for item in outcome["results"]:
            print(f"  [{item['scope']}] {item['path']}")
            if item.get("journal"):
                print(f"    对应日志 {item['journal']}")
            for match in item["matches"]:
                print(f"    {match['line']:>5}  {match['text']}")
    if not outcome["results"]:
        return 3
    return 0


def _cmd_show(args: argparse.Namespace) -> int:
    loaded = config.load_config()
    out_root = config.resolve_output_root(args.out, loaded)
    entry = memory.resolve_entry(args.session_id, out_root)
    if entry is None:
        print(f"{out_root} 里没有 {args.session_id} 的归档（qtcloud-hermes sessions 看清单）")
        return 3
    md_path = out_root / entry.md_file
    text = md_path.read_text(encoding="utf-8", errors="replace")
    if args.json:
        print(
            json.dumps(
                {
                    "schema_version": SCHEMA_VERSION,
                    "session": entry.as_dict(),
                    "md_path": str(md_path),
                    "jsonl_path": str(out_root / entry.jsonl_file) if entry.jsonl_file else None,
                    "head": memory.frontmatter_head(text),
                    "bytes": md_path.stat().st_size,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    if args.raw:
        print(text)
        return 0
    print(memory.frontmatter_head(text))
    print(f"\n（全文 {md_path.stat().st_size / 1024:.0f} KB 在 {md_path}，--raw 直接打印，--json 要结构化）")
    return 0


# ────────────────────────── skills（治理自己的技能库）──────────────────────────


def _skill_roots(args: argparse.Namespace) -> list[str] | None:
    """--root 优先；--all 用规则表里的全部根；缺省只扫 ~/.hermes/skills。"""
    if args.root:
        return list(args.root)
    rules = skills_rules.load_rules()
    return list(rules.roots) if args.all else [rules.roots[0]]


def _cmd_skills_audit(args: argparse.Namespace) -> int:
    rules = skills_rules.load_rules()
    records = skills_inventory.scan(_skill_roots(args), rules)
    if args.unused:
        records = [r for r in records if r.use_count == 0]
    bad = [r for r in records if r.violations]
    payload = {
        "total": len(records),
        "violating": len(bad),
        "limits": {"main_lines": rules.limits.main_lines, "main_chars": rules.limits.main_chars},
        "skills": [r.as_dict() for r in records],
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1 if bad else 0

    print(f"扫描 {len(records)} 个技能，其中 {len(bad)} 个不符合规范")
    print(f"口径：正文 ≤{rules.limits.main_lines} 行 且 ≤{rules.limits.main_chars:,} 字符（触发时只加载正文）\n")
    head = f"{'技能':34s} {'归属':7s} {'行':>5s} {'字符':>8s} {'refs':>4s} {'用过':>4s} {'状态':6s} 问题"
    print(head)
    print("-" * 118)
    for rec in bad[: args.top]:
        print(
            f"{rec.name[:34]:34s} {rec.ownership:7s} {rec.main_lines:5d} {rec.main_chars:8,} "
            f"{rec.aux['references']:4d} {rec.use_count:4d} {rec.state:6s} "
            + "；".join(rec.violations)[:44]
        )
        print(f"{'':34s} {rec.path}")
    if len(bad) > args.top:
        print(f"\n…（还有 {len(bad) - args.top} 个，用 --top 调大）")
    ok = [r for r in records if not r.violations]
    if ok:
        print("\n合规范本里正文最大的三个：")
        for rec in sorted(ok, key=lambda r: -r.main_chars)[:3]:
            print(f"  {rec.name[:40]:40s} {rec.main_lines:4d} 行 {rec.main_chars:7,} 字符")
    total = sum(r.main_chars for r in records)
    print(f"\n全部正文合计 {total:,} 字符；超标部分合计 {sum(r.main_chars for r in bad):,} 字符")
    if bad:
        print("\n判据：超标先删双写、再沉脚本、最后把「动笔才看」的骨架下沉 references；"
              "语义判据别搬（搬了等于把判据藏起来）。")
    return 1 if bad else 0


def _cmd_skills_refs(args: argparse.Namespace) -> int:
    rules = skills_rules.load_rules()
    records = skills_inventory.scan(_skill_roots(args), rules)
    reports = [skills_refs.check_skill_refs(Path(r.path), rules) for r in records]
    dirty = [r for r in reports if r.dirty]
    payload = {
        "scanned": len(reports),
        "dirty": len(dirty),
        "reports": [r.as_dict() for r in dirty],
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1 if dirty else 0

    issues = sum(len(r.issues) for r in reports)
    print(f"扫描 {len(reports)} 个技能 / {sum(r.refs for r in reports)} 份 references")
    print(f"不干净 {len(dirty)} 个技能，共 {issues} 处问题\n")
    for rep in dirty:
        kinds: dict[str, int] = {}
        for issue in rep.issues:
            kinds[issue.kind] = kinds.get(issue.kind, 0) + 1
        detail = "，".join(f"{k} {v}" for k, v in kinds.items())
        print(f"{rep.skill[:32]:32s} refs {rep.refs:3d}  {detail}")
        if rep.dangling:
            print(f"{'':34s}主干指向不存在的文件: {', '.join(rep.dangling[:3])}")
        for issue in rep.issues[:4]:
            print(f"{'':34s}· {issue.kind:16s} {issue.ref[-36:]:38s} {issue.detail}")
        if len(rep.issues) > 4:
            print(f"{'':34s}… 还有 {len(rep.issues) - 4} 处")
    if dirty:
        print("\n输出的是嫌疑不是判决：断章信号会命中本文件内的指代与习语，逐处读上下文再改。")
    return 1 if dirty else 0


def _cmd_skills_drift(args: argparse.Namespace) -> int:
    rules = skills_rules.load_rules()
    records = skills_inventory.scan(_skill_roots(args), rules)
    reports = skills_drift.find_drift(records, rules, include_refs=not args.no_refs)
    dupes = [r for r in reports if r.duplicated]
    payload = {
        "topics": len(reports),
        "duplicated": len(dupes),
        "reports": [r.as_dict() for r in reports],
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1 if dupes else 0

    print(f"同题词 {len(reports)} 条，命中 ≥2 处的 {len(dupes)} 条\n")
    for rep in reports:
        flag = "重复" if rep.duplicated else ("单处" if rep.hits else "未命中")
        print(f"[{flag}] {rep.topic}")
        for hit in rep.hits:
            print(f"    {hit.skill:34s} 词：{'、'.join(hit.words)}  位置：{'、'.join(hit.where)}")
    if dupes:
        print("\n判据：同一判据只住一处——事实进 profile、机械项进仓里的脚本、"
              "做法进 gallery 案例，技能只留触发与指针。")
    return 1 if dupes else 0


def _cmd_skills_verify_split(args: argparse.Namespace) -> int:
    rules = skills_rules.load_rules()
    rep = skills_split.verify_split(
        args.skill_dir, args.backup_dir, rules, extra_pool=tuple(args.extra_pool)
    )
    if args.json:
        print(json.dumps(rep.as_dict(), ensure_ascii=False, indent=2))
        return 0 if rep.ok else 1
    print(f"{rep.skill}：正文 {rep.before_lines} 行 / {rep.before_chars:,} 字符 → "
          f"{rep.main_lines} 行 / {rep.main_chars:,} 字符")
    print(f"references（按需加载，只作信息项）：{rep.ref_lines:,} 行 / {rep.ref_chars:,} 字符")
    print(f"体量：{'过' if rep.size_ok else '超线'}（正文 ≤{rules.limits.main_lines} 行 且 "
          f"≤{rules.limits.main_chars:,} 字符）")
    print(f"内容：核对 {rep.checked} 行，未命中 {len(rep.missing)} 行（另有 {rep.rewritten} 行改写过）")
    for line in rep.missing[:12]:
        print(f"    · {line}")
    if len(rep.missing) > 12:
        print(f"    … 还有 {len(rep.missing) - 12} 行")
    if rep.missing:
        print("\n判据：体量过但内容丢 = 白改。逐行比对会误报标题升级与改写，先 grep 关键词再下结论。")
    return 0 if rep.ok else 1



def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="qtcloud-hermes",
        description="把 Hermes 会话导出并脱敏到规定目录。",
        epilog=f"默认配置：{CONFIG_PATH}",
    )
    parser.add_argument("--version", action="version", version="qtcloud-hermes 0.1.0")
    subparsers = parser.add_subparsers(dest="command", required=True)

    export = subparsers.add_parser("export", help="导出会话到目录（导出 + 脱敏 + 记清单）")
    export.add_argument("--session-id", action="append", default=None, help="会话 id 或唯一前缀，可重复")
    export.add_argument("--date", default=None, help="按最后活跃日期取候选（YYYY-MM-DD，缺省今天）")
    export.add_argument("--source", default=None, help="只取这个渠道（weixin/feishu/...）")
    export.add_argument("--include-archived", action="store_true", help="连已归档会话一起导出")
    export.add_argument(
        "--journal", default=None, help="对应工作日志路径，写进 md 头与清单（如 data/journal/hermes/2026-10-21.md）"
    )
    export.add_argument("--out", default=None, help="导出目录（缺省按配置）")
    export.add_argument("--rules", default=None, help="规则表路径（缺省 data/rules/secrets.toml）")
    export.add_argument("--hermes-bin", default="hermes", help="hermes 可执行文件（缺省 PATH 上的 hermes）")
    export.add_argument("--dry-run", action="store_true", help="只列候选，不写盘")
    export.set_defaults(func=_cmd_export)

    check = subparsers.add_parser("check", help="复扫目录里的文件，报告有没有漏网密钥")
    check.add_argument("path", nargs="*", help="要扫的目录或文件（缺省扫描配置里的导出目录）")
    check.add_argument("--rules", default=None, help="规则表路径")
    check.add_argument("--pattern", default="*", help="文件名通配（缺省全部）")
    check.set_defaults(func=_cmd_check)

    sessions = subparsers.add_parser("sessions", help="列出归档（读清单，只读）")
    sessions.add_argument("--out", default=None, help="归档目录（缺省按配置）")
    sessions.add_argument("--json", action="store_true", help="输出 JSON（稳定契约，供智能体解析）")
    sessions.set_defaults(func=_cmd_sessions)

    find = subparsers.add_parser("find", help="在长期记忆里按关键词检索（日志 + 归档原文）")
    find.add_argument("term", nargs="+", help="关键词，可多个；同一行里全部出现才算命中")
    find.add_argument("--scope", choices=["all", "journal", "archive"], default="all", help="检索范围")
    find.add_argument("--out", default=None, help="归档目录（缺省按配置）")
    find.add_argument("--per-file", type=int, default=5, help="每个文件最多报几处（缺省 5）")
    find.add_argument("--max-files", type=int, default=20, help="最多报几个文件（缺省 20）")
    find.add_argument("--json", action="store_true", help="输出 JSON（稳定契约）")
    find.set_defaults(func=_cmd_find)

    show = subparsers.add_parser("show", help="取一条归档（默认给文件头，--raw 全文，--json 结构化）")
    show.add_argument("session_id", help="会话 id 或唯一前缀")
    show.add_argument("--out", default=None, help="归档目录（缺省按配置）")
    show.add_argument("--raw", action="store_true", help="打印全文")
    show.add_argument("--json", action="store_true", help="输出 JSON（稳定契约）")
    show.set_defaults(func=_cmd_show)

    skills = subparsers.add_parser("skills", help="治理技能库：体量 / 整洁度 / 同题词 / 拆分验收")
    skills_sub = skills.add_subparsers(dest="skills_command", required=True)

    audit = skills_sub.add_parser("audit", help="清点体量与归属，报不符合规范的技能")
    audit.add_argument("--root", action="append", default=[], help="技能根目录，可重复")
    audit.add_argument("--all", action="store_true", help="用规则表里的全部根（含 profiles 与仓内套件）")
    audit.add_argument("--unused", action="store_true", help="只看零使用的技能")
    audit.add_argument("--json", action="store_true", help="输出 JSON（稳定契约）")
    audit.add_argument("--top", type=int, default=25, help="最多列几个违规（缺省 25）")
    audit.set_defaults(func=_cmd_skills_audit)

    refs_cmd = skills_sub.add_parser("refs", help="整洁度：孤儿 references、吊指针、疑似断章")
    refs_cmd.add_argument("--root", action="append", default=[], help="技能根目录，可重复")
    refs_cmd.add_argument("--all", action="store_true", help="用规则表里的全部根")
    refs_cmd.add_argument("--json", action="store_true", help="输出 JSON")
    refs_cmd.set_defaults(func=_cmd_skills_refs)

    drift_cmd = skills_sub.add_parser("drift", help="同一判据一处：同题词在几个技能里各有一份")
    drift_cmd.add_argument("--root", action="append", default=[], help="技能根目录，可重复")
    drift_cmd.add_argument("--all", action="store_true", help="用规则表里的全部根")
    drift_cmd.add_argument("--no-refs", action="store_true", help="只扫 SKILL.md，不扫 references")
    drift_cmd.add_argument("--json", action="store_true", help="输出 JSON")
    drift_cmd.set_defaults(func=_cmd_skills_drift)

    verify = skills_sub.add_parser("verify-split", help="拿改前备份验收拆分：体量 + 逐行覆盖")
    verify.add_argument("skill_dir", help="改后的技能目录")
    verify.add_argument("backup_dir", help="改前的备份目录（同名技能原样）")
    verify.add_argument(
        "--extra-pool", action="append", default=[],
        help="一并算作改后落点的目录或文件（内容搬去 gallery 时用），可重复",
    )
    verify.add_argument("--json", action="store_true", help="输出 JSON")
    verify.set_defaults(func=_cmd_skills_verify_split)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
