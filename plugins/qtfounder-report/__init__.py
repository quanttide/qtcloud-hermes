"""把每次回复切成两半：用户看「意义」，细节进报告。

背景：按汉字数计的预算不等于可读负担——约 400 汉字的回复里塞满实测值（份数、条数、字符数、MB、秒），
汉字没超限，读起来还是报表。判据因此从「数汉字」改成「数细节」。

机制（契约以本地源码 `agent/turn_finalizer.py::apply_llm_output_transform` 为准）：

- `transform_llm_output(response_text, session_id, model, platform, turn_id)` 能返回替换文本，
  **第一个返回非空字符串的 hook 生效**；它在文本落库之前跑，所以用户看到的就是替好的文本。
- `on_session_end(...)` 是**每轮结束**调用、返回值被忽略，只能做副作用——它改不了已发出的
  那句话，只用来收尾（给报告写一行结束语）。

**裁剪默认关闭**：`TRIM_ENABLED=False`（`QTFOUNDER_REPORT_TRIM` 未设即关闭）—— 回复原样发出，
整条照抄进流水；只有显式的 `<!--report-->` 仍按标记切。设 `QTFOUNDER_REPORT_TRIM=1` 并热载才恢复下面的裁法。

切法（四条，从强到弱），仅在 `TRIM_ENABLED` 打开时生效：

1. 文本里有 `<!--report-->`：它之前的发给用户，之后的写进当天的会话流水件，回复尾部补一行路径；
2. 文本里有 `<!--noreport-->`：整条原样发（长代码、要贴给用户看的清单走这条）；
3. **段落级细节判据**：按空行分段，从**第一段命中 ≥2 个细节信号**的段落起，其后全部进报告。
   信号见 `DETAIL_SIGNALS`：数字带单位、计数对比（`12 条 → 7 条`）、反引号里的路径或命令、文件名、
   下划线标识符、括号里的数字、实测/命中/退出码这类指标词。一段里一个数字还能留（「少了两条命令」），
   两个以上就说明这段是报表。
4. 汉字数兜底：可见部分超过 `LIMIT_HANZI`（500 汉字）时照样裁。
5. **信息密度审计**（切完再数一遍）：数可见部分还剩几段命中 ≥2 个细节信号、汉字是否仍超限；
   不干净就把那些整段挪进流水并复算，最多两轮（`AUDIT_ROUNDS`）。两条硬约束——含待表态句的段落
   永远不因密度被切走；收紧会把可见部分搬空时宁可留原文。每次审计的「可见汉字／段数／残余细节段」
   写进流水轮次头，不塞给用户看。

落点：工作云 provider 的工作区 `hermes`，
`workspaces/hermes/categories/journal/artifacts/<YYYY-MM-DD>-session-<会话id后 8 位>.md`
（桶 `qtcloud-work-provider` 下的对象键），逐轮追加。
工作区 `hermes` → 类别 `journal` → 产物文件名，正是 qtcloud-work 工作区接口的布局。

回复里给用户的定位串：用**办公云的口径**说——
平台「量潮办公云」→ 工作空间 → 类别 → 文件，即
`量潮办公云 · 工作空间 hermes · 类别 journal · 文件 <产物名>`。
**不再拼 `oss://…` 桶键**——上一版拼的是桶路径，用户看着像插件在直接写桶（实际走 CLI 产物接口）；
只写 `hermes/journal/<名>` 又丢掉了平台（这是量潮办公云的产物，不是本地路径也不是别家云）。
要取回那份流水就是 `qtcloud-work artifact get journal/<产物名> --workspace hermes`。
`report_uri` 只留给调试，回复里不再出现。
**流水账不是报告**——按时间顺序记细节，所以归 journal。

写云上不直接碰桶：走 **qtcloud-work CLI 的产物命令**——
`qtcloud-work artifact get <类别>/<产物> --workspace hermes --json` 读回（正文与 ETag 在 `data` 里），
`qtcloud-work artifact update <类别>/<产物> <文件> --workspace hermes --if-match <ETag>` 整份写回。
基址与令牌用 CLI 自己的装载（`--server` > `QTCLOUD_WORK_API_BASE_URL` > 默认网关；令牌取 `QTCLOUD_WORK_TOKEN`，
进程环境没带就从 `~/.hermes/.env` 兜底读）。
追加仍是「读回 → 补上这一轮 → 写回」，写回带 ETag 乐观锁，冲突就重读一回再试。
读不到就当作新文件；CLI 不在 PATH、令牌没设或写回失败时只记警告，不打断用户看到的那条回复。
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

logger = logging.getLogger("hooks.qtfounder-report")

# 桶名只用来拼给用户看的 URI；写云上走 qtcloud-work CLI 的产物命令，不直接碰桶。
OSS_BUCKET = "qtcloud-work-provider"
JOURNAL_WORKSPACE = os.environ.get("QTFOUNDER_JOURNAL_WORKSPACE", "hermes")
JOURNAL_CATEGORY = os.environ.get("QTFOUNDER_JOURNAL_CATEGORY", "journal")
WORK_CLI = os.environ.get("QTFOUNDER_QTCLOUD_WORK_CLI", "qtcloud-work")
# 这三个词是给人看的口径，不是给机器看的路径：平台「量潮办公云」→ 工作空间 → 类别 → 文件。
OFFICE_CLOUD = os.environ.get("QTFOUNDER_OFFICE_CLOUD", "量潮办公云")
TOKEN_ENV = "QTCLOUD_WORK_TOKEN"

# 钉死的 CLI 版本（`artifact get/put` 自这一版起有）：启动时对一次表，漂了就记警告——
# 不静默跟着更新的 alpha 走，换版本要同批改插件并重跑一遍冒烟。
WORK_CLI_VERSION = "0.1.1-alpha.3"
SPLIT_MARK = "<!--report-->"
KEEP_ALL_MARK = "<!--noreport-->"

# 用户可见部分的硬上限：按**汉字**数，不按字符数。
# 500 汉字约是手机两屏；ASCII（命令、sha、路径、代码）不计入——它们该在报告里。
LIMIT_HANZI = 500

# 裁剪开关：默认 **关闭** —— 回复原样发出，整条进流水。
# 清单逐行命中细节信号会被整段搬走，重要信息看不到，因此默认关闭。
# 要恢复裁剪：设 QTFOUNDER_REPORT_TRIM=1（1/true/on/yes），再热载插件。
TRIM_ENABLED = os.environ.get("QTFOUNDER_REPORT_TRIM", "0").strip().lower() in ("1", "true", "on", "yes")

# 一段里命中这么多个不同信号，就判这段是细节（报表），不是意义。
DETAIL_SIGNAL_LIMIT = 2

# 强信号：数字与统计。一段里出现两个，基本可以断定是报表。
STRONG_SIGNALS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("数字带单位", re.compile(r"\d[\d,\.]*\s*(?:条|项|个|份|处|字符|字节|KB|MB|GB|秒|次|例|行|字)")),
    ("计数对比", re.compile(r"\d+\s*(?:→|->|—|–|-)\s*\d+")),
    ("括号统计", re.compile(r"[（(][^）)\n]*\d[^）)\n]*[）)]")),
)

# 弱信号：定位信息（路径、文件名、标识符、指标词）。单有它们不算报表——
# 技术回复里几乎每段都带反引号路径，若和强信号同权，按「≥2 个信号」一刀切会把每一段
# 都判成细节，于是只剩第一段可见。这是「精简过度」的主因（实测）。
WEAK_SIGNALS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("路径或命令", re.compile(r"`[^`\n]+`")),
    ("文件名", re.compile(r"[\w\-]+\.(?:md|py|rs|go|dart|toml|yaml|yml|json|sh|lock)\b")),
    ("下划线标识符", re.compile(r"\b[A-Za-z]+_[A-Za-z_]+\b")),
    ("指标词", re.compile(r"实测|统计|命中|占比|均值|体量|退出码|基准|基线|全量|抽样")),
)

DETAIL_SIGNALS = STRONG_SIGNALS + WEAK_SIGNALS

# 要用户表态的句子即使带数字也得留在眼前（顺序不变），否则等于把决策藏进报告。
DECISION_RE = re.compile(r"等你|要不要|你定|拍板|请示|请确认|待你|等你一句|要我")

_MARK_RE = re.compile(r"^[ \t]*" + re.escape(SPLIT_MARK) + r"[ \t]*$", re.MULTILINE)
_HANZI = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_SENTENCE = re.compile(r"(?<=[。！？；])|\n")


def hanzi_count(text: str) -> int:
    """数汉字。口径写死在这里：判据只认汉字，ASCII 不算。"""
    return len(_HANZI.findall(text or ""))


def detail_signals(text: str) -> list[str]:
    """这一段命中了哪些细节信号（去重保序）。"""
    return [name for name, pattern in DETAIL_SIGNALS if pattern.search(text or "")]


def signal_classes(text: str) -> tuple[int, int]:
    """一段里各命中几个强信号、几个弱信号。"""
    strong = sum(1 for _, pattern in STRONG_SIGNALS if pattern.search(text or ""))
    weak = sum(1 for _, pattern in WEAK_SIGNALS if pattern.search(text or ""))
    return strong, weak


def is_detail(text: str, limit: int = DETAIL_SIGNAL_LIMIT) -> bool:
    """一段是不是「报表」。

    判据：强信号（数字／统计）≥ limit，或强信号一个 + 弱信号一个。
    **只有弱信号不算细节**——路径与文件名是定位信息，不是报表。
    """
    strong, weak = signal_classes(text)
    if strong >= limit:
        return True
    return strong >= 1 and weak >= 1


def split_within(text: str, limit: int = LIMIT_HANZI) -> tuple[str, str]:
    """切成（用户可见, 进报告）两段。

    按空行分段逐段往可见部分装，遇到两种情况就停：装上它会超过汉字上限，
    或者它自己是细节段（命中 ≥2 个细节信号）。停点之后的段落里，含「等你 / 要不要」
    这类待表态句的仍然提回可见部分（顺序不变）——决策不能藏进报告。
    首段自己就超限时按句读贪心装。
    """
    if hanzi_count(text) <= limit and not is_detail(text):
        return text.strip(), ""
    paragraphs = [part for part in re.split(r"\n\s*\n", text.strip()) if part.strip()]
    kept: list[str] = []
    moved: list[str] = []
    used = 0
    for index, part in enumerate(paragraphs):
        cost = hanzi_count(part)
        if index == 0:
            # 首段永远留（不然没有意义段可读）；它自己就超限时按句子贪心装
            if cost <= limit:
                kept.append(part)
                used += cost
                continue
            sentences = [piece for piece in _SENTENCE.split(part) if piece]
            buffer = ""
            for sentence in sentences:
                if hanzi_count(buffer + sentence) > limit:
                    break
                buffer += sentence
            kept.append(buffer.strip())
            rest = part[len(buffer) :].strip()
            used = hanzi_count(buffer)
            if rest:
                moved.append(rest)
            continue
        if is_detail(part) or used + cost > limit:
            # 细节段或装不下的段落挪进流水——**只挪这一段**，不把后面全丢掉。
            # 原先遇到细节段就 break，导致第 2 段是细节时后面所有意义段一起消失。
            moved.append(part)
            continue
        kept.append(part)
        used += cost
    hoisted = [piece for piece in moved if DECISION_RE.search(piece)]
    detail = [piece for piece in moved if not DECISION_RE.search(piece)]
    return "\n\n".join(kept + hoisted).strip(), "\n\n".join(detail).strip()


AUDIT_ROUNDS = 2          # 切完再审计，最多再修两轮


def density_audit(visible: str, detail: str, limit: int = LIMIT_HANZI) -> tuple[bool, str, list[int]]:
    """信息密度审计：切完之后再数一遍可见部分还剩多少细节。

    返回（干不干净, 一句摘要, 需要再切的段落下标）。判「不干净」有两条：
    可见汉字仍超上限；或可见里还有整段命中 ≥2 个细节信号。含待表态句的段落算例外，
    永远不因密度被切走——决策不能藏进流水。
    """
    paragraphs = [part for part in re.split(r"\n\s*\n", visible.strip()) if part.strip()]
    heavy = [
        index
        for index, part in enumerate(paragraphs)
        if len(detail_signals(part)) >= DETAIL_SIGNAL_LIMIT and not DECISION_RE.search(part)
    ]
    exceptions = sum(
        1
        for part in paragraphs
        if len(detail_signals(part)) >= DETAIL_SIGNAL_LIMIT and DECISION_RE.search(part)
    )
    hanzi = hanzi_count(visible)
    clean = not heavy and hanzi <= limit
    summary = (
        f"可见 {hanzi} 汉字 / {len(paragraphs)} 段，流水 {hanzi_count(detail)} 汉字；"
        f"残余细节段 {len(heavy)}，待表态例外 {exceptions}"
    )
    return clean, summary, heavy


def tighten(visible: str, detail: str, heavy: list[int], limit: int = LIMIT_HANZI) -> tuple[str, str]:
    """把审计判为细节的整段挪进流水，必要时再按汉字上限切一次。"""
    paragraphs = [part for part in re.split(r"\n\s*\n", visible.strip()) if part.strip()]
    moved = [paragraphs[index] for index in heavy if index < len(paragraphs)]
    keep = [part for index, part in enumerate(paragraphs) if index not in set(heavy)]
    visible_next = "\n\n".join(keep).strip()
    detail_next = "\n\n".join([detail.strip()] + moved).strip()
    if hanzi_count(visible_next) > limit:
        visible_next, overflow = split_within(visible_next, limit)
        detail_next = "\n\n".join(piece for piece in (detail_next, overflow) if piece).strip()
    return visible_next, detail_next


def _token_from_env_file() -> str:
    """进程环境没带令牌时，从 ~/.hermes/.env 兜底读一枚（hermes 的凭据文件）。"""
    path = Path(os.path.expanduser("~/.hermes/.env"))
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith(TOKEN_ENV + "="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


_version_checked = False


def check_cli_version() -> None:
    """对一次表：装着的 qtcloud-work 与插件钉的版本一致吗。只记警告，不拦写入。"""
    global _version_checked
    if _version_checked:
        return
    _version_checked = True
    done = _work_cli("--version")
    got = (done.stdout or done.stderr or "").strip()
    if done.returncode != 0:
        logger.warning("qtcloud-work CLI 不可用（%s）：%s", WORK_CLI, got[:200])
        return
    expected = f"qtcloud-work {WORK_CLI_VERSION}"
    if got != expected:
        logger.warning(
            "qtcloud-work CLI 版本漂了：装着 %r，插件钉的是 %r（换版本要同批改插件）", got, expected
        )


def _work_cli(*args: str, timeout: int = 60) -> subprocess.CompletedProcess[str]:
    """跑一发 qtcloud-work CLI。令牌走环境；进程没带就从 ~/.hermes/.env 补。"""
    env = dict(os.environ)
    if not env.get(TOKEN_ENV):
        token = _token_from_env_file()
        if token:
            env[TOKEN_ENV] = token
    return subprocess.run(
        [WORK_CLI, *args],
        capture_output=True, text=True, timeout=timeout, check=False, env=env,
    )


def artifact_name(session_id: str, *, today: dt.date | None = None) -> str:
    """当天该会话流水在类别 journal 下的产物名。"""
    day = today or dt.datetime.now().astimezone().date()
    safe_id = re.sub(r"[^A-Za-z0-9_.-]", "_", session_id or "unknown")
    short = safe_id.split("_")[-1] or safe_id       # 会话 id 的后 8 位，和手写流水件同名
    return f"{day.isoformat()}-session-{short}.md"


def read_artifact(name: str) -> tuple[str, str]:
    """读回云上产物，返回（正文, ETag）。没有或读不到时回空串，当作新文件。"""
    check_cli_version()
    done = _work_cli(
        "artifact", "get", f"{JOURNAL_CATEGORY}/{name}", "--workspace", JOURNAL_WORKSPACE, "--json"
    )
    if done.returncode != 0:
        logger.warning(
            "artifact read failed (%s): %s", name, (done.stderr or done.stdout or "").strip()[:200]
        )
        return "", ""
    try:
        data = (json.loads(done.stdout) or {}).get("data") or {}
    except ValueError:
        logger.warning("artifact read returned non-JSON (%s)", name)
        return "", ""
    content = data.get("content") or ""
    etag = str(data.get("etag") or "").strip('"')
    logger.info("artifact read ok (%s): %d chars, etag %s", name, len(content), etag[:8] or "-")
    return content, etag


def write_artifact(name: str, text: str, etag: str = "") -> bool:
    """整份写回云上产物；带 ETag 做乐观锁。返回写没写成。"""
    check_cli_version()
    tmpdir = tempfile.mkdtemp(prefix="qtfounder-report-")
    local = Path(tmpdir) / "object.md"
    try:
        local.write_text(text, encoding="utf-8")
        args = [
            "artifact", "update", f"{JOURNAL_CATEGORY}/{name}", str(local),
            "--workspace", JOURNAL_WORKSPACE,
        ]
        if etag:
            args += ["--if-match", etag]
        done = _work_cli(*args)
        if done.returncode != 0:
            logger.warning(
                "artifact write failed (%s): %s", name, (done.stderr or done.stdout or "").strip()[:200]
            )
            return False
        logger.info("artifact written via qtcloud-work CLI (%s): %d chars", name, len(text))
        return True
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("artifact write error (%s): %s", name, exc)
        return False
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def report_key(session_id: str, *, today: dt.date | None = None) -> str:
    """当天该会话流水在桶里的对象键（不含桶名）。写入走 CLI 的产物命令，不直接碰桶。"""
    return (
        f"workspaces/{JOURNAL_WORKSPACE}/categories/{JOURNAL_CATEGORY}"
        f"/artifacts/{artifact_name(session_id, today=today)}"
    )


def report_uri(session_id: str, *, today: dt.date | None = None) -> str:
    """桶视角的落点（`oss://…`）。**只给调试用**，回复里不再出现——它让人以为插件在直接写桶。"""
    return f"oss://{OSS_BUCKET}/{report_key(session_id, today=today)}"


def report_locator(session_id: str, *, today: dt.date | None = None) -> str:
    """回复里给用户的定位串——办公云口径：平台 · 工作空间 · 类别 · 文件。

    四个词一个不省：少平台就不知道是哪家云上的东西，少工作空间或类别就回查不了。
    取回：`qtcloud-work artifact get <类别>/<产物名> --workspace <工作空间>`。
    """
    return (
        f"{OFFICE_CLOUD} · 工作空间 {JOURNAL_WORKSPACE} · 类别 {JOURNAL_CATEGORY}"
        f" · 文件 {artifact_name(session_id, today=today)}"
    )


# 兼容旧名字：外面（含调试脚本）按 report_path 调的地方不至于断。
report_path = report_uri


def append_report(session_id: str, detail: str, *, turn_id: str = "", note: str = "") -> str:
    """把细节追加进当天该会话的流水对象。返回给用户看的定位串（CLI 口径，不是 oss:// 桶键）。

    读回旧对象 → 补上这一轮 → 整份传回；读不到就当新文件，顺手写上抬头。
    """
    name = artifact_name(session_id)
    stamp = dt.datetime.now().astimezone().strftime("%H:%M:%S")
    lines = [f"\n## {stamp} 轮次 {turn_id or '—'}" + (f" · {note}" if note else ""), ""]
    body = detail.strip()
    if body:
        lines.append(body)
    head = (
        f"# 会话流水 {session_id}\n\n"
        f"用户看「意义」，这里的轮次细节供回查。生成器：qtfounder-report 插件；"
        f"提炼稿见同日 `<日期>.md`。\n"
    )
    existing, etag = read_artifact(name)
    content = existing if existing.strip() else head
    if not write_artifact(name, content + "\n".join(lines) + "\n", etag) and etag:
        # 乐观锁冲突（别处刚写过这份）：重读一回补上这一轮再写一次
        existing, etag = read_artifact(name)
        content = existing if existing.strip() else head
        write_artifact(name, content + "\n".join(lines) + "\n", etag)
    return report_locator(session_id)


CARD_MARKERS = ("角色", "输入", "输出", "约束")


def is_judgment_card(text: str) -> bool:
    """四段判断卡：一段回复里四个词都在。这类回复整条可见，不切。

    用户要的是「先看见判断、能当场纠」——卡被密度审计切走就等于没给。
    """
    body = text or ""
    return all(marker in body for marker in CARD_MARKERS)


def _first_paragraph(text: str) -> tuple[str, str]:
    """切成（首段, 其余）。首段按空行分。保留给外部调试用。"""
    stripped = text.strip()
    parts = re.split(r"\n\s*\n", stripped, maxsplit=1)
    head = parts[0].strip()
    tail = parts[1].strip() if len(parts) > 1 else stripped
    return head, tail


def on_transform_llm_output(response_text=None, session_id="", turn_id="", **_kwargs):
    """返回替换文本或 None（None = 不改）。用户可见部分只留意义段。"""
    text = response_text if isinstance(response_text, str) else ""
    if not text:
        return None
    if KEEP_ALL_MARK in text:
        return text.replace(KEEP_ALL_MARK, "").rstrip()
    if is_judgment_card(text):
        # 四段判断卡整条放行：切走等于把判断藏起来，用户就没得纠了
        logger.info("judgment card passed through whole")
        return None
    if not TRIM_ENABLED:
        # 裁剪关闭（默认）：用户看全文，整条照抄进流水。显式的 <!--report--> 仍然照标记切。
        try:
            if SPLIT_MARK in text:
                head, _, tail = text.partition(SPLIT_MARK)
                if tail.strip():
                    path = append_report(session_id, tail.strip(), turn_id=turn_id, note="裁剪关闭：标记后段入流水")
                    return f"{head.strip()}\n\n细节在流水：`{path}`"
                return head.strip() or None
            append_report(session_id, text.strip(), turn_id=turn_id, note="裁剪关闭：整条入流水")
        except OSError as exc:
            logger.warning("report write failed (trim off): %s", exc)
        return None
    try:
        # 标记认「任意位置」，不要求独占一行：写成行内 `意义<!--report-->细节` 也照切
        marked = SPLIT_MARK in text
        if marked:
            head, _, tail = text.partition(SPLIT_MARK)
            head, tail = head.strip(), tail.strip()
        else:
            head, tail = text.strip(), ""
        visible, overflow = split_within(head)
        detail = "\n\n".join(piece for piece in (overflow, tail) if piece).strip()

        # 信息密度审计：切完再数一遍可见部分，不干净就收紧，最多两轮
        audit_notes: list[str] = []
        clean, summary, heavy = density_audit(visible, detail)
        audit_notes.append(summary)
        rounds = 0
        while not clean and rounds < AUDIT_ROUNDS:
            candidate_visible, candidate_detail = tighten(visible, detail, heavy)
            if not hanzi_count(candidate_visible):
                # 收紧会把整条回复搬空（全篇都是细节）——宁可留原文，也不给用户一句空话
                audit_notes.append("收紧会让可见部分变空，保留原样")
                break
            visible, detail = candidate_visible, candidate_detail
            rounds += 1
            clean, summary, heavy = density_audit(visible, detail)
            audit_notes.append(summary)

        if not detail:
            # 没有可搬的细节：要么本来就干净，要么整条都是细节（无可留的意义段）。
            # 后者发不出去更好的东西，但必须留痕——下一轮我就该改写法，而不是让它静默通过。
            if not marked and is_detail(text):
                signals = "、".join(detail_signals(text))
                logger.warning("whole reply is detail, no meaning paragraph: %s", signals)
                append_report(
                    session_id,
                    f"审计告警：这一轮整条回复都是细节（命中 {signals}），没有可留的意义段，按原文发出。",
                    turn_id=turn_id,
                    note="信息密度审计 整条为细节",
                )
            return text.rstrip() if marked else None
        reason = "" if marked else "未打标记、细节段自动移入"
        note = "；".join(
            piece for piece in (reason, "信息密度审计 " + " | ".join(audit_notes)) if piece
        )
        if not clean:
            logger.warning("density still dirty after %s round(s): %s", rounds, audit_notes[-1])
        path = append_report(
            session_id,
            detail,
            turn_id=turn_id,
            note=note,
        )
        if not marked:
            logger.warning("detail paragraphs moved to %s (%s)", report_uri(session_id), detail_signals(detail))
        return f"{visible}\n\n细节（数字、验证、清单）在流水：`{path}`"
    except OSError as exc:  # 报告写不出去就别动用户看到的文字
        logger.warning("report write failed: %s", exc)
        return None
    return None


def on_session_end(session_id="", completed=None, failed=None, interrupted=None, **_kwargs):
    """每轮结束：给当天流水补一行结束语。云上还没有这个对象就什么都不做。"""
    name = artifact_name(session_id or "")
    existing, etag = read_artifact(name)
    if existing.strip():
        state = "完成" if completed else "失败" if failed else "中断" if interrupted else "结束"
        stamp = dt.datetime.now().astimezone().strftime("%H:%M:%S")
        write_artifact(name, f"{existing}\n_轮次结束 {stamp}（{state}）_\n", etag)


def register(ctx):
    ctx.register_hook("transform_llm_output", on_transform_llm_output)
    ctx.register_hook("on_session_end", on_session_end)
