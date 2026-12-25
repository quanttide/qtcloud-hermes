"""候选会话挑选。

INTENT:
  核心目标:    从 Hermes 状态库只读查出哪些会话该导出
  边界:        只查询，不导出、不写盘
  约束:        口径 = 会话 id 前缀匹配 或 最后活跃落在本地日期窗口；默认排除已归档与隐藏
  已知假设:    时间戳是 Unix 秒；state.db 以只读方式打开，不参与 Hermes 的事务
  不确定性:    state.db schema 是 Hermes 私有实现，字段变动在此同步
"""

from __future__ import annotations

import datetime as dt
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from .paths import DEFAULT_SOURCE, STATE_DB

BASE_SQL = """
SELECT s.id, s.source, s.title, s.chat_type, s.started_at, s.last_activity_at,
       s.message_count, s.archived
FROM sessions s
WHERE s.hidden = 0
"""


@dataclass(frozen=True)
class Candidate:
    """一个待导出的会话。"""

    id: str
    source: str
    title: str | None
    chat_type: str | None
    started_at: float
    message_count: int
    archived: bool

    @property
    def display_title(self) -> str:
        return self.title or "(未命名)"

    @property
    def local_date(self) -> dt.date:
        return dt.datetime.fromtimestamp(self.started_at).astimezone().date()

    @property
    def stem(self) -> str:
        """归档文件名主干：<YYYY-MM-DD>-<会话id>。"""
        return f"{self.local_date.isoformat()}-{self.id}"


def day_window(day: dt.date, *, tz: dt.tzinfo | None = None) -> tuple[float, float]:
    """本地日期 -> [起点, 终点) 的 Unix 秒区间。tz 缺省时按本机时区解释。"""
    start = dt.datetime.combine(day, dt.time.min, tzinfo=tz).timestamp()
    end = dt.datetime.combine(day + dt.timedelta(days=1), dt.time.min, tzinfo=tz).timestamp()
    return start, end


def list_candidates(
    day: dt.date | None = None,
    *,
    session_ids: list[str] | None = None,
    source: str = DEFAULT_SOURCE,
    include_archived: bool = False,
    db_path: Path = STATE_DB,
) -> list[Candidate]:
    """查候选会话：给了 session_ids 就按前缀取，否则按 day 的最后活跃窗口取。"""
    sql = BASE_SQL
    params: list[object] = []
    if source:
        sql += " AND s.source = ?"
        params.append(source)
    if not include_archived:
        sql += " AND s.archived = 0"
    if session_ids:
        placeholders = " OR ".join("s.id LIKE ?" for _ in session_ids)
        sql += f" AND ({placeholders})"
        params.extend(f"{sid}%" for sid in session_ids)
    else:
        target = day or dt.datetime.now().astimezone().date()
        start, end = day_window(target)
        sql += " AND s.last_activity_at >= ? AND s.last_activity_at < ?"
        params.extend([start, end])
    sql += " ORDER BY s.started_at"

    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()
    return [
        Candidate(
            id=row[0],
            source=row[1],
            title=row[2],
            chat_type=row[3],
            started_at=float(row[4]),
            message_count=int(row[6] or 0),
            archived=bool(row[7]),
        )
        for row in rows
    ]
