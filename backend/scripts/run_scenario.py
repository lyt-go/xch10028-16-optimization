#!/usr/bin/env python3
"""端到端场景驱动：FIEL-0702 校核 TREN-0007 2026-06-04 夜班。

按任务叙事依次执行并断言：
  1. 初始班次视图（首段 R1 已下载=陶片2；后半段未下载；邻探方记录被排除）
  2. 记录员补正：陶片 2 → 1（产生第 2 轮日志与更正说明）
  3. 把已下载的首段旧快照建成校核包 P1 并送校核（已校核旧包）
  4. 用 P1 做第一次报告送审 → 回执 RC-001 判定 hold：轮次过时+缺后半段
  5. 传输失败语义：TREN-0012 失败对照班 + 本班 S2 一次失败尝试
  6. 补正后取完夜班资料：S2 重试成功、S1 按 R2 重取
  7. 跨轮混包被拒绝（ROUND_MISMATCH）
  8. 同轮完整包 P2（陶片=1，含 R2 更正说明）
  9. 报告 FIEL-20260604 用 P2 送校核 → 回执 RC-002 受理，报告进入待校核
 10. 回执回查、旧包按原件数 2+班次查回、空班区分、通用日志/报告接口核对

输出：/workspace/artifacts/scenario_transcript.json 与 scenario_result.json
"""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urlencode
from pathlib import Path

BASE = "http://127.0.0.1:8000"
ARTIFACTS = Path("/workspace/artifacts")
ARTIFACTS.mkdir(parents=True, exist_ok=True)
IDS = json.loads((ARTIFACTS / "scenario_ids.json").read_text(encoding="utf-8"))

transcript: list[dict] = []
checks: list[dict] = []
KEY_NUMBERS: dict[str, Any] = {"D1_batch": IDS.get("d1_batch_no")}


def qs(**params: Any) -> str:
    """构造 percent-encoded 查询串（中文参数必须编码）。"""
    return "?" + urlencode({k: v for k, v in params.items() if v is not None})


def json_default(obj: Any) -> Any:
    if isinstance(obj, set):
        return sorted(obj, key=str)
    return str(obj)


def check(name: str, condition: bool, detail: Any = None) -> None:
    checks.append({"name": name, "pass": bool(condition), "detail": detail})
    print(f"[{'PASS' if condition else 'FAIL'}] {name}" + (f" :: {json.dumps(detail, ensure_ascii=False, default=json_default)[:300]}" if detail is not None and not condition else ""))


def call(step: str, method: str, path: str, body: dict | None = None,
         expect_status: int | None = None) -> dict:
    url = BASE + path
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            status = resp.status
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        status = exc.code
        raw = exc.read().decode("utf-8")
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        payload = {"_raw": raw}
    record = {"step": step, "request": {"method": method, "path": path, "body": body},
              "status": status, "response": payload, "ms": round((time.time() - t0) * 1000)}
    transcript.append(record)
    if expect_status is not None:
        check(f"{step} HTTP {expect_status}", status == expect_status,
              {"got": status, "message": payload.get("message") if isinstance(payload, dict) else None})
    return payload


