"""校核日志包领域服务。

解决的问题：探方发掘日志会随补正变化，送田野报告校核时无法确认先前下载的
是哪一班、哪一轮内容。本服务把「下载班次 → 分段下载快照 → 同轮校核包 →
送审回执」整条链路固化下来：

* 下载班次（shift）由 探方 + 发掘日期 + 班次（夜/白班）唯一确定，班内分
  段（首段 S1 / 后半段 S2）；清单严格按探方过滤，邻探方同晚记录只作
  excluded_neighbors 审计展示，绝不进入包内清单。
* 日志补正产生新的「轮次」（round），每一次成功下载都把当时的记录、发现
  件数、更正说明冻结成带 sha256 哈希的不可变快照（DownloadBatch）。
* 校核包（ReviewPackage）只允许合并同一轮的下载段；跨轮合并直接拒绝
  （ROUND_MISMATCH）。包内件数来自冻结快照，不随日志后续补正改变。
* 田野报告送校核接口（report-submissions）把报告与校核包、下载班次绑定，
  生成当次回执（Receipt）。回执冻结「实际采用件数」与补轮/补段清单；
  接收者日后凭回执号/包号可回查。
* 传输失败只记录 failed 下载尝试（无快照、件数为 None/未知），任何聚合
  都不会把它显示成 0 件。
* 班次状态区分 empty（本班确无工作记录）与 download_incomplete /
  transfer_failed（有记录但下载未完成/传输失败）。
* 已校核旧包保留原件数与班次索引，可按班次 + 原件数查回；同一包号隔天
  仍可做完整性复核（recheck）。

持久化使用与内存仓库同一个 SQLite 文件中的独立表，服务重启后仍可回查。
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from app.store import store


# ---------------------------------------------------------------------------
# 常量与工具
# ---------------------------------------------------------------------------

SHIFT_ALIASES = {
    "night": "night", "nights": "night", "夜班": "night", "夜班": "night",
    "evening": "night",
    "day": "day", "days": "day", "白班": "day", "日班": "day", "白天班": "day",
}
SHIFT_NAMES = {"night": "夜班", "day": "白班"}

SEGMENT_ALIASES = {
    "S1": "S1", "s1": "S1", "first": "S1", "seg1": "S1",
    "首段": "S1", "第一段": "S1", "前段": "S1",
    "S2": "S2", "s2": "S2", "second": "S2", "seg2": "S2",
    "后半段": "S2", "后段": "S2", "第二段": "S2",
}
SEGMENT_NAMES = {"S1": "首段", "S2": "后半段"}

DEFAULT_PLAN: list[dict[str, str]] = [
    {"code": "S1", "name": "首段"},
    {"code": "S2", "name": "后半段"},
]

# 结构化件数字段之外，从「重要发现」文本兜底解析 “陶片2件 / 陶片 2 件”。
PIECE_TEXT_RE = re.compile(r"([一-龥A-Za-z]{1,10}?)\s*(\d+)\s*件")
# 文本里常见的动词/前缀，解析出的名称需要剥掉。
NAME_PREFIX_NOISE = ("出土完整", "出土", "发现", "采集", "清理出", "带有", "含")


class ReviewError(Exception):
    """领域校验错误；router 层转成 HTTP 响应。"""

    def __init__(self, code: str, message: str, http_status: int = 400,
                 details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.details = details or {}


def now_iso(occurred_at: str | None = None) -> str:
    if occurred_at:
        return occurred_at
    return datetime.now().replace(microsecond=0).isoformat()


def shift_key(trench: str, date: str, shift_code: str) -> str:
    return f"{str(trench).strip()}|{str(date).strip()}|{shift_code}"


def trench_slug(trench: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "", str(trench)).upper()


def date_compact(date: str) -> str:
    return re.sub(r"[^0-9]", "", str(date))


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_hex(obj: Any) -> str:
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


def normalize_shift(value: str | None) -> str:
    code = SHIFT_ALIASES.get(str(value or "").strip())
    if not code:
        raise ReviewError("BAD_SHIFT", f"未知班次：{value!r}（支持 night/夜班、day/白班）")
    return code


def normalize_segment(value: str | None) -> str:
    code = SEGMENT_ALIASES.get(str(value or "").strip())
    if not code:
        raise ReviewError("BAD_SEGMENT", f"未知段次：{value!r}（支持 S1/首段、S2/后半段、ALL/整班）")
    return code


def extract_counts(entry: dict[str, Any]) -> dict[str, int]:
    """从一条日志记录提取发现件数：优先结构化 findings，其次解析文本。

    返回 {发现物名称: 件数}。解析失败不臆造 0——没有可用计数就不出现该键。
    """
    counts: dict[str, int] = {}
    findings = entry.get("findings")
    if isinstance(findings, list):
        for item in findings:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or item.get("名称") or "").strip()
            raw_count = item.get("count", item.get("件数"))
            try:
                count = int(raw_count)
            except (TypeError, ValueError):
                continue
            if name and count > 0:
                counts[name] = counts.get(name, 0) + count
    if not counts:
        text = str(entry.get("重要发现", "") or "")
        for match in PIECE_TEXT_RE.finditer(text):
            name = match.group(1)
            for noise in NAME_PREFIX_NOISE:
                if name.startswith(noise) and len(name) > len(noise):
                    name = name[len(noise):]
            name = name.strip("的了，,、 ")
            if not name:
                continue
            count = int(match.group(2))
            if count > 0:
                counts[name] = counts.get(name, 0) + count
    return counts


def unit_breakdown(entry: dict[str, Any]) -> list[dict[str, Any]]:
    """结构化发现的单位明细，供回执区分 件/块/处。"""
    out: list[dict[str, Any]] = []
    findings = entry.get("findings")
    if isinstance(findings, list):
        for item in findings:
            if isinstance(item, dict):
                try:
                    count = int(item.get("count", item.get("件数")))
                except (TypeError, ValueError):
                    continue
                out.append({
                    "name": str(item.get("name") or item.get("名称") or "发现物"),
                    "count": count,
                    "unit": str(item.get("unit") or item.get("单位") or "件"),
                })
    return out


# ---------------------------------------------------------------------------
# 服务
# ---------------------------------------------------------------------------

class ReviewPackageService:
    """校核日志包领域服务（单例见模块末尾 review_service）。"""

    def __init__(self, db_path: Path | str | None = None):
        self.path = Path(db_path) if db_path else store.path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_tables()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_tables(self) -> None:
        with self._conn() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS rp_shifts (
                    shift_key TEXT PRIMARY KEY,
                    trench TEXT NOT NULL,
                    log_date TEXT NOT NULL,
                    shift_code TEXT NOT NULL,
                    shift_name TEXT NOT NULL,
                    current_round INTEGER NOT NULL DEFAULT 1,
                    plan_json TEXT NOT NULL,
                    round_notes_json TEXT NOT NULL DEFAULT '[]',
                    opened_by TEXT DEFAULT '',
                    opened_by_name TEXT DEFAULT '',
                    opened_at TEXT DEFAULT '',
                    updated_at TEXT DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS rp_downloads (
                    batch_no TEXT PRIMARY KEY,
                    shift_key TEXT NOT NULL,
                    trench TEXT NOT NULL,
                    log_date TEXT NOT NULL,
                    shift_code TEXT NOT NULL,
                    segment_code TEXT NOT NULL,
                    segment_name TEXT NOT NULL,
                    log_round INTEGER NOT NULL,
                    seq INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL,
                    operator_id TEXT DEFAULT '',
                    operator_name TEXT DEFAULT '',
                    error TEXT DEFAULT '',
                    manifest_json TEXT,
                    counts_json TEXT,
                    unit_counts_json TEXT,
                    piece_total INTEGER,
                    manifest_hash TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_rp_dl_shift ON rp_downloads(shift_key);
                CREATE TABLE IF NOT EXISTS rp_packages (
                    package_no TEXT PRIMARY KEY,
                    shift_key TEXT NOT NULL,
                    trench TEXT NOT NULL,
                    log_date TEXT NOT NULL,
                    shift_code TEXT NOT NULL,
                    shift_name TEXT NOT NULL,
                    log_round INTEGER NOT NULL,
                    segments_json TEXT NOT NULL,
                    batch_nos_json TEXT NOT NULL,
                    manifest_json TEXT NOT NULL,
                    counts_json TEXT NOT NULL,
                    unit_counts_json TEXT NOT NULL,
                    piece_total INTEGER NOT NULL DEFAULT 0,
                    manifest_hash TEXT NOT NULL,
                    completeness TEXT NOT NULL,
                    missing_segments_json TEXT NOT NULL,
                    round_notes_json TEXT NOT NULL DEFAULT '[]',
                    created_by TEXT DEFAULT '',
                    created_by_name TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    review_status TEXT NOT NULL DEFAULT '待校核',
                    reviewed_by TEXT DEFAULT '',
                    reviewed_by_name TEXT DEFAULT '',
                    reviewed_at TEXT DEFAULT '',
                    review_note TEXT DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_rp_pkg_shift ON rp_packages(shift_key);
                CREATE TABLE IF NOT EXISTS rp_receipts (
                    receipt_no TEXT PRIMARY KEY,
                    package_no TEXT NOT NULL,
                    shift_key TEXT NOT NULL,
                    report_id INTEGER,
                    report_code TEXT DEFAULT '',
                    submitter_id TEXT DEFAULT '',
                    submitter_name TEXT DEFAULT '',
                    decision TEXT NOT NULL,
                    can_proceed INTEGER NOT NULL,
                    receipt_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_rp_rcpt_pkg ON rp_receipts(package_no);
                CREATE INDEX IF NOT EXISTS idx_rp_rcpt_report ON rp_receipts(report_code);
                CREATE TABLE IF NOT EXISTS rp_rechecks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    package_no TEXT NOT NULL,
                    checked_by TEXT DEFAULT '',
                    checked_at TEXT NOT NULL,
                    integrity_ok INTEGER NOT NULL,
                    detail_json TEXT NOT NULL
                );
                """
            )

    # ---- 基础读写 ---------------------------------------------------------

    @staticmethod
    def _loads(value: str | None, default: Any) -> Any:
        if not value:
            return default
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return default

    def _get_shift_row(self, key: str) -> sqlite3.Row | None:
        with self._conn() as db:
            return db.execute(
                "SELECT * FROM rp_shifts WHERE shift_key=?", (key,)
            ).fetchone()

    def get_shift(self, key: str) -> dict[str, Any] | None:
        row = self._get_shift_row(key)
        return self._shift_to_dict(row) if row else None

    @staticmethod
    def _shift_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "shift_key": row["shift_key"],
            "trench": row["trench"],
            "date": row["log_date"],
            "shift_code": row["shift_code"],
            "shift_name": row["shift_name"],
            "current_round": row["current_round"],
            "plan": json.loads(row["plan_json"]),
            "round_notes": json.loads(row["round_notes_json"] or "[]"),
            "opened_by": row["opened_by"],
            "opened_by_name": row["opened_by_name"],
            "opened_at": row["opened_at"],
            "updated_at": row["updated_at"],
        }

    def _upsert_shift(self, session: dict[str, Any]) -> None:
        with self._conn() as db:
            db.execute(
                """
                INSERT INTO rp_shifts (shift_key, trench, log_date, shift_code,
                    shift_name, current_round, plan_json, round_notes_json,
                    opened_by, opened_by_name, opened_at, updated_at)
                VALUES (:shift_key, :trench, :date, :shift_code, :shift_name,
                    :current_round, :plan_json, :round_notes_json,
                    :opened_by, :opened_by_name, :opened_at, :updated_at)
                ON CONFLICT(shift_key) DO UPDATE SET
                    current_round=excluded.current_round,
                    plan_json=excluded.plan_json,
                    round_notes_json=excluded.round_notes_json,
                    opened_by=excluded.opened_by,
                    opened_by_name=excluded.opened_by_name,
                    opened_at=excluded.opened_at,
                    updated_at=excluded.updated_at
                """,
                {
                    **session,
                    "plan_json": json.dumps(session["plan"], ensure_ascii=False),
                    "round_notes_json": json.dumps(session.get("round_notes", []),
                                                    ensure_ascii=False),
                },
            )

    # ---- 班次范围与清单 ---------------------------------------------------

    @staticmethod
    def _row_matches_shift(row: dict[str, Any], date: str, shift_code: str) -> bool:
        if str(row.get("发掘日期", "")).strip() != str(date).strip():
            return False
        row_shift = str(row.get("班次代码") or row.get("shift") or "").strip()
        row_label = str(row.get("班次") or "").strip()
        return (
            row_shift == shift_code
            or SHIFT_ALIASES.get(row_shift) == shift_code
            or row_label == SHIFT_NAMES[shift_code]
            or row_label == shift_code
        )

    def scope_rows(self, trench: str, date: str, shift_code: str) -> list[dict[str, Any]]:
        """严格按 探方+日期+班次 取本班日志；邻探方记录不会进入。"""
        trench = str(trench).strip()
        return [
            r for r in store.rows("daily_journal")
            if str(r.get("所属探方", "")).strip() == trench
            and self._row_matches_shift(r, date, shift_code)
        ]

    def neighbor_rows(self, trench: str, date: str, shift_code: str) -> list[dict[str, Any]]:
        """同一晚、同一班次但属于邻探方的记录（仅用于隔离审计展示）。"""
        trench = str(trench).strip()
        out = []
        for r in store.rows("daily_journal"):
            if str(r.get("所属探方", "")).strip() == trench:
                continue
            if self._row_matches_shift(r, date, shift_code):
                out.append(r)
        return out

    @staticmethod
    def _segment_code_of(row: dict[str, Any]) -> str:
        raw = str(row.get("段次代码") or row.get("segment") or row.get("段次") or "").strip()
        return SEGMENT_ALIASES.get(raw, "S1") if raw else "S1"

    def _project(self, row: dict[str, Any], log_round: int, segment_code: str) -> dict[str, Any]:
        """冻结到下载快照里的单条日志投影（只保留校核所需字段）。"""
        return {
            "journal_id": row["id"],
            "trench": row.get("所属探方"),
            "date": row.get("发掘日期"),
            "shift": row.get("班次") or SHIFT_NAMES.get(
                normalize_shift(row.get("班次代码") or "night"), "夜班"),
            "segment_code": segment_code,
            "segment_name": SEGMENT_NAMES.get(segment_code, segment_code),
            "work": row.get("工作内容"),
            "finding_text": row.get("重要发现"),
            "findings": row.get("findings") or [],
            "counts": extract_counts(row),
            "unit_counts": unit_breakdown(row),
            "recorder": row.get("记录人"),
            "staff": row.get("到场人员"),
            "note": row.get("备注说明"),
            "entry_revision": int(row.get("revision", 1) or 1),
            "log_round": log_round,
        }

    # ---- 打开/建班 --------------------------------------------------------

    def open_shift(self, *, trench: str, date: str, shift: str = "night",
                   operator_id: str = "", operator_name: str = "",
                   occurred_at: str | None = None) -> dict[str, Any]:
        trench = str(trench).strip()
        date = str(date).strip()
        code = normalize_shift(shift)
        key = shift_key(trench, date, code)
        ts = now_iso(occurred_at)
        session = self.get_shift(key)
        if session is None:
            session = {
                "shift_key": key, "trench": trench, "date": date,
                "shift_code": code, "shift_name": SHIFT_NAMES[code],
                "current_round": 1,
                "plan": [dict(s) for s in DEFAULT_PLAN],
                "round_notes": [
                    {"round": 1, "at": ts, "recorder_id": operator_id,
                     "recorder": operator_name or "编写员",
                     "note": f"{SHIFT_NAMES[code]}导出建立，班内分首段、后半段下载",
                     "changes": []}
                ],
                "opened_by": operator_id, "opened_by_name": operator_name,
                "opened_at": ts, "updated_at": ts,
            }
            self._upsert_shift(session)
        else:
            session["updated_at"] = ts
            if operator_id and not session.get("opened_by"):
                session["opened_by"] = operator_id
                session["opened_by_name"] = operator_name
            self._upsert_shift(session)
        return self.shift_view(trench=trench, date=date, shift=code)

    # ---- 班次视图（状态机 + 隔离审计） ------------------------------------

    def shift_view(self, *, trench: str, date: str, shift: str = "night") -> dict[str, Any]:
        trench = str(trench).strip()
        date = str(date).strip()
        code = normalize_shift(shift)
        key = shift_key(trench, date, code)
        session = self.get_shift(key)
        plan = session["plan"] if session else [dict(s) for s in DEFAULT_PLAN]
        current_round = session["current_round"] if session else 1

        rows = self.scope_rows(trench, date, code)
        roster = [
            self._project(r, int(r.get("revision", 1) or 1), self._segment_code_of(r))
            for r in sorted(rows, key=lambda r: (self._segment_code_of(r), r["id"]))
        ]
        live_counts: dict[str, int] = {}
        for item in roster:
            for name, count in item["counts"].items():
                live_counts[name] = live_counts.get(name, 0) + count

        neighbors = [
            {
                "journal_id": r["id"], "trench": r.get("所属探方"),
                "segment": r.get("段次") or SEGMENT_NAMES.get(self._segment_code_of(r)),
                "work": r.get("工作内容"), "finding_text": r.get("重要发现"),
                "counts": extract_counts(r), "recorder": r.get("记录人"),
            }
            for r in sorted(self.neighbor_rows(trench, date, code), key=lambda r: r["id"])
        ]

        batches = self.list_batches(shift_key=key)
        segment_states: list[dict[str, Any]] = []
        for seg in plan:
            code_seg = seg["code"]
            seg_batches = [b for b in batches if b["segment_code"] == code_seg]
            latest = seg_batches[-1] if seg_batches else None
            latest_success = next(
                (b for b in reversed(seg_batches) if b["status"] == "succeeded"), None
            )
            seg_rows = [r for r in rows if self._segment_code_of(r) == code_seg]
            if latest is None:
                state = "not_downloaded"
            elif latest["status"] == "failed":
                state = "transfer_failed"
            else:
                state = "downloaded"
            segment_states.append({
                "segment_code": code_seg,
                "segment_name": seg["name"],
                "work_records": len(seg_rows),
                "state": state,
                "latest_batch_no": latest["batch_no"] if latest else None,
                "latest_status": latest["status"] if latest else None,
                "latest_error": latest.get("error") or None if latest else None,
                "latest_round": latest["log_round"] if latest else None,
                "latest_succeeded_batch_no": latest_success["batch_no"] if latest_success else None,
                # 失败/未下载时件数为 None（未知），绝不是 0
                "downloaded_counts": latest_success["counts"] if latest_success else None,
                "downloaded_piece_total": latest_success["piece_total"] if latest_success else None,
                "attempts": len(seg_batches),
            })

        has_work = len(rows) > 0
        failed_segments = [s["segment_code"] for s in segment_states
                           if s["state"] == "transfer_failed"]
        missing_segments = [s["segment_code"] for s in segment_states
                            if s["state"] == "not_downloaded"]
        covered = [s for s in segment_states if s["state"] == "downloaded"]
        stale_segments = [
            s["segment_code"] for s in covered if s["latest_round"] < current_round
        ]

        if not has_work:
            state = "empty"  # 本班确无工作记录
        elif failed_segments:
            state = "transfer_failed"  # 下载传输失败，不能按零记录处理
        elif missing_segments or len(covered) < len(plan):
            state = "download_incomplete"  # 有记录但下载没完成
        else:
            state = "download_complete"

        round_state = "stale" if stale_segments else "current"
        return {
            "ok": True,
            "shift_key": key,
            "trench": trench,
            "date": date,
            "shift_code": code,
            "shift_name": SHIFT_NAMES[code],
            "session_exists": session is not None,
            "opened_by": session["opened_by"] if session else "",
            "opened_by_name": session["opened_by_name"] if session else "",
            "opened_at": session["opened_at"] if session else None,
            "current_round": current_round,
            "round_notes": session["round_notes"] if session else [],
            "state": state,
            "state_label": {
                "empty": "空班：本班次没有任何工作记录",
                "download_incomplete": "下载未完成：仍有段次未成功下载",
                "transfer_failed": "传输失败：存在失败的下载尝试，件数未知，不得计为零",
                "download_complete": "下载完成：计划段次均有成功快照",
            }[state],
            "has_work_records": has_work,
            "download_completed": state == "download_complete",
            "round_state": round_state,
            "stale_segments": stale_segments,
            "missing_segments": missing_segments,
            "failed_segments": failed_segments,
            "plan": plan,
            "segments": segment_states,
            "roster": roster,
            "live_counts": live_counts,
            "excluded_neighbors": neighbors,
            "exclusion_rule": f"清单仅保留 所属探方={trench} 且 发掘日期={date} 且 班次={SHIFT_NAMES[code]} 的记录；"
                             f"邻探方同晚记录 {len(neighbors)} 条已排除",
        }

    # ---- 补正（日志轮次） -------------------------------------------------

    def correct_journal(self, *, journal_id: int, note: str,
                        recorder_id: str = "", recorder_name: str = "记录员",
                        finding_counts: list[dict[str, Any]] | None = None,
                        finding_text: str | None = None,
                        occurred_at: str | None = None) -> dict[str, Any]:
        entry = store.find("daily_journal", int(journal_id))
        if entry is None:
            raise ReviewError("JOURNAL_NOT_FOUND", f"日志记录 {journal_id} 不存在", 404)
        if not str(note or "").strip():
            raise ReviewError("CORRECTION_NOTE_REQUIRED", "补正必须填写更正说明")

        trench = str(entry.get("所属探方", "")).strip()
        date = str(entry.get("发掘日期", "")).strip()
        shift_code = normalize_shift(
            entry.get("班次代码") or entry.get("班次") or entry.get("shift") or "night"
        )
        key = shift_key(trench, date, shift_code)
        session = self.get_shift(key)
        if session is None:
            session = self.open_shift(
                trench=trench, date=date, shift=shift_code,
                operator_id=recorder_id, operator_name=recorder_name,
                occurred_at=occurred_at,
            )
        new_round = int(session["current_round"]) + 1
        ts = now_iso(occurred_at)

        changes: list[dict[str, Any]] = []
        with store.edit("daily_journal"):
            rows = store.rows("daily_journal")
            target = next((r for r in rows if r["id"] == int(journal_id)), None)
            if target is None:
                raise ReviewError("JOURNAL_NOT_FOUND", f"日志记录 {journal_id} 不存在", 404)
            history = target.setdefault("revision_history", [])
            if not history:
                history.append({
                    "round": 1,
                    "at": target.get("记录时间") or target.get("updated_at") or "",
                    "recorder_id": target.get("记录人_id", ""),
                    "recorder": target.get("记录人", "记录员"),
                    "note": target.get("初记说明", "夜班初记"),
                    "data": {
                        "重要发现": target.get("重要发现"),
                        "findings": target.get("findings") or [],
                    },
                })
            if finding_counts is not None:
                new_findings = [
                    {
                        "name": str(c.get("name") or c.get("名称") or "发现物").strip(),
                        "count": int(c.get("count", c.get("件数"))),
                        "unit": str(c.get("unit") or c.get("单位") or "件"),
                    }
                    for c in finding_counts
                ]
                changes.append({
                    "field": "findings", "from": target.get("findings") or [],
                    "to": new_findings,
                })
                target["findings"] = new_findings
            if finding_text is not None:
                changes.append({
                    "field": "重要发现", "from": target.get("重要发现"),
                    "to": finding_text,
                })
                target["重要发现"] = finding_text
            target["revision"] = new_round
            history.append({
                "round": new_round, "at": ts,
                "recorder_id": recorder_id, "recorder": recorder_name,
                "note": note, "changes": changes,
                "data": {
                    "重要发现": target.get("重要发现"),
                    "findings": target.get("findings") or [],
                },
            })

        session = self.get_shift(key) or session
        session["current_round"] = new_round
        session.setdefault("round_notes", []).append({
            "round": new_round, "at": ts,
            "recorder_id": recorder_id, "recorder": recorder_name,
            "note": note, "changes": changes,
        })
        session["updated_at"] = ts
        self._upsert_shift(session)

        updated = store.find("daily_journal", int(journal_id))
        return {
            "ok": True,
            "journal_id": int(journal_id),
            "shift_key": key,
            "trench": trench, "date": date, "shift_code": shift_code,
            "round": new_round,
            "correction_note": note,
            "recorder": recorder_name,
            "corrected_at": ts,
            "changes": changes,
            "current_counts": extract_counts(updated or {}),
            "revision_history": (updated or {}).get("revision_history", []),
        }

    # ---- 下载批次（分段快照） --------------------------------------------

    def _next_batch_seq(self, key: str, segment_code: str, round_no: int) -> int:
        with self._conn() as db:
            row = db.execute(
                "SELECT COUNT(*) AS n FROM rp_downloads "
                "WHERE shift_key=? AND segment_code=? AND log_round=?",
                (key, segment_code, round_no),
            ).fetchone()
        return int(row["n"]) + 1

    def record_download(self, *, trench: str, date: str, shift: str = "night",
                        segment: str = "S1", operator_id: str = "",
                        operator_name: str = "编写员", occurred_at: str | None = None,
                        simulate_failure: bool = False,
                        failure_error: str | None = None) -> dict[str, Any]:
        trench = str(trench).strip()
        date = str(date).strip()
        shift_code = normalize_shift(shift)
        seg_code = normalize_segment(segment) if segment != "ALL" else "S1"
        if segment == "ALL":
            raise ReviewError("BAD_SEGMENT", "整班下载请使用 downloads 接口的 segments=['ALL']")
        key = shift_key(trench, date, shift_code)
        session = self.open_shift(
            trench=trench, date=date, shift=shift_code,
            operator_id=operator_id, operator_name=operator_name,
            occurred_at=occurred_at,
        )
        round_no = int(session["current_round"])
        ts = now_iso(occurred_at)
        seq = self._next_batch_seq(key, seg_code, round_no)
        batch_no = (
            f"DL-{date_compact(date)}-{trench_slug(trench)}-{shift_code.upper()}"
            f"-{seg_code}-R{round_no}-{seq:03d}"
        )

        if simulate_failure:
            error = failure_error or "传输中断：下载连接被重置，分段资料未送达"
            with self._conn() as db:
                db.execute(
                    """
                    INSERT INTO rp_downloads (batch_no, shift_key, trench, log_date,
                        shift_code, segment_code, segment_name, log_round, seq, status,
                        operator_id, operator_name, error, manifest_json, counts_json,
                        unit_counts_json, piece_total, manifest_hash, created_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (batch_no, key, trench, date, shift_code, seg_code,
                     SEGMENT_NAMES[seg_code], round_no, seq, "failed",
                     operator_id, operator_name, error, None, None, None, None, None, ts),
                )
            return {
                "ok": False,
                "status": "failed",
                "batch": self.get_batch(batch_no),
                "message": f"分段 {SEGMENT_NAMES[seg_code]} 下载失败已登记：{error}",
            }

        rows = self.scope_rows(trench, date, shift_code)
        seg_rows = [r for r in rows if self._segment_code_of(r) == seg_code]
        manifest = [self._project(r, round_no, seg_code)
                    for r in sorted(seg_rows, key=lambda r: r["id"])]
        counts: dict[str, int] = {}
        unit_counts: list[dict[str, Any]] = []
        for item in manifest:
            for name, count in item["counts"].items():
                counts[name] = counts.get(name, 0) + count
            unit_counts.extend(item["unit_counts"])
        piece_total = sum(c["count"] for c in unit_counts if c.get("unit") == "件")
        manifest_hash = sha256_hex({
            "shift_key": key, "round": round_no,
            "segment": seg_code, "entries": manifest,
        })
        with self._conn() as db:
            db.execute(
                """
                INSERT INTO rp_downloads (batch_no, shift_key, trench, log_date,
                    shift_code, segment_code, segment_name, log_round, seq, status,
                    operator_id, operator_name, error, manifest_json, counts_json,
                    unit_counts_json, piece_total, manifest_hash, created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (batch_no, key, trench, date, shift_code, seg_code,
                 SEGMENT_NAMES[seg_code], round_no, seq, "succeeded",
                 operator_id, operator_name, "",
                 json.dumps(manifest, ensure_ascii=False),
                 json.dumps(counts, ensure_ascii=False),
                 json.dumps(unit_counts, ensure_ascii=False),
                 piece_total, manifest_hash, ts),
            )
        return {
            "ok": True,
            "status": "succeeded",
            "batch": self.get_batch(batch_no),
            "message": f"{SEGMENT_NAMES[seg_code]}（第{round_no}轮）下载完成并已冻结快照",
        }

    def download_shift(self, *, trench: str, date: str, shift: str = "night",
                       segments: list[str] | None = None, operator_id: str = "",
                       operator_name: str = "编写员", occurred_at: str | None = None,
                       simulate_failure_segments: list[str] | None = None) -> dict[str, Any]:
        code = normalize_shift(shift)
        session = self.get_shift(shift_key(trench, date, code))
        plan = session["plan"] if session else DEFAULT_PLAN
        if not segments or segments == ["ALL"] or "ALL" in segments:
            codes = [s["code"] for s in plan]
        else:
            codes = [normalize_segment(s) for s in segments]
        fail_set = {normalize_segment(s) for s in (simulate_failure_segments or [])}
        results = []
        for seg in codes:
            results.append(self.record_download(
                trench=trench, date=date, shift=code, segment=seg,
                operator_id=operator_id, operator_name=operator_name,
                occurred_at=occurred_at, simulate_failure=(seg in fail_set),
            ))
        return {
            "ok": all(r["ok"] for r in results),
            "trench": trench, "date": date, "shift_code": code,
            "results": results,
        }

    def _batch_to_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        failed = row["status"] == "failed"
        return {
            "batch_no": row["batch_no"],
            "shift_key": row["shift_key"],
            "trench": row["trench"],
            "date": row["log_date"],
            "shift_code": row["shift_code"],
            "segment_code": row["segment_code"],
            "segment_name": row["segment_name"],
            "log_round": row["log_round"],
            "seq": row["seq"],
            "status": row["status"],
            "operator_id": row["operator_id"],
            "operator_name": row["operator_name"],
            "error": row["error"],
            # 失败尝试没有快照：manifest 为空，件数为 None（未知），绝不返回 0 或 {} 冒充零记录
            "manifest": [] if failed else self._loads(row["manifest_json"], []),
            "counts": None if failed else self._loads(row["counts_json"], {}),
            "unit_counts": None if failed else self._loads(row["unit_counts_json"], []),
            "piece_total": None if failed else row["piece_total"],
            "manifest_hash": None if failed else row["manifest_hash"],
            "created_at": row["created_at"],
        }

    def get_batch(self, batch_no: str) -> dict[str, Any]:
        with self._conn() as db:
            row = db.execute(
                "SELECT * FROM rp_downloads WHERE batch_no=?", (batch_no,)
            ).fetchone()
        if row is None:
            raise ReviewError("BATCH_NOT_FOUND", f"下载批次 {batch_no} 不存在", 404)
        return self._batch_to_dict(row)

    def list_batches(self, shift_key: str | None = None,
                     trench: str | None = None, date: str | None = None,
                     shift: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM rp_downloads WHERE 1=1"
        params: list[Any] = []
        if shift_key:
            sql += " AND shift_key=?"
            params.append(shift_key)
        if trench:
            sql += " AND trench=?"
            params.append(str(trench).strip())
        if date:
            sql += " AND log_date=?"
            params.append(str(date).strip())
        if shift:
            sql += " AND shift_code=?"
            params.append(normalize_shift(shift))
        sql += " ORDER BY created_at, rowid"
        with self._conn() as db:
            rows = db.execute(sql, params).fetchall()
        return [self._batch_to_dict(r) for r in rows]

    # ---- 校核包 -----------------------------------------------------------

    def _next_package_seq(self, key: str, round_no: int) -> int:
        with self._conn() as db:
            row = db.execute(
                "SELECT COUNT(*) AS n FROM rp_packages WHERE shift_key=? AND log_round=?",
                (key, round_no),
            ).fetchone()
        return int(row["n"]) + 1

    def create_package(self, *, trench: str, date: str, shift: str = "night",
                       batch_nos: list[str] | None = None,
                       segments: list[str] | None = None,
                       package_no: str | None = None,
                       created_by: str = "FIEL-0702",
                       created_by_name: str = "编写员",
                       occurred_at: str | None = None) -> dict[str, Any]:
        trench = str(trench).strip()
        date = str(date).strip()
        code = normalize_shift(shift)
        key = shift_key(trench, date, code)
        session = self.get_shift(key)
        plan = session["plan"] if session else [dict(s) for s in DEFAULT_PLAN]

        # 1) 解析要并入的成功下载批次
        if batch_nos:
            batches = []
            for no in batch_nos:
                batch = self.get_batch(no)
                if batch["shift_key"] != key:
                    raise ReviewError(
                        "BATCH_SHIFT_MISMATCH",
                        f"批次 {no} 属于班次 {batch['shift_key']}，与目标班次 {key} 不一致",
                        409, {"batch_shift": batch["shift_key"], "shift_key": key},
                    )
                if batch["status"] != "succeeded":
                    raise ReviewError(
                        "BATCH_NOT_SUCCEEDED",
                        f"批次 {no} 下载状态为 {batch['status']}，失败/未完成快照不能入包",
                        409, {"batch_no": no, "status": batch["status"], "error": batch.get("error")},
                    )
                batches.append(batch)
        else:
            codes = [normalize_segment(s) for s in (segments or [s["code"] for s in plan])]
            batches = []
            for seg_code in codes:
                seg_batches = [b for b in self.list_batches(shift_key=key)
                               if b["segment_code"] == seg_code]
                latest_any = seg_batches[-1] if seg_batches else None
                latest_ok = next((b for b in reversed(seg_batches)
                                  if b["status"] == "succeeded"), None)
                if latest_ok is None:
                    if latest_any is not None and latest_any["status"] == "failed":
                        raise ReviewError(
                            "TRANSFER_FAILED",
                            f"段次 {SEGMENT_NAMES.get(seg_code, seg_code)} 最近一次传输失败："
                            f"{latest_any.get('error') or '未知错误'}；请重试下载，失败记录不得按零记录打包",
                            409, {"segment": seg_code, "failed_batch": latest_any["batch_no"],
                                  "error": latest_any.get("error")},
                        )
                    raise ReviewError(
                        "SEGMENT_NOT_DOWNLOADED",
                        f"段次 {SEGMENT_NAMES.get(seg_code, seg_code)}（{seg_code}）尚无成功下载记录，"
                        "请先完成该段下载再建包",
                        409, {"segment": seg_code},
                    )
                batches.append(latest_ok)

        if not batches:
            raise ReviewError("EMPTY_PACKAGE", "没有可入包的下载批次", 400)

        # 2) 同一轮强制校验：包内记录、件数、更正说明必须对应同一轮日志
        rounds = sorted({b["log_round"] for b in batches})
        if len(rounds) > 1:
            raise ReviewError(
                "ROUND_MISMATCH",
                "同一校核包必须对应同一轮日志：所选下载段分属不同补正轮次，"
                "请按同一轮重新下载后建包（跨轮内容请分别建包并保留旧包）",
                409,
                {
                    "rounds": rounds,
                    "batches": [
                        {"batch_no": b["batch_no"], "segment": b["segment_code"],
                         "log_round": b["log_round"], "counts": b["counts"]}
                        for b in batches
                    ],
                },
            )
        round_no = rounds[0]

        # 3) 合并冻结清单（按 journal_id 去重，保留快照原样）
        manifest: list[dict[str, Any]] = []
        seen: set[int] = set()
        for batch in sorted(batches, key=lambda b: (b["segment_code"], b["seq"])):
            for entry in batch["manifest"]:
                jid = entry["journal_id"]
                if jid in seen:
                    continue
                seen.add(jid)
                manifest.append(entry)
        manifest.sort(key=lambda e: (e["segment_code"], e["journal_id"]))

        counts: dict[str, int] = {}
        unit_counts: list[dict[str, Any]] = []
        for entry in manifest:
            for name, count in entry["counts"].items():
                counts[name] = counts.get(name, 0) + count
            unit_counts.extend(entry["unit_counts"])
        piece_total = sum(c["count"] for c in unit_counts if c.get("unit") == "件")

        covered_segments = sorted({b["segment_code"] for b in batches})
        missing_segments = [s["code"] for s in plan if s["code"] not in covered_segments]
        completeness = "complete" if not missing_segments else "partial"
        round_notes = [n for n in (session["round_notes"] if session else [])
                       if int(n.get("round", 0)) == round_no]

        ts = now_iso(occurred_at)
        seq = self._next_package_seq(key, round_no)
        pno = package_no or (
            f"VP-{date_compact(date)}-{trench_slug(trench)}-{code.upper()}"
            f"-R{round_no}-{seq:03d}"
        )
        if self.get_package_row(pno) is not None:
            raise ReviewError("PACKAGE_EXISTS", f"校核包号 {pno} 已存在", 409)

        manifest_hash = sha256_hex({
            "package_no": pno, "shift_key": key, "round": round_no,
            "manifest": manifest, "counts": counts,
        })
        with self._conn() as db:
            db.execute(
                """
                INSERT INTO rp_packages (package_no, shift_key, trench, log_date,
                    shift_code, shift_name, log_round, segments_json, batch_nos_json,
                    manifest_json, counts_json, unit_counts_json, piece_total,
                    manifest_hash, completeness, missing_segments_json, round_notes_json,
                    created_by, created_by_name, created_at, review_status)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?, '待校核')
                """,
                (pno, key, trench, date, code, SHIFT_NAMES[code], round_no,
                 json.dumps(covered_segments, ensure_ascii=False),
                 json.dumps([b["batch_no"] for b in batches], ensure_ascii=False),
                 json.dumps(manifest, ensure_ascii=False),
                 json.dumps(counts, ensure_ascii=False),
                 json.dumps(unit_counts, ensure_ascii=False), piece_total,
                 manifest_hash, completeness,
                 json.dumps(missing_segments, ensure_ascii=False),
                 json.dumps(round_notes, ensure_ascii=False),
                 created_by, created_by_name, ts),
            )
        return self.get_package(pno)

    def get_package_row(self, package_no: str) -> sqlite3.Row | None:
        with self._conn() as db:
            return db.execute(
                "SELECT * FROM rp_packages WHERE package_no=?", (package_no,)
            ).fetchone()

    def _package_to_dict(self, row: sqlite3.Row, *, with_manifest: bool = True) -> dict[str, Any]:
        data = {
            "package_no": row["package_no"],
            "shift_key": row["shift_key"],
            "trench": row["trench"],
            "date": row["log_date"],
            "shift_code": row["shift_code"],
            "shift_name": row["shift_name"],
            "log_round": row["log_round"],
            "segments": json.loads(row["segments_json"]),
            "batch_nos": json.loads(row["batch_nos_json"]),
            "counts": json.loads(row["counts_json"] or "{}"),
            "unit_counts": json.loads(row["unit_counts_json"] or "[]"),
            "piece_total": row["piece_total"],
            "manifest_hash": row["manifest_hash"],
            "completeness": row["completeness"],
            "missing_segments": json.loads(row["missing_segments_json"] or "[]"),
            "round_notes": json.loads(row["round_notes_json"] or "[]"),
            "created_by": row["created_by"],
            "created_by_name": row["created_by_name"],
            "created_at": row["created_at"],
            "review_status": row["review_status"],
            "reviewed_by": row["reviewed_by"],
            "reviewed_by_name": row["reviewed_by_name"],
            "reviewed_at": row["reviewed_at"],
            "review_note": row["review_note"],
        }
        if with_manifest:
            data["manifest"] = json.loads(row["manifest_json"])
        return data

    def get_package(self, package_no: str) -> dict[str, Any]:
        row = self.get_package_row(package_no)
        if row is None:
            raise ReviewError("PACKAGE_NOT_FOUND", f"校核日志包 {package_no} 不存在", 404)
        pkg = self._package_to_dict(row)
        pkg["batches"] = [self.get_batch(no) for no in pkg["batch_nos"]]
        return pkg

    def list_packages(self, *, trench: str | None = None, date: str | None = None,
                       shift: str | None = None, package_no: str | None = None,
                       review_status: str | None = None, reviewed: bool | None = None,
                       finding: str | None = None, count: int | None = None,
                       round_no: int | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM rp_packages WHERE 1=1"
        params: list[Any] = []
        if trench:
            sql += " AND trench=?"; params.append(str(trench).strip())
        if date:
            sql += " AND log_date=?"; params.append(str(date).strip())
        if shift:
            sql += " AND shift_code=?"; params.append(normalize_shift(shift))
        if package_no:
            sql += " AND package_no=?"; params.append(package_no)
        if review_status:
            sql += " AND review_status=?"; params.append(review_status)
        if reviewed is True:
            sql += " AND review_status<>?"; params.append("待校核")
        elif reviewed is False:
            sql += " AND review_status=?"; params.append("待校核")
        if round_no is not None:
            sql += " AND log_round=?"; params.append(int(round_no))
        sql += " ORDER BY created_at, rowid"
        with self._conn() as db:
            rows = db.execute(sql, params).fetchall()
        result = [self._package_to_dict(r, with_manifest=False) for r in rows]
        if finding:
            result = [p for p in result if finding in p["counts"]
                      and (count is None or int(p["counts"][finding]) == int(count))]
        elif count is not None:
            result = [p for p in result if any(int(v) == int(count) for v in p["counts"].values())]
        return result

    def review_package(self, package_no: str, *, result: str,
                       reviewer_id: str = "", reviewer_name: str = "校核人",
                       note: str = "", occurred_at: str | None = None) -> dict[str, Any]:
        row = self.get_package_row(package_no)
        if row is None:
            raise ReviewError("PACKAGE_NOT_FOUND", f"校核日志包 {package_no} 不存在", 404)
        allowed = {"校核通过": "校核通过", "退回补轮": "退回补轮", "校核存疑": "校核存疑"}
        status = allowed.get(str(result).strip())
        if status is None:
            raise ReviewError("BAD_REVIEW_RESULT",
                             "校核结论仅支持：校核通过 / 退回补轮 / 校核存疑")
        ts = now_iso(occurred_at)
        with self._conn() as db:
            db.execute(
                """
                UPDATE rp_packages SET review_status=?, reviewed_by=?,
                    reviewed_by_name=?, reviewed_at=?, review_note=?
                WHERE package_no=?
                """,
                (status, reviewer_id, reviewer_name, ts, note, package_no),
            )
        return {"ok": True, "package": self.get_package(package_no),
                "message": f"校核包 {package_no} 已记录结论：{status}"}

    def verify_package(self, package_no: str, *, checked_by: str = "校核人",
                       checked_at: str | None = None, note: str = "") -> dict[str, Any]:
        """隔天凭同一包号复核：重算哈希、核对冻结内容与关联回执/报告。"""
        pkg = self.get_package(package_no)
        recomputed = sha256_hex({
            "package_no": pkg["package_no"], "shift_key": pkg["shift_key"],
            "round": pkg["log_round"], "manifest": pkg["manifest"],
            "counts": pkg["counts"],
        })
        integrity_ok = recomputed == pkg["manifest_hash"]
        receipts = self.list_receipts(package_no=package_no)
        ts = now_iso(checked_at)
        with self._conn() as db:
            db.execute(
                "INSERT INTO rp_rechecks (package_no, checked_by, checked_at, integrity_ok, detail_json) "
                "VALUES (?,?,?,?,?)",
                (package_no, checked_by, ts, 1 if integrity_ok else 0,
                 json.dumps({"recomputed_hash": recomputed,
                             "stored_hash": pkg["manifest_hash"], "note": note},
                            ensure_ascii=False)),
            )
        return {
            "ok": integrity_ok,
            "package_no": package_no,
            "checked_at": ts,
            "checked_by": checked_by,
            "integrity_ok": integrity_ok,
            "hash_match": integrity_ok,
            "stored_hash": pkg["manifest_hash"],
            "recomputed_hash": recomputed,
            "frozen": {
                "shift_key": pkg["shift_key"],
                "round": pkg["log_round"],
                "counts": pkg["counts"],
                "unit_counts": pkg["unit_counts"],
                "piece_total": pkg["piece_total"],
                "completeness": pkg["completeness"],
                "round_notes": pkg["round_notes"],
                "review_status": pkg["review_status"],
                "review_note": pkg["review_note"],
                "created_at": pkg["created_at"],
            },
            "linked_receipts": [
                {"receipt_no": r["receipt_no"],
                 "report_code": r.get("report", {}).get("report_code"),
                 "decision": r["decision"], "can_proceed": r["can_proceed"],
                 "created_at": r["created_at"]}
                for r in receipts
            ],
            "message": ("包内冻结记录与哈希一致，可按当时轮次复核报告"
                        if integrity_ok else "哈希不一致：包内容可能被改动，需核查"),
        }

    # ---- 送审回执（报告 ↔ 包 ↔ 班次 绑定） -------------------------------

    def _next_receipt_seq(self, key: str) -> int:
        with self._conn() as db:
            row = db.execute(
                "SELECT COUNT(*) AS n FROM rp_receipts WHERE shift_key=?", (key,)
            ).fetchone()
        return int(row["n"]) + 1

    def create_submission(self, *, package_no: str, report_id: int | None = None,
                          report_code: str | None = None, trench: str | None = None,
                          date: str | None = None, shift: str | None = None,
                          submitter_id: str = "FIEL-0702",
                          submitter_name: str = "编写员",
                          occurred_at: str | None = None) -> dict[str, Any]:
        pkg = self.get_package(package_no)
        key = pkg["shift_key"]
        if trench or date or shift:
            expected = shift_key(
                trench or pkg["trench"], date or pkg["date"],
                normalize_shift(shift or pkg["shift_code"]),
            )
            if expected != key:
                raise ReviewError(
                    "SHIFT_MISMATCH",
                    f"送审班次 {expected} 与校核包所属班次 {key} 不一致；"
                    "送校核接口关联的包与下载班次必须是同一班",
                    409, {"package_shift": key, "submission_shift": expected},
                )

        report = None
        if report_id is not None:
            report = store.find("field_report", int(report_id))
            if report is None:
                raise ReviewError("REPORT_NOT_FOUND", f"田野报告 {report_id} 不存在", 404)
        elif report_code:
            report = next(
                (r for r in store.rows("field_report")
                 if str(r.get("报告编号", "")) == str(report_code)), None)
            if report is None:
                raise ReviewError("REPORT_NOT_FOUND",
                                  f"田野报告编号 {report_code} 不存在", 404)
        else:
            raise ReviewError("REPORT_REQUIRED", "送校核必须关联田野报告（report_id 或 report_code）")

        session = self.get_shift(key)
        current_round = session["current_round"] if session else pkg["log_round"]
        plan = session["plan"] if session else DEFAULT_PLAN
        ts = now_iso(occurred_at)

        blockers: list[dict[str, Any]] = []
        missing_rounds: list[dict[str, Any]] = []
        next_actions: list[str] = []

        if pkg["completeness"] != "complete":
            for seg_code in pkg["missing_segments"]:
                seg_name = SEGMENT_NAMES.get(seg_code, seg_code)
                blockers.append({
                    "code": "SEGMENT_MISSING", "segment": seg_code,
                    "message": f"校核包只含 {','.join(pkg['segments'])}，缺 {seg_code}（{seg_name}）",
                })
                missing_rounds.append({
                    "segment": seg_code, "segment_name": seg_name,
                    "needed_round": current_round,
                    "reason": "该段尚未成功下载（下载未完成）",
                })
                next_actions.append(f"按当前第 {current_round} 轮补下载 {seg_code}（{seg_name}），再重建完整包")

        if pkg["log_round"] < current_round:
            latest_note = next(
                (n for n in reversed(session["round_notes"])
                 if int(n.get("round", 0)) == current_round), None
            ) if session else None
            note_text = latest_note["note"] if latest_note else "日志已补正"
            blockers.append({
                "code": "ROUND_STALE",
                "package_round": pkg["log_round"],
                "current_round": current_round,
                "correction_note": note_text,
                "message": f"包内为第 {pkg['log_round']} 轮日志，记录员已补正至第 {current_round} 轮：{note_text}",
            })
            missing_rounds.append({
                "segment": "ALL", "from_round": pkg["log_round"],
                "to_round": current_round, "reason": "日志发生补正，旧包轮次已过时",
                "correction_note": note_text,
            })
            next_actions.append(
                f"按第 {current_round} 轮重新下载包内各段（含已下载过的首段），"
                "用同一轮快照重建校核包后再送校核"
            )

        # 班次内仍存在失败尝试的段（即使包未涉及也提示）
        for seg in plan:
            seg_batches = [b for b in self.list_batches(shift_key=key)
                           if b["segment_code"] == seg["code"]]
            if seg_batches and seg_batches[-1]["status"] == "failed":
                blockers.append({
                    "code": "TRANSFER_FAILED", "segment": seg["code"],
                    "message": f"{seg['name']}最近一次传输失败：{seg_batches[-1].get('error')}",
                })
                next_actions.append(f"重试 {seg['name']} 下载；失败段件数未知，不能按零记录采用")

        can_proceed = not blockers
        decision = "accepted" if can_proceed else "hold"
        seq = self._next_receipt_seq(key)
        receipt_no = f"RC-{date_compact(pkg['date'])}-{trench_slug(pkg['trench'])}-{pkg['shift_code'].upper()}-{seq:03d}"

        receipt = {
            "receipt_no": receipt_no,
            "decision": decision,
            "can_proceed": can_proceed,
            "decision_label": "受理，可继续田野报告校核" if can_proceed
                              else "暂缓送审：需补齐轮次/段次后重新送校核",
            "created_at": ts,
            "submitter_id": submitter_id,
            "submitter_name": submitter_name,
            "report": {
                "report_id": report["id"],
                "report_code": report.get("报告编号"),
                "site_code": report.get("所属遗址"),
                "chapter": report.get("报告章节"),
                "writer": report.get("编写人"),
                "status_before": report.get("status"),
            },
            "shift": {
                "shift_key": key, "trench": pkg["trench"], "date": pkg["date"],
                "shift_code": pkg["shift_code"], "shift_name": pkg["shift_name"],
                "plan": plan, "current_round": current_round,
            },
            "package": {
                "package_no": pkg["package_no"],
                "log_round": pkg["log_round"],
                "completeness": pkg["completeness"],
                "segments": pkg["segments"],
                "batch_nos": pkg["batch_nos"],
                "manifest_hash": pkg["manifest_hash"],
                "review_status": pkg["review_status"],
            },
            # 接收者重新打开回执时实际可核的「采用件数」——冻结自当次包快照
            "adopted": {
                "round": pkg["log_round"],
                "counts": pkg["counts"],
                "unit_counts": pkg["unit_counts"],
                "piece_total": pkg["piece_total"],
                "records": len(pkg["manifest"]),
                "round_notes": pkg["round_notes"],
            },
            "current_log": {
                "current_round": current_round,
                "round_notes": session["round_notes"] if session else pkg["round_notes"],
            },
            "blockers": blockers,
            "missing_rounds": missing_rounds,
            "next_actions": next_actions,
        }
        with self._conn() as db:
            db.execute(
                """
                INSERT INTO rp_receipts (receipt_no, package_no, shift_key, report_id,
                    report_code, submitter_id, submitter_name, decision, can_proceed,
                    receipt_json, created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)
                """,
                (receipt_no, pkg["package_no"], key, report["id"],
                 str(report.get("报告编号", "")), submitter_id, submitter_name,
                 decision, 1 if can_proceed else 0,
                 json.dumps(receipt, ensure_ascii=False), ts),
            )

        # 把包号与班次关联写到田野报告档案上；受理时推进 提交校核 状态流转。
        with store.edit("field_report"):
            rows = store.rows("field_report")
            target = next((r for r in rows if r["id"] == report["id"]), None)
            if target is not None:
                target["校核包号"] = pkg["package_no"]
                target["下载班次"] = key
                target["校核回执号"] = receipt_no
                target["送审人"] = submitter_name or submitter_id
                target["送审时间"] = ts
                target["采用轮次"] = pkg["log_round"]
                target["采用件数"] = pkg["counts"]
                target["送审结论"] = receipt["decision_label"]
                if can_proceed:
                    target["status"] = "待校核"
                    target["报告状态"] = "待校核"
                    target["pending"] = True

        return {"ok": True, "receipt": receipt,
                "message": receipt["decision_label"]}

    def get_receipt(self, receipt_no: str) -> dict[str, Any]:
        with self._conn() as db:
            row = db.execute(
                "SELECT * FROM rp_receipts WHERE receipt_no=?", (receipt_no,)
            ).fetchone()
        if row is None:
            raise ReviewError("RECEIPT_NOT_FOUND", f"送审回执 {receipt_no} 不存在", 404)
        receipt = json.loads(row["receipt_json"])
        receipt["_stored"] = True
        return receipt

    def list_receipts(self, *, package_no: str | None = None,
                      report_code: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT receipt_json FROM rp_receipts WHERE 1=1"
        params: list[Any] = []
        if package_no:
            sql += " AND package_no=?"; params.append(package_no)
        if report_code:
            sql += " AND report_code=?"; params.append(report_code)
        sql += " ORDER BY created_at, rowid"
        with self._conn() as db:
            rows = db.execute(sql, params).fetchall()
        return [json.loads(r["receipt_json"]) for r in rows]

    # ---- 能力元数据 -------------------------------------------------------

    def meta(self) -> dict[str, Any]:
        return {
            "ok": True,
            "module": "review_package",
            "name": "校核日志包",
            "principles": [
                "班次=探方+日期+班次；清单严格按探方过滤，邻探方同晚记录不入包",
                "补正生成新轮次；下载快照冻结记录、件数与更正说明并计算哈希",
                "同一校核包只允许合并同一轮下载段，跨轮合并拒绝",
                "报告送校核绑定校核包与下载班次，回执冻结实际采用件数与补轮清单",
                "传输失败登记 failed 尝试且件数为未知(null)，不会显示为零记录",
                "空班(empty)与下载未完成/传输失败(download_incomplete/transfer_failed)区分",
                "旧包按班次与原件数可查回；同一包号可跨天 recheck 复核",
            ],
            "endpoints": {
                "open_shift": "POST /api/review/shifts/open",
                "shift_view": "GET /api/review/shift?trench=&date=&shift=night",
                "correct": "POST /api/review/journal/{journal_id}/correct",
                "download": "POST /api/review/downloads",
                "batches": "GET /api/review/downloads",
                "create_package": "POST /api/review/packages",
                "list_packages": "GET /api/review/packages",
                "package_detail": "GET /api/review/packages/{package_no}",
                "review_package": "POST /api/review/packages/{package_no}/review",
                "recheck": "POST /api/review/packages/{package_no}/recheck",
                "submit_report": "POST /api/review/report-submissions",
                "receipt": "GET /api/review/receipts/{receipt_no}",
                "receipts_by_report": "GET /api/review/report-submissions?report_code=",
            },
            "scenario": {
                "writer_id": "FIEL-0702",
                "trench": "TREN-0007",
                "date": "2026-06-04",
                "shift": "night",
                "correction": "陶片 2 件 → 1 件",
            },
        }


review_service = ReviewPackageService()
