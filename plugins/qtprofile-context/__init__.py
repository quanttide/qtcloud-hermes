"""每轮贴长期记忆入口 + 一句四段提醒；本会话没出过判断卡就想动手时拦下。

背景：原来这里按话题把 profile 分份灌进首轮消息。目标不是「塞资料」——是**先看见判断、
能当场纠**。四段（角色／输入／输出／约束）是判断结果被摊开，不是问用户的表单；判据本体写进
`~/.hermes/SOUL.md`，插件只做三件事：

1. `pre_llm_call`：每轮注入长期记忆入口（qtcloud-hermes 查法与归档清单）+ 一句四段提醒。
   原来的 profile 分份注入整段删除（GROUP_WORDS / GROUP_FILES / pick_docs / _load / _HEADER）。
2. `pre_tool_call`：本会话还没出现过四段判断卡，就要写文件 / 跑会改状态的命令 —— 拦下，
   回一句「先给四段」。校准从「我自觉」变成「过不去」。
3. `post_llm_call`：看本轮回复里有没有四段卡，记在内存里给闸门用。

已知局限：钩子看不到我正在写的草稿，所以闸门只能管「本会话有没有出过卡」，管不到
「这一轮有没有出」。同一轮里先写文件、后出卡的情况拦不住，靠 SOUL 的判据和自觉。
"""

from __future__ import annotations

import json
import logging
import os
import re
import tomllib
from pathlib import Path

logger = logging.getLogger("hooks.qtprofile-context")

# 长期记忆归档目录的环境变量覆盖（不设时读 qtcloud-hermes 配置的 output.root）
ARCHIVE_ENV = "QTPROFILE_CONTEXT_ARCHIVE_DIR"
ARCHIVE_MAX = 10  # 索引最多列几条（新的在前），不为灌满上下文


def archive_dir() -> Path | None:
    """长期记忆归档目录：ARCHIVE_ENV > qtcloud-hermes 配置 output.root。

    与 qtcloud-hermes 同一口径读配置：QTCLOUD_HERMES_CONFIG > ~/.config/qtcloud-hermes/config.toml。
    取不到（没配置或没有这一项）返回 None——宁可没有，不给残份。
    """
    override = os.environ.get(ARCHIVE_ENV)
    if override:
        return Path(override).expanduser()
    config = os.environ.get("QTCLOUD_HERMES_CONFIG")
    if config:
        config_path = Path(config).expanduser()
    else:
        xdg = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
        config_path = Path(xdg).expanduser() / "qtcloud-hermes" / "config.toml"
    if not config_path.is_file():
        return None
    try:
        item = tomllib.loads(config_path.read_text(encoding="utf-8")).get("output", {}).get("root")
    except (OSError, ValueError) as exc:
        logger.warning("qtcloud-hermes config unreadable: %s", exc)
        return None
    if not item:
        return None
    path = Path(str(item)).expanduser()
    return path if path.is_absolute() else config_path.parent / path

# 四段判断卡的认法：一份回复里同时出现这四个词，就算出过卡
CARD_MARKERS = ("角色", "输入", "输出", "约束")

# 要拦的工具：会改东西的那些。读类工具（read_file / search_files / web_*）不拦。
GATED_TOOLS = frozenset({"write_file", "patch", "skill_manage", "memory"})
TERMINAL_TOOL = "terminal"

# terminal 只在命令会改状态时拦；纯读命令（ls / grep / git status）放行
_MUTATING_TERMINAL = re.compile(
    r"(?:^|[\s;&|])(?:rm|mv|cp|mkdir|rmdir|chmod|chown|tee|touch|truncate|dd|install|"
    r"pip|pip3|uv|npm|pnpm|yarn|cargo|go|make|systemctl|kill|pkill)\b"
    r"|git\s+(?:add|commit|push|reset|checkout|switch|merge|rebase|tag|stash|clean)\b"
    r"|>>?\s*[^\s&|]"
    r"|\bsed\s+-i\b|\bperl\s+-i\b",
    re.MULTILINE,
)

_session_has_card: dict[str, bool] = {}

_REMINDER = (
    "动手前先给判断卡：角色／输入／输出／约束，四段是你判断出来的结果，不是问他的表单。"
    "要改文件、跑会改状态的命令、或要他拍板之前，把它摊在聊天里；他会一句话纠正或放行。"
)


def _session_key(session_id) -> str:
    return str(session_id or "unknown")


def has_card(text) -> bool:
    """这段回复里有没有四段判断卡（四个词都在才算）。"""
    body = text if isinstance(text, str) else str(text or "")
    return all(marker in body for marker in CARD_MARKERS)


