#!/usr/bin/env python3
"""建立任务场景的初始数据（幂等）。

场景：编写员 FIEL-0702 打开 TREN-0007 的 2026-06-04 夜班导出，首段已在
补正前下载（第 1 轮快照：陶片 2 件）；记录员尚未把陶片更正为 1 件；同班
后半段记录已存在但从未下载；邻探方 TREN-0006 同晚夜班另有陶片 3 件记录
（用于验证清单隔离）。另建两个对照班次：
  * TREN-0011 / 2026-06-04 / 夜班：无任何记录 → empty；
  * TREN-0012 / 2026-06-04 / 夜班：有记录但下载将失败 → 由场景脚本触发。

运行：cd /workspace/backend && .venv/bin/python scripts/setup_scenario.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_DIR))

from app.store import store  # noqa: E402
from app.services.review_package import review_service  # noqa: E402

MARKER = "FIEL-0702-TREN-0007-20260604-NIGHT"
ARTIFACTS = Path("/workspace/artifacts")
ARTIFACTS.mkdir(parents=True, exist_ok=True)

NIGHT = "2026-06-04"


def _find_marker_rows(module: str) -> list[dict]:
    return [r for r in store.rows(module) if r.get("scenario_key") == MARKER]


def _next_id(module: str) -> int:
    return max((int(r.get("id", 0)) for r in store.rows(module)), default=0) + 1


def build_journal_rows() -> list[dict]:
    r1_pottery = [{"name": "陶片", "count": 2, "unit": "件"}]
    return [
        {
            "scenario_key": MARKER,
            "发掘日期": NIGHT, "所属探方": "TREN-0007",
            "工作内容": "夜班首段清理TREN-0007第5层开口下堆积，按层采集陶片并记录出土位置",
            "重要发现": "出土陶片2件",
            "环境条件": "夜间，多云，21°C，头灯照明",
            "记录人": "记录员", "记录人_id": "REC-NIGHT-04",
            "到场人员": "记录员、编写员FIEL-0702、技工2名",
            "备注说明": "6月4日夜班首段；陶片件数为补正前初记",
            "班次": "夜班", "班次代码": "night",
            "段次": "首段", "段次代码": "S1",
            "findings": r1_pottery,
            "revision": 1,
            "revision_history": [
                {"round": 1, "at": f"{NIGHT}T20:12:00", "recorder_id": "REC-NIGHT-04",
                 "recorder": "记录员", "note": "夜班首段初记：陶片2件",
                 "data": {"重要发现": "出土陶片2件", "findings": r1_pottery}},
            ],
            "status": "已填写", "pending": True, "abnormal": False,
        },
        {
            "scenario_key": MARKER,
            "发掘日期": NIGHT, "所属探方": "TREN-0007",
            "工作内容": "夜班首段完成探方东北部灰坑H711开口边界清理，测绘开口平面并拍照",
            "重要发现": "揭露灰坑H711开口边界，红烧土面1处",
            "环境条件": "夜间，多云，21°C",
            "记录人": "记录员", "记录人_id": "REC-NIGHT-04",
            "到场人员": "记录员、编写员FIEL-0702、技工2名",
            "备注说明": "首段灰坑开口记录",
            "班次": "夜班", "班次代码": "night",
            "段次": "首段", "段次代码": "S1",
            "findings": [{"name": "红烧土面", "count": 1, "unit": "处"}],
            "revision": 1,
            "revision_history": [
                {"round": 1, "at": f"{NIGHT}T20:26:00", "recorder_id": "REC-NIGHT-04",
                 "recorder": "记录员", "note": "首段初记",
                 "data": {"重要发现": "揭露灰坑H711开口边界，红烧土面1处",
                          "findings": [{"name": "红烧土面", "count": 1, "unit": "处"}]}},
            ],
            "status": "已填写", "pending": True, "abnormal": False,
        },
        {
            "scenario_key": MARKER,
            "发掘日期": NIGHT, "所属探方": "TREN-0007",
            "工作内容": "夜班后半段发掘H711坑内填土，过筛采集动物骨骼与陶片，核对层位",
            "重要发现": "H711填土出土兽骨1块",
            "环境条件": "夜间，转阴，19°C",
            "记录人": "记录员", "记录人_id": "REC-NIGHT-04",
            "到场人员": "记录员、技工3名",
            "备注说明": "后半段资料，编写员尚未下载该段",
            "班次": "夜班", "班次代码": "night",
            "段次": "后半段", "段次代码": "S2",
            "findings": [{"name": "兽骨", "count": 1, "unit": "块"}],
            "revision": 1,
            "revision_history": [
                {"round": 1, "at": f"{NIGHT}T20:52:00", "recorder_id": "REC-NIGHT-04",
                 "recorder": "记录员", "note": "后半段初记",
                 "data": {"重要发现": "H711填土出土兽骨1块",
                          "findings": [{"name": "兽骨", "count": 1, "unit": "块"}]}},
            ],
            "status": "已填写", "pending": True, "abnormal": False,
        },
        {
            "scenario_key": MARKER,
            "发掘日期": NIGHT, "所属探方": "TREN-0007",
            "工作内容": "夜班后半段完成第5层局部剖面记录，回填临时防护并清点当班标本",
            "重要发现": "无新增可计数遗物",
            "环境条件": "夜间，转阴，19°C",
            "记录人": "记录员", "记录人_id": "REC-NIGHT-04",
            "到场人员": "记录员、技工2名",
            "备注说明": "后半段收尾记录",
            "班次": "夜班", "班次代码": "night",
            "段次": "后半段", "段次代码": "S2",
            "findings": [],
            "revision": 1,
            "revision_history": [
                {"round": 1, "at": f"{NIGHT}T20:58:00", "recorder_id": "REC-NIGHT-04",
                 "recorder": "记录员", "note": "后半段收尾初记",
                 "data": {"重要发现": "无新增可计数遗物", "findings": []}},
            ],
            "status": "已填写", "pending": True, "abnormal": False,
        },
        {
            # 邻探方同晚记录：必须被 TREN-0007 班次清单排除
            "scenario_key": MARKER + "-NEIGHBOR",
            "发掘日期": NIGHT, "所属探方": "TREN-0006",
            "工作内容": "邻探方TREN-0006同晚夜班发掘第3层，清理陶片堆积",
            "重要发现": "出土陶片3件",
            "环境条件": "夜间，多云，21°C",
            "记录人": "记录员（邻班）", "记录人_id": "REC-NIGHT-06",
            "到场人员": "邻班记录员、技工2名",
            "备注说明": "邻探方同一晚发掘记录，不得混入TREN-0007校核包",
            "班次": "夜班", "班次代码": "night",
            "段次": "首段", "段次代码": "S1",
            "findings": [{"name": "陶片", "count": 3, "unit": "件"}],
            "revision": 1,
            "revision_history": [
                {"round": 1, "at": f"{NIGHT}T20:30:00", "recorder_id": "REC-NIGHT-06",
                 "recorder": "记录员（邻班）", "note": "邻班初记",
                 "data": {"重要发现": "出土陶片3件",
                          "findings": [{"name": "陶片", "count": 3, "unit": "件"}]}},
            ],
            "status": "已填写", "pending": True, "abnormal": False,
        },
        {
            # 下载失败对照班次（有工作记录，但下载将失败）
            "scenario_key": MARKER + "-FAILDEMO",
            "发掘日期": NIGHT, "所属探方": "TREN-0012",
            "工作内容": "TREN-0012夜班首段清理第4层，采集打制石片",
            "重要发现": "出土石片2件",
            "环境条件": "夜间，晴，18°C",
            "记录人": "记录员", "记录人_id": "REC-NIGHT-12",
            "到场人员": "记录员、技工1名",
            "备注说明": "传输失败语义对照班：有记录但下载未完成",
            "班次": "夜班", "班次代码": "night",
            "段次": "首段", "段次代码": "S1",
            "findings": [{"name": "石片", "count": 2, "unit": "件"}],
            "revision": 1,
            "revision_history": [
                {"round": 1, "at": f"{NIGHT}T20:20:00", "recorder_id": "REC-NIGHT-12",
                 "recorder": "记录员", "note": "初记",
                 "data": {"重要发现": "出土石片2件",
                          "findings": [{"name": "石片", "count": 2, "unit": "件"}]}},
            ],
            "status": "已填写", "pending": True, "abnormal": False,
        },
    ]


def main() -> None:
    existing = _find_marker_rows("daily_journal")
    id_map: dict[str, int] = {}
    if existing:
        print(f"[setup] 场景日志已存在 {len(existing)} 条，跳过日志写入（幂等）")
        for r in existing:
            if r.get("所属探方") == "TREN-0007" and r.get("段次代码") == "S1" \
                    and r.get("findings") and r["findings"][0].get("name") == "陶片":
                id_map["pottery_journal_id"] = r["id"]
            if r.get("所属探方") == "TREN-0006":
                id_map["neighbor_journal_id"] = r["id"]
            if r.get("所属探方") == "TREN-0012":
                id_map["faildemo_journal_id"] = r["id"]
    else:
        with store.edit("daily_journal"):
            rows = store.rows("daily_journal")
            for row in build_journal_rows():
                row["id"] = _next_id("daily_journal")
                rows.append(row)
                if row.get("scenario_key") == MARKER and row["段次代码"] == "S1" \
                        and row["findings"] and row["findings"][0]["name"] == "陶片":
                    id_map["pottery_journal_id"] = row["id"]
                if row.get("scenario_key") == MARKER + "-NEIGHBOR":
                    id_map["neighbor_journal_id"] = row["id"]
                if row.get("scenario_key") == MARKER + "-FAILDEMO":
                    id_map["faildemo_journal_id"] = row["id"]
        print(f"[setup] 已写入场景日志 {len(build_journal_rows())} 条，陶片记录 id={id_map.get('pottery_journal_id')}")

    # 田野报告（送审对象）
    report = next((r for r in store.rows("field_report")
                   if r.get("报告编号") == "FIEL-20260604"), None)
    if report is None:
        with store.edit("field_report"):
            rows = store.rows("field_report")
            rid = max((int(r.get("id", 0)) for r in rows), default=0) + 1
            rows.append({
                "id": rid,
                "报告编号": "FIEL-20260604",
                "所属遗址": "SITE-0007",
                "报告章节": "TREN-0007 六月四日夜班发掘日志（校核包联动）",
                "编写人": "FIEL-0702",
                "校核人": "校核员沈知",
                "审定人": "",
                "报告状态": "编写中",
                "备注说明": "编写员FIEL-0702提交田野报告校核；关联TREN-0007 2026-06-04夜班校核日志包",
                "status": "编写中", "pending": True, "abnormal": False,
                "scenario_key": MARKER,
            })
        id_map["report_id"] = rid
        print(f"[setup] 已创建田野报告 FIEL-20260604 id={rid}")
    else:
        id_map["report_id"] = report["id"]
        print(f"[setup] 田野报告 FIEL-20260604 已存在 id={report['id']}")

    # 班次会话：FIEL-0702 于 20:00 打开 TREN-0007 夜班导出
    view = review_service.open_shift(
        trench="TREN-0007", date=NIGHT, shift="night",
        operator_id="FIEL-0702", operator_name="编写员 FIEL-0702",
        occurred_at=f"{NIGHT}T20:00:00",
    )
    print(f"[setup] 班次已打开：{view['shift_key']} state={view['state']} "
          f"roster={len(view['roster'])} neighbors={len(view['excluded_neighbors'])}")

    # 首段在补正前已下载（第 1 轮，陶片 2 件）——模拟“首段已经下载”
    existing_batches = [b for b in review_service.list_batches(shift_key=view["shift_key"])
                        if b["segment_code"] == "S1"]
    d1_no = "DL-20260604-TREN0007-NIGHT-S1-R1-001"
    if any(b["batch_no"] == d1_no for b in existing_batches):
        id_map["d1_batch_no"] = d1_no
        print(f"[setup] 首段旧轮下载批次已存在：{d1_no}")
    else:
        out = review_service.record_download(
            trench="TREN-0007", date=NIGHT, shift="night", segment="S1",
            operator_id="FIEL-0702", operator_name="编写员 FIEL-0702",
            occurred_at=f"{NIGHT}T20:35:00",
        )
        batch = out["batch"]
        id_map["d1_batch_no"] = batch["batch_no"]
        id_map["d1_hash"] = batch["manifest_hash"]
        print(f"[setup] 首段已下载（补正前 R1）：{batch['batch_no']} counts={batch['counts']} hash={batch['manifest_hash'][:12]}")

    # 失败对照班会话（TREN-0012）
    review_service.open_shift(
        trench="TREN-0012", date=NIGHT, shift="night",
        operator_id="FIEL-0702", operator_name="编写员 FIEL-0702",
        occurred_at=f"{NIGHT}T20:05:00",
    )
    # 空班 TREN-0011 不预置任何记录，场景脚本直接 open 即得 empty。

    (ARTIFACTS / "scenario_ids.json").write_text(
        json.dumps(id_map, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[setup] 逻辑 ID 映射已写入 {ARTIFACTS / 'scenario_ids.json'}")
    print(json.dumps(id_map, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