def dump_artifacts() -> None:
    passed = sum(1 for c in checks if c["pass"])
    summary = {
        "base": BASE, "scenario_ids": IDS, "key_numbers": KEY_NUMBERS,
        "checks_total": len(checks), "checks_passed": passed,
        "checks_failed": len(checks) - passed, "checks": checks,
    }
    (ARTIFACTS / "scenario_result.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, default=json_default), encoding="utf-8")
    (ARTIFACTS / "scenario_transcript.json").write_text(
        json.dumps(transcript, ensure_ascii=False, indent=2, default=json_default), encoding="utf-8")
    print(f"\n==== 场景断言 {passed}/{len(checks)} 通过 ====")


def main() -> int:
    # 健康探针
    for _ in range(30):
        try:
            with urllib.request.urlopen(BASE + "/api/health", timeout=2) as r:
                if r.status == 200:
                    break
        except OSError:
            time.sleep(0.5)
    else:
        print("后端未启动")
        return 2

    JID = IDS["pottery_journal_id"]
    RID = IDS["report_id"]
    D1 = IDS["d1_batch_no"]
    SHIFT_Q = "trench=TREN-0007&date=2026-06-04&shift=night"

    # ---- 1. 初始班次视图 -------------------------------------------------
    view0 = call("01-初始班次视图", "GET", f"/api/review/shift?{SHIFT_Q}")
    check("初始状态=下载未完成(缺S2)", view0.get("state") == "download_incomplete", view0.get("state"))
    check("首段R1已下载且陶片=2",
          view0["segments"][0]["latest_batch_no"] == D1
          and view0["segments"][0]["downloaded_counts"].get("陶片") == 2)
    check("后半段未下载且件数为null(非0)",
          view0["segments"][1]["state"] == "not_downloaded"
          and view0["segments"][1]["downloaded_counts"] is None)
    neighbor_trenches = {n["trench"] for n in view0["excluded_neighbors"]}
    check("邻探方同晚记录被排除(TREN-0006在列且不在roster)",
          "TREN-0006" in neighbor_trenches
          and all(r["trench"] == "TREN-0007" for r in view0["roster"])
          and all(n["counts"].get("陶片") != 3 or n["trench"] != "TREN-0007"
                  for n in view0["excluded_neighbors"]))

    # ---- 2. 记录员补正 2 → 1 --------------------------------------------
    corr = call("02-记录员补正陶片2改1", "POST", f"/api/review/journal/{JID}/correct", {
        "recorder_id": "REC-NIGHT-04", "recorder_name": "记录员",
        "note": "复核更正：原记陶片2件中，1件为H711上部扰层混入的残片且与邻格重复计数，"
                "经拼对后实际为1件，据实更正为1件；本说明与第2轮日志绑定，供校核包回查。",
        "finding_counts": [{"name": "陶片", "count": 1, "unit": "件"}],
        "finding_text": "出土陶片1件",
        "occurred_at": "2026-06-04T21:05:00",
    }, expect_status=200)
    check("补正后轮次=R2", corr.get("round") == 2, corr.get("round"))
    check("补正后当前件数=1", corr.get("current_counts", {}).get("陶片") == 1, corr.get("current_counts"))

    journal_now = call("02b-通用日志接口核对补正", "GET", f"/api/daily_journal/{JID}")
    check("daily_journal 记录已更新为1件文本",
          journal_now.get("重要发现") == "出土陶片1件"
          and journal_now.get("findings")[0]["count"] == 1
          and journal_now.get("revision") == 2)
    check("R1原件2件保留在修订历史",
          any(h.get("round") == 1 and h.get("data", {}).get("findings", [{}])[0].get("count") == 2
              for h in journal_now.get("revision_history", [])))

    # ---- 3. 已下载首段 → 校核包 P1（冻结 R1） -----------------------------
    p1 = call("03-首段旧快照建包P1", "POST", "/api/review/packages", {
        "trench": "TREN-0007", "date": "2026-06-04", "shift": "night",
        "batch_nos": [D1],
        "created_by": "FIEL-0702", "created_by_name": "编写员 FIEL-0702",
        "occurred_at": "2026-06-04T21:12:00",
    }, expect_status=200)
    P1 = p1.get("package_no")
    check("P1包号=VP-...-R1-001", P1 == "VP-20260604-TREN0007-NIGHT-R1-001", P1)
    check("P1冻结采用陶片=2(补正前原件)", p1.get("counts", {}).get("陶片") == 2, p1.get("counts"))
    check("P1为部分包(缺S2)", p1.get("completeness") == "partial"
          and p1.get("missing_segments") == ["S2"])
    check("P1仅含首段2条记录且全部TREN-0007",
          len(p1.get("manifest", [])) == 2
          and all(e["trench"] == "TREN-0007" and e["segment_code"] == "S1"
                  for e in p1["manifest"]))
    check("P1不含R2更正说明(轮次隔离)",
          all(n.get("round") == 1 for n in p1.get("round_notes", [])))

    rev1 = call("04-校核P1通过(旧包归档)", "POST", f"/api/review/packages/{P1}/review", {
        "result": "校核通过", "reviewer_id": "REV-SHEN", "reviewer_name": "校核员沈知",
        "note": "首段R1下载快照与原记录核对一致：陶片2件、红烧土面1处，哈希无误；"
                "该包为补正前班次首段原件，予以校核归档；后半段及补正后轮次另行处理。",
        "occurred_at": "2026-06-04T21:18:00",
    }, expect_status=200)
    check("P1已校核", rev1.get("package", {}).get("review_status") == "校核通过")

    # ---- 4. 用 P1 第一次送审 → 回执应拦下 -------------------------------
    rc1 = call("05-P1首次送校核(应hold)", "POST", "/api/review/report-submissions", {
        "package_no": P1, "report_id": RID,
        "trench": "TREN-0007", "date": "2026-06-04", "shift": "night",
        "submitter_id": "FIEL-0702", "submitter_name": "编写员 FIEL-0702",
        "occurred_at": "2026-06-04T21:22:00",
    }, expect_status=200)
    R1 = rc1.get("receipt", {}).get("receipt_no")
    receipt1 = rc1.get("receipt", {})
    check("RC-001 包号", R1 == "RC-20260604-TREN0007-NIGHT-001", R1)
    check("首段旧包送审不能继续(can_proceed=False)",
          receipt1.get("can_proceed") is False and receipt1.get("decision") == "hold",
          {"decision": receipt1.get("decision"), "blockers": receipt1.get("blockers")})
    codes = {b.get("code") for b in receipt1.get("blockers", [])}
    check("回执指出轮次过时ROUND_STALE", "ROUND_STALE" in codes, codes)
    check("回执指出缺后半段SEGMENT_MISSING", "SEGMENT_MISSING" in codes, codes)
    check("回执冻结实际采用件数=陶片2",
          receipt1.get("adopted", {}).get("counts", {}).get("陶片") == 2)
    check("回执给出补轮动作(按R2重取+补S2)",
          any("第 2 轮" in a and "首段" in a for a in receipt1.get("next_actions", []))
          and any("S2" in a or "后半段" in a for a in receipt1.get("next_actions", [])),
          receipt1.get("next_actions"))

    report_after_hold = call("05b-送审被拦下后报告状态", "GET", f"/api/field_report/{RID}")
    check("被拦下时报告仍为编写中(未误推进)", report_after_hold.get("status") == "编写中",
          report_after_hold.get("status"))
    check("报告档案已关联P1与班次/回执",
          report_after_hold.get("校核包号") == P1
          and report_after_hold.get("下载班次") == "TREN-0007|2026-06-04|night"
          and report_after_hold.get("校核回执号") == R1)

    # ---- 5. 传输失败语义 -------------------------------------------------
    fail_demo = call("06a-TREN-0012下载传输失败", "POST", "/api/review/downloads", {
        "trench": "TREN-0012", "date": "2026-06-04", "shift": "night",
        "segments": ["S1"], "operator_id": "FIEL-0702",
        "occurred_at": "2026-06-04T21:28:00", "simulate_failure": True,
        "failure_error": "传输中断：下载连接被重置，分段资料未送达",
    }, expect_status=200)
    check("失败批次已登记status=failed",
          fail_demo.get("status") == "failed" and fail_demo.get("batch", {}).get("manifest") == []
          and fail_demo.get("batch", {}).get("counts") is None)
    view12 = call("06b-TREN-0012班次视图(失败态)", "GET",
                  "/api/review/shift?trench=TREN-0012&date=2026-06-04&shift=night")
    check("失败对照班state=transfer_failed", view12.get("state") == "transfer_failed", view12.get("state"))
    seg12 = view12["segments"][0]
    check("失败段件数为null而非0", seg12["downloaded_counts"] is None
          and seg12["downloaded_piece_total"] is None)
    pkg_fail = call("06c-对失败班强行建包应409", "POST", "/api/review/packages", {
        "trench": "TREN-0012", "date": "2026-06-04", "shift": "night",
        "segments": ["S1"], "occurred_at": "2026-06-04T21:29:00",
    }, expect_status=409)
    check("失败段建包被拒TRANSFER_FAILED", pkg_fail.get("error") == "TRANSFER_FAILED",
          pkg_fail.get("error"))

    fail_s2 = call("07a-本班S2首次下载传输失败", "POST", "/api/review/downloads", {
        "trench": "TREN-0007", "date": "2026-06-04", "shift": "night",
        "segments": ["S2"], "operator_id": "FIEL-0702",
        "occurred_at": "2026-06-04T21:35:00", "simulate_failure": True,
    }, expect_status=200)
    check("S2失败尝试批次号-001",
          fail_s2.get("batch", {}).get("batch_no") == "DL-20260604-TREN0007-NIGHT-S2-R2-001",
          fail_s2.get("batch", {}).get("batch_no"))
    view_mid = call("07b-失败后班次视图", "GET", f"/api/review/shift?{SHIFT_Q}")
    check("本班瞬时state=transfer_failed且S2失败",
          view_mid.get("state") == "transfer_failed" and "S2" in view_mid["failed_segments"])

    # ---- 6. 补正后取完夜班资料 -------------------------------------------
    ok_s2 = call("08a-S2重试下载成功(R2)", "POST", "/api/review/downloads", {
        "trench": "TREN-0007", "date": "2026-06-04", "shift": "night",
        "segments": ["S2"], "operator_id": "FIEL-0702",
        "occurred_at": "2026-06-04T21:42:00",
    }, expect_status=200)
    B_S2 = ok_s2["batch"]["batch_no"]
    check("S2成功重试批次-002且含兽骨1",
          B_S2 == "DL-20260604-TREN0007-NIGHT-S2-R2-002"
          and ok_s2["batch"]["counts"].get("兽骨") == 1, ok_s2["batch"].get("counts"))

    ok_s1r2 = call("08b-首段按R2重新下载(对齐同轮)", "POST", "/api/review/downloads", {
        "trench": "TREN-0007", "date": "2026-06-04", "shift": "night",
        "segments": ["S1"], "operator_id": "FIEL-0702",
        "occurred_at": "2026-06-04T21:48:00",
    }, expect_status=200)
    B_S1R2 = ok_s1r2["batch"]["batch_no"]
    check("S1 R2批次号且陶片已=1",
          B_S1R2 == "DL-20260604-TREN0007-NIGHT-S1-R2-001"
          and ok_s1r2["batch"]["counts"].get("陶片") == 1
          and ok_s1r2["batch"]["counts"].get("红烧土面") == 1, ok_s1r2["batch"].get("counts"))

    view_done = call("08c-取完后班次视图", "GET", f"/api/review/shift?{SHIFT_Q}")
    check("班次最终download_complete且轮次current",
          view_done.get("state") == "download_complete" and view_done.get("round_state") == "current",
          {"state": view_done.get("state"), "round_state": view_done.get("round_state")})
    check("最终live_counts陶片=1", view_done.get("live_counts", {}).get("陶片") == 1)

    # ---- 7. 跨轮混包必须拒绝 ---------------------------------------------
    mismatch = call("09-跨轮混包P1(R1)+S2(R2)应409", "POST", "/api/review/packages", {
        "trench": "TREN-0007", "date": "2026-06-04", "shift": "night",
        "batch_nos": [D1, B_S2], "occurred_at": "2026-06-04T21:50:00",
    }, expect_status=409)
    check("跨轮合并被ROUND_MISMATCH拒绝", mismatch.get("error") == "ROUND_MISMATCH"
          and set(mismatch.get("details", {}).get("rounds", [])) == {1, 2},
          mismatch.get("error"))

    # ---- 8. 同轮完整包 P2 -------------------------------------------------
    p2 = call("10-同轮完整包P2", "POST", "/api/review/packages", {
        "trench": "TREN-0007", "date": "2026-06-04", "shift": "night",
        "batch_nos": [B_S1R2, B_S2],
        "created_by": "FIEL-0702", "created_by_name": "编写员 FIEL-0702",
        "occurred_at": "2026-06-04T21:55:00",
    }, expect_status=200)
    P2 = p2.get("package_no")
    check("P2包号=VP-...-R2-001", P2 == "VP-20260604-TREN0007-NIGHT-R2-001", P2)
    check("P2完整complete", p2.get("completeness") == "complete" and p2.get("missing_segments") == [])
    check("P2采用陶片=1(补正后实际件数)", p2.get("counts", {}).get("陶片") == 1, p2.get("counts"))
    check("P2含全部4条本班记录且无邻探方",
          len(p2.get("manifest", [])) == 4
          and all(e["trench"] == "TREN-0007" for e in p2["manifest"])
          and {e["journal_id"] for e in p2["manifest"]} == {19, 20, 21, 22})
    check("P2所有快照同为R2", all(e["log_round"] == 2 for e in p2["manifest"]))
    r2_notes = p2.get("round_notes", [])
    check("P2冻结R2更正说明(陶片2改1)",
          any(n.get("round") == 2 and "更正为1件" in n.get("note", "") for n in r2_notes),
          r2_notes)
    check("P2哈希存在且为64位sha256", bool(p2.get("manifest_hash")) and len(p2["manifest_hash"]) == 64)

    # ---- 9. 报告正式送校核（P2） -----------------------------------------
    rc2 = call("11-P2正式送校核(应受理)", "POST", "/api/review/report-submissions", {
        "package_no": P2, "report_id": RID,
        "trench": "TREN-0007", "date": "2026-06-04", "shift": "night",
        "submitter_id": "FIEL-0702", "submitter_name": "编写员 FIEL-0702",
        "occurred_at": "2026-06-04T22:00:00",
    }, expect_status=200)
    R2 = rc2.get("receipt", {}).get("receipt_no")
    receipt2 = rc2.get("receipt", {})
    check("RC-002 包号", R2 == "RC-20260604-TREN0007-NIGHT-002", R2)
    check("正式送审可继续(accepted)",
          receipt2.get("can_proceed") is True and receipt2.get("decision") == "accepted"
          and receipt2.get("blockers") == [])
    check("RC-002实际采用陶片=1",
          receipt2.get("adopted", {}).get("counts", {}).get("陶片") == 1
          and receipt2.get("adopted", {}).get("round") == 2)

    report_now = call("11b-报告状态流转与关联", "GET", f"/api/field_report/{RID}")
    check("报告已进入待校核", report_now.get("status") == "待校核"
          and report_now.get("报告状态") == "待校核")
    check("报告关联P2/班次/RC2/采用件数1",
          report_now.get("校核包号") == P2
          and report_now.get("校核回执号") == R2
          and report_now.get("采用轮次") == 2
          and report_now.get("采用件数", {}).get("陶片") == 1,
          {k: report_now.get(k) for k in ("校核包号", "校核回执号", "采用轮次", "采用件数", "送审结论")})

    # ---- 10. 回执回查 / 旧包查回 / 空班 ----------------------------------
    rc2_get = call("12a-接收者重开RC-002回执", "GET", f"/api/review/receipts/{R2}")
    check("回执可回查且冻结陶片1", rc2_get.get("adopted", {}).get("counts", {}).get("陶片") == 1
          and rc2_get.get("package", {}).get("package_no") == P2)
    rc1_get = call("12b-重开RC-001旧回执(冻结陶片2)", "GET", f"/api/review/receipts/{R1}")
    check("旧回执仍显示当时采用陶片2", rc1_get.get("adopted", {}).get("counts", {}).get("陶片") == 2
          and rc1_get.get("can_proceed") is False)

    old_pkgs = call("12c-按班次+原件数陶片2查旧包", "GET",
                    "/api/review/packages" + qs(trench="TREN-0007", date="2026-06-04",
                                               shift="night", finding="陶片", count=2))
    old_nos = [p["package_no"] for p in old_pkgs.get("items", [])]
    check("照原件数2+班次查回已校核旧包P1", old_nos == [P1]
          and old_pkgs["items"][0]["review_status"] == "校核通过", old_nos)

    all_pkgs = call("12d-该班次全部包", "GET",
                    "/api/review/packages?trench=TREN-0007&date=2026-06-04&shift=night")
    check("班次下共2个包P1/R1与P2/R2",
          sorted(p["package_no"] for p in all_pkgs.get("items", [])) == sorted([P1, P2]))

    empty_open = call("13-空班TREN-0011打开导出", "POST", "/api/review/shifts/open", {
        "trench": "TREN-0011", "date": "2026-06-04", "shift": "night",
        "operator_id": "FIEL-0702", "operator_name": "编写员 FIEL-0702",
        "occurred_at": "2026-06-04T22:15:00",
    })
    check("空班state=empty且无工作记录",
          empty_open.get("state") == "empty" and empty_open.get("has_work_records") is False
          and empty_open.get("roster") == [])
    empty_view = call("13b-空班视图复核", "GET",
                      "/api/review/shift?trench=TREN-0011&date=2026-06-04&shift=night")
    check("空班与下载未完成可区分",
          empty_view.get("state") == "empty"
          and view_done.get("state") == "download_complete"
          and view12.get("state") == "transfer_failed")

    # ---- 汇总落盘 ---------------------------------------------------------
    KEY_NUMBERS.update({
        "P1_old_round_package": P1,
        "RC1_hold_receipt": R1,
        "P2_final_package": P2,
        "RC2_accepted_receipt": R2,
        "S2_failed_batch": "DL-20260604-TREN0007-NIGHT-S2-R2-001",
        "S2_success_batch": B_S2,
        "S1_R2_batch": B_S1R2,
        "adopted_count_final": {"陶片": 1},
        "old_package_original_count": {"陶片": 2},
    })
    dump_artifacts()
    print(json.dumps(KEY_NUMBERS, ensure_ascii=False, indent=2))
    passed = sum(1 for c in checks if c["pass"])
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    try:
        exit_code = main()
    except Exception as exc:  # 即使中途异常也保留已记录的 transcript
        import traceback
        traceback.print_exc()
        dump_artifacts()
        exit_code = 1
    sys.exit(exit_code)