def _archive_index(root: Path) -> list[str]:
    """归档清单：优先读 manifest，老件按 <日期>-<会话id>.md 认出来。新的在前。"""
    if not root.is_dir():
        return []
    entries: list[tuple[str, str, str]] = []
    manifest = root / "manifest.json"
    if manifest.is_file():
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            logger.warning("archive manifest unreadable: %s", exc)
            data = {}
        for item in data.get("sessions", []):
            entries.append(
                (
                    str(item.get("started_at") or "—")[:10],
                    str(item.get("id") or ""),
                    str(item.get("journal") or ""),
                )
            )
    else:
        for path in sorted(root.glob("*.md")):
            if path.name.startswith("README"):
                continue
            stem = path.stem
            entries.append((stem[:10], stem[11:] or stem, ""))
    entries.sort(reverse=True)
    lines = []
    for date, session_id, journal in entries[:ARCHIVE_MAX]:
        tail = f" → journal {journal}" if journal else ""
        lines.append(f"  {date}  {session_id}{tail}")
    if len(entries) > ARCHIVE_MAX:
        lines.append(f"  （另有 {len(entries) - ARCHIVE_MAX} 条，qtcloud-hermes sessions 看全）")
    return lines


def memory_block() -> str:
    """长期记忆入口：怎么查 + 现有归档索引。查不到就不注入（宁可没有，不给残份）。"""
    root = archive_dir()
    lines = _archive_index(root) if root else []
    if not lines:
        logger.warning("long-term memory archive missing or empty: %s", root)
        return ""
    return "\n".join(
        [
            "<long-term-memory>",
            (
                "工作记忆（本段上下文与 MEMORY.md）只放指针，不放历史正文；"
                "问到「以前/上次/当初怎么做的」先查长期记忆再答，别凭印象编。"
            ),
            "- `qtcloud-hermes find <关键词> [更多关键词]`：查工作日志（提炼件）与归档原文，全部关键词同行命中，无结果退 3",
            "- `qtcloud-hermes sessions`：有哪些归档、对应哪篇日志｜`qtcloud-hermes show <id 或前缀> [--raw]`：取单条",
            f"归档目录 {root}",
            f"现有归档清单（新的在前，最多列 {ARCHIVE_MAX} 条）：",
            *lines,
            "</long-term-memory>",
        ]
    )


def on_pre_llm_call(*, user_message=None, is_first_turn=False, session_id="", **_kwargs):
    """每轮注入：长期记忆入口 + 四段提醒（本会话还没出过卡时）。"""
    blocks = []
    memory = memory_block()
    if memory:
        blocks.append(memory)
    if not _session_has_card.get(_session_key(session_id)):
        blocks.append("<judgment-card>\n" + _REMINDER + "\n</judgment-card>")
    if not blocks:
        return None
    return {"context": "\n\n".join(blocks)}


def on_post_llm_call(
    *,
    assistant_response=None,
    assistant_message=None,
    response_text=None,
    session_id="",
    **_kwargs,
):
    """记下本会话是否已经出过四段卡，给闸门用。

    运行时（agent/turn_finalizer.py::_apply_output_hooks）传的键是 `assistant_response`；
    assistant_message / response_text 只是历史别名。以前只认后两个，标记永远记不上，
    闸门于是每轮都拦——卡片出几次都过不去。三个键都认。
    """
    text = next(
        (candidate for candidate in (assistant_response, assistant_message, response_text)
         if candidate is not None),
        None,
    )
    if has_card(text):
        _session_has_card[_session_key(session_id)] = True


_SINK_REDIRECT = re.compile(r"\d?>>?\s*/dev/null|\d?>&\d")


def _strip_sink_redirects(command: str) -> str:
    """`2>/dev/null`、`2>&1` 只是丢输出，不写盘：先剥掉再判，

    否则每只带重定向的只读命令都被当成改状态拦下来。
    """
    return _SINK_REDIRECT.sub(" ", command)


def _terminal_mutates(args) -> bool:
    if not isinstance(args, dict):
        return False
    command = args.get("command") or args.get("cmd") or ""
    if not isinstance(command, str):
        return False
    return bool(_MUTATING_TERMINAL.search(_strip_sink_redirects(command)))


def on_pre_tool_call(*, tool_name="", args=None, session_id="", **_kwargs):
    """没出过四段卡就想动手 → 拦下，回一句提示。"""
    name = str(tool_name or "")
    if not name:
        return None
    if not (name in GATED_TOOLS or (name == TERMINAL_TOOL and _terminal_mutates(args))):
        return None
    if _session_has_card.get(_session_key(session_id)):
        return None
    return {
        "action": "block",
        "message": (
            "先停一下：这一段会话里你还没给过四段判断卡（角色／输入／输出／约束）。"
            "先把这四段作为判断结果摊给用户，再动手；他已经放行过的事不必重复问。"
        ),
    }


def register(ctx):
    ctx.register_hook("pre_llm_call", on_pre_llm_call)
    ctx.register_hook("post_llm_call", on_post_llm_call)
    ctx.register_hook("pre_tool_call", on_pre_tool_call)
