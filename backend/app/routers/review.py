"""校核日志包接口：班次、补正轮次、分段下载、校核包、送审回执与跨天复核。

固定路径 /api/review/... 在 main.py 中先于通用 /api/{module} 路由注册。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.services.review_package import ReviewError, review_service

router = APIRouter(prefix="/api/review", tags=["校核日志包"])


def _run(fn: Any, *args: Any, **kwargs: Any) -> Any:
    try:
        return fn(*args, **kwargs)
    except ReviewError as exc:
        return JSONResponse(
            status_code=exc.http_status,
            content={"ok": False, "error": exc.code,
                     "message": exc.message, "details": exc.details},
        )


# ---- 请求模型 -----------------------------------------------------------

class ShiftOpenIn(BaseModel):
    trench: str
    date: str
    shift: str = "night"
    operator_id: str = ""
    operator_name: str = "编写员"
    occurred_at: str | None = None


class CorrectionIn(BaseModel):
    note: str = Field(..., description="更正说明（必填，随轮次冻结入包）")
    recorder_id: str = ""
    recorder_name: str = "记录员"
    finding_counts: list[dict[str, Any]] | None = None
    finding_text: str | None = None
    occurred_at: str | None = None


class DownloadIn(BaseModel):
    trench: str
    date: str
    shift: str = "night"
    segments: list[str] = Field(default_factory=lambda: ["S1", "S2"])
    operator_id: str = "FIEL-0702"
    operator_name: str = "编写员"
    occurred_at: str | None = None
    simulate_failure: bool = False
    failure_error: str | None = None


class PackageCreateIn(BaseModel):
    trench: str
    date: str
    shift: str = "night"
    batch_nos: list[str] | None = None
    segments: list[str] | None = None
    package_no: str | None = None
    created_by: str = "FIEL-0702"
    created_by_name: str = "编写员"
    occurred_at: str | None = None


class PackageReviewIn(BaseModel):
    result: str = "校核通过"
    reviewer_id: str = ""
    reviewer_name: str = "校核人"
    note: str = ""
    occurred_at: str | None = None


class RecheckIn(BaseModel):
    checked_by: str = "校核人"
    checked_at: str | None = None
    note: str = ""


class SubmissionIn(BaseModel):
    package_no: str
    report_id: int | None = None
    report_code: str | None = None
    trench: str | None = None
    date: str | None = None
    shift: str | None = None
    submitter_id: str = "FIEL-0702"
    submitter_name: str = "编写员"
    occurred_at: str | None = None


# ---- 元数据与班次 --------------------------------------------------------

@router.get("")
def review_root() -> dict[str, Any]:
    """子系统根路径：能力与端点目录，便于探活与发现。"""
    return review_service.meta()


@router.get("/meta")
def meta() -> dict[str, Any]:
    return review_service.meta()


@router.get("/shift")
def shift_view(trench: str, date: str, shift: str = "night") -> dict[str, Any]:
    return _run(review_service.shift_view, trench=trench, date=date, shift=shift)


@router.post("/shifts/open")
def open_shift(payload: ShiftOpenIn) -> Any:
    return _run(
        review_service.open_shift,
        trench=payload.trench, date=payload.date, shift=payload.shift,
        operator_id=payload.operator_id, operator_name=payload.operator_name,
        occurred_at=payload.occurred_at,
    )


# ---- 补正 ---------------------------------------------------------------

@router.post("/journal/{journal_id}/correct")
def correct_journal(journal_id: int, payload: CorrectionIn) -> Any:
    return _run(
        review_service.correct_journal,
        journal_id=journal_id, note=payload.note,
        recorder_id=payload.recorder_id, recorder_name=payload.recorder_name,
        finding_counts=payload.finding_counts, finding_text=payload.finding_text,
        occurred_at=payload.occurred_at,
    )


# ---- 下载批次 -----------------------------------------------------------

@router.post("/downloads")
def create_download(payload: DownloadIn) -> Any:
    segments = payload.segments or ["S1", "S2"]
    # 单段调用直接返回该段下载结果（含 batch），失败尝试也以领域记录形式返回。
    if len(segments) == 1 and segments[0] != "ALL":
        return _run(
            review_service.record_download,
            trench=payload.trench, date=payload.date, shift=payload.shift,
            segment=segments[0], operator_id=payload.operator_id,
            operator_name=payload.operator_name, occurred_at=payload.occurred_at,
            simulate_failure=payload.simulate_failure,
            failure_error=payload.failure_error,
        )
    # 多段或 ALL：逐段下载并返回汇总。
    fail_segments = segments if payload.simulate_failure else None
    return _run(
        review_service.download_shift,
        trench=payload.trench, date=payload.date, shift=payload.shift,
        segments=segments, operator_id=payload.operator_id,
        operator_name=payload.operator_name, occurred_at=payload.occurred_at,
        simulate_failure_segments=fail_segments,
    )


@router.get("/downloads")
def list_downloads(trench: str | None = None, date: str | None = None,
                  shift: str | None = None, shift_key: str | None = None) -> dict[str, Any]:
    batches = _run(review_service.list_batches, shift_key=shift_key,
                   trench=trench, date=date, shift=shift)
    return {"ok": True, "items": batches, "total": len(batches)}


# ---- 校核包 -------------------------------------------------------------

@router.post("/packages")
def create_package(payload: PackageCreateIn) -> Any:
    return _run(
        review_service.create_package,
        trench=payload.trench, date=payload.date, shift=payload.shift,
        batch_nos=payload.batch_nos, segments=payload.segments,
        package_no=payload.package_no, created_by=payload.created_by,
        created_by_name=payload.created_by_name, occurred_at=payload.occurred_at,
    )


@router.get("/packages")
def list_packages(trench: str | None = None, date: str | None = None,
                  shift: str | None = None, package_no: str | None = None,
                  review_status: str | None = None, reviewed: bool | None = None,
                  finding: str | None = None, count: int | None = None,
                  round: int | None = None) -> dict[str, Any]:
    items = _run(review_service.list_packages, trench=trench, date=date, shift=shift,
                 package_no=package_no, review_status=review_status, reviewed=reviewed,
                 finding=finding, count=count, round_no=round)
    return {"ok": True, "items": items, "total": len(items)}


@router.get("/packages/{package_no}")
def get_package(package_no: str) -> Any:
    return _run(review_service.get_package, package_no)


@router.post("/packages/{package_no}/review")
def review_package(package_no: str, payload: PackageReviewIn) -> Any:
    return _run(
        review_service.review_package, package_no, result=payload.result,
        reviewer_id=payload.reviewer_id, reviewer_name=payload.reviewer_name,
        note=payload.note, occurred_at=payload.occurred_at,
    )


@router.post("/packages/{package_no}/recheck")
def recheck_package(package_no: str, payload: RecheckIn) -> Any:
    return _run(
        review_service.verify_package, package_no,
        checked_by=payload.checked_by, checked_at=payload.checked_at, note=payload.note,
    )


# ---- 报告送校核与回执 ----------------------------------------------------

@router.post("/report-submissions")
def create_submission(payload: SubmissionIn) -> Any:
    return _run(
        review_service.create_submission,
        package_no=payload.package_no, report_id=payload.report_id,
        report_code=payload.report_code, trench=payload.trench, date=payload.date,
        shift=payload.shift, submitter_id=payload.submitter_id,
        submitter_name=payload.submitter_name, occurred_at=payload.occurred_at,
    )


@router.get("/report-submissions")
def list_submissions(report_code: str | None = None,
                     package_no: str | None = None) -> dict[str, Any]:
    receipts = _run(review_service.list_receipts, package_no=package_no,
                    report_code=report_code)
    return {"ok": True, "items": receipts, "total": len(receipts)}


@router.get("/receipts/{receipt_no}")
def get_receipt(receipt_no: str) -> Any:
    return _run(review_service.get_receipt, receipt_no)
