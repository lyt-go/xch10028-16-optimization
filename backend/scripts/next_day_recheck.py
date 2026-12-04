#!/usr/bin/env python3
"""隔天（场景时间 2026-06-05 09:15）用同一个包号复核当时的报告。

在后端进程重启之后运行，验证：
  * P2 包号 VP-20260604-TREN0007-NIGHT-R2-001 仍可打开，哈希完整性通过；
  * 冻结采用件数仍是陶片 1 件，关联回执 RC-...-002 与报告 FIEL-20260604；
  * 旧包 P1 仍可按班次 + 原件数陶片=2 查回（已校核状态）；
  * 旧回执 RC-...-001 仍冻结当时的陶片 2 件与补轮提示。
输出 /workspace/artifacts/next_day_recheck.json。
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlencode

BASE = "http://127.0.0.1:8000"
ARTIFACTS = Path("/workspace/artifacts")
P2 = "VP-20260604-TREN0007-NIGHT-R2-001"
P1 = "VP-20260604-TREN0007-NIGHT-R1-001"
RC2 = "RC-20260604-TREN0007-NIGHT-002"
RC1 = "RC-20260604-TREN0007-NIGHT-001"
NEXT_DAY = "2026-06-05T09:15:00"


def call(method: str, path: str, body: dict | None = None) -> dict:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return {"_http_error": exc.code,
                **json.loads(exc.read().decode("utf-8") or "{}")}


def main() -> int:
    out: dict = {"scenario_next_day": NEXT_DAY, "checks": []}

    def record(name: str, ok: bool, detail=None) -> None:
        out["checks"].append({"name": name, "pass": bool(ok), "detail": detail})
        print(f"[{'PASS' if ok else 'FAIL'}] {name}"
              + (f" :: {json.dumps(detail, ensure_ascii=False)[:400]}" if detail is not None else ""))

    # 1. 同一包号跨天完整性复核（服务已重启，数据来自 SQLite）
    verify = call("POST", f"/api/review/packages/{P2}/recheck", {
        "checked_by": "校核员沈知", "checked_at": NEXT_DAY,
        "note": "隔天复核：以同一包号核对6月4日夜班报告所采用的日志轮次与件数",
    })
    out["p2_recheck"] = verify
    record("P2 跨天 recheck 哈希一致", verify.get("integrity_ok") is True,
           {"hash_match": verify.get("hash_match"), "stored": verify.get("stored_hash", "")[:12]})
    record("P2 冻结采用件数仍为陶片1",
           verify["frozen"]["counts"].get("陶片") == 1, verify["frozen"]["counts"])
    record("P2 仍为 complete/R2/校核状态保留",
           verify["frozen"]["completeness"] == "complete"
           and verify["frozen"]["round"] == 2
           and verify["frozen"]["review_status"] in ("待校核", "校核通过"),
           {"completeness": verify["frozen"]["completeness"],
            "review_status": verify["frozen"]["review_status"]})
    record("P2 关联回执 RC2 仍在",
           any(r["receipt_no"] == RC2 and r["decision"] == "accepted"
               for r in verify.get("linked_receipts", [])),
           verify.get("linked_receipts"))

    # 2. 接收者重开当次回执
    rc2 = call("GET", f"/api/review/receipts/{RC2}")
    out["rc2_reopen"] = {k: rc2.get(k) for k in
                         ("receipt_no", "decision", "can_proceed", "adopted", "package", "report")}
    record("RC2 重开：实际采用陶片1、round2、报告 FIEL-20260604",
           rc2["adopted"]["counts"].get("陶片") == 1
           and rc2["adopted"]["round"] == 2
           and rc2["report"]["report_code"] == "FIEL-20260604"
           and rc2["can_proceed"] is True)

    rc1 = call("GET", f"/api/review/receipts/{RC1}")
    out["rc1_reopen"] = {"receipt_no": rc1.get("receipt_no"),
                         "decision": rc1.get("decision"),
                         "can_proceed": rc1.get("can_proceed"),
                         "adopted_counts": rc1.get("adopted", {}).get("counts"),
                         "blocker_codes": [b.get("code") for b in rc1.get("blockers", [])]}
    record("RC1 旧回执仍冻结陶片2且为 hold",
           rc1["adopted"]["counts"].get("陶片") == 2 and rc1["can_proceed"] is False)

    # 3. 旧包照原件数 + 班次查回
    q = urlencode({"trench": "TREN-0007", "date": "2026-06-04",
                   "shift": "night", "finding": "陶片", "count": 2})
    old = call("GET", f"/api/review/packages?{q}")
    old_nos = [p["package_no"] for p in old["items"]]
    out["old_packages_count_2"] = old["items"]
    record("按原件数陶片2+班次查回旧包 P1（已校核）",
           old_nos == [P1] and old["items"][0]["review_status"] == "校核通过", old_nos)

    qall = urlencode({"trench": "TREN-0007", "date": "2026-06-04", "shift": "night"})
    allpk = call("GET", f"/api/review/packages?{qall}")
    out["shift_packages"] = [{"package_no": p["package_no"], "round": p["log_round"],
                              "counts": p["counts"], "completeness": p["completeness"],
                              "review_status": p["review_status"]} for p in allpk["items"]]
    record("同班两包 P1(R1,2件) 与 P2(R2,1件) 均可查",
           {p["package_no"] for p in allpk["items"]} == {P1, P2})

    # 4. 报告档案当前关联仍指向 P2
    report = call("GET", "/api/field_report/19")
    out["report"] = {k: report.get(k) for k in
                     ("报告编号", "status", "校核包号", "下载班次", "校核回执号",
                      "采用轮次", "采用件数", "送审结论")}
    record("报告 FIEL-20260604 仍关联 P2/RC2 且状态待校核",
           report.get("校核包号") == P2 and report.get("校核回执号") == RC2
           and report.get("status") == "待校核"
           and report.get("采用件数", {}).get("陶片") == 1)

    passed = sum(1 for c in out["checks"] if c["pass"])
    out["checks_passed"] = passed
    out["checks_total"] = len(out["checks"])
    ARTIFACTS.joinpath("next_day_recheck.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n==== 隔天复核 {passed}/{len(out['checks'])} 通过；结果已写 next_day_recheck.json ====")
    return 0 if passed == len(out["checks"]) else 1


if __name__ == "__main__":
    sys.exit(main())
