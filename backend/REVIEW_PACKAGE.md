# 校核日志包（Review Package）

解决「探方发掘日志随补正变化，送田野报告校核时核不准先前下载的是哪一班、哪一轮」的问题。
实现位于 `app/services/review_package.py`（领域服务 + SQLite 持久化表 `rp_*`）与
`app/routers/review.py`（`/api/review/**`），前端工作台新增「校核日志包」页
（`frontend/src/views/ReviewPackageView.vue`，路由 `/review-packages`）。

## 核心概念

| 概念 | 含义 |
| --- | --- |
| 下载班次 shift | `探方 + 发掘日期 + 班次`（如 `TREN-0007\|2026-06-04\|night`），夜班/白班 |
| 段次 segment | 班内分段：`S1 首段`、`S2 后半段`，由日志行的 `段次代码` 标记 |
| 日志轮次 round | 每次补正使班次 `current_round + 1`；更正说明挂在该轮 `round_notes` |
| 下载批次 DownloadBatch | 一次分段下载的不可变快照：记录投影、发现件数、单位明细、sha256 哈希；失败尝试 `status=failed`，无快照、件数为 `null` |
| 校核日志包 ReviewPackage | 同一轮的若干成功批次合并而成；**跨轮合并返回 409 `ROUND_MISMATCH`**；含冻结清单、件数、同轮更正说明、哈希、完整性（complete/partial） |
| 送审回执 Receipt | 田野报告送校核时把 `报告 ↔ 校核包 ↔ 班次` 绑定后冻结的当次回执：实际采用件数、blockers、待补轮次/段次、下一步动作 |
| 跨天复核 recheck | 凭同一包号重算哈希并核对关联回执；写入 `rp_rechecks` |

班次状态机 `GET /api/review/shift` 的 `state`：

* `empty`：本班确无工作记录（与下载无关）；
* `transfer_failed`：某段最近一次下载尝试失败（件数 `null`=未知，**不会显示成 0**）；
* `download_incomplete`：有记录但仍有段次从未成功下载；
* `download_complete`：计划段次均有成功快照（另有 `round_state=current/stale` 表示快照是否对齐最新补正轮）。

清单过滤严格使用 `所属探方 == 目标探方`；同晚邻探方记录只出现在响应的
`excluded_neighbors` 审计列表中，永不进入 roster/包清单。

## 接口一览（前缀 `/api/review`）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/meta` | 能力与端点目录 |
| GET | `/shift?trench=&date=&shift=night` | 班次视图：状态、分段覆盖、冻结/实时件数、邻探方排除清单 |
| POST | `/shifts/open` | 打开/建立班次导出（幂等），body `{trench,date,shift,operator_id,operator_name,occurred_at?}` |
| POST | `/journal/{journal_id}/correct` | 记录员补正，body `{note(必填),recorder_*,finding_counts:[{name,count,unit}],finding_text,occurred_at?}`，产生新一轮 |
| POST | `/downloads` | 下载分段；单段 `segments:["S1"]` 返回单批次结果；`["ALL"]` 或多段返回 `{results}`；`simulate_failure:true` 登记失败尝试 |
| GET | `/downloads?trench=&date=&shift=` | 下载批次历史 |
| POST | `/packages` | 建包：`{trench,date,shift,batch_nos?}` 显式指定批次，或 `{segments?}` 取各段最新成功批次；强制同轮 |
| GET | `/packages?...&finding=陶片&count=2&reviewed=true` | 包列表，可按班次/原件数/校核状态查回旧包 |
| GET | `/packages/{package_no}` | 包详情（含 manifest、batches、round_notes） |
| POST | `/packages/{package_no}/review` | 校核结论 `{result: 校核通过\|退回补轮\|校核存疑, reviewer_*, note}` |
| POST | `/packages/{package_no}/recheck` | 跨天同包号哈希复核 `{checked_by,checked_at?,note?}` |
| POST | `/report-submissions` | 田野报告送校核：`{package_no,report_id?|report_code?,trench?,date?,shift?,submitter_*}`；受理时把报告状态推进到「待校核」并写入 `校核包号/下载班次/校核回执号/采用轮次/采用件数`；不满足同轮完整时返回 `decision=hold,can_proceed=false` 回执且不推进报告状态 |
| GET | `/receipts/{receipt_no}` | 接收者重开当次回执（冻结内容） |
| GET | `/report-submissions?report_code=` | 按报告查全部回执 |

错误响应统一为 `{ok:false,error,message,details}`，常见状态码：400 参数/说明缺失、
404 不存在、409 轮次不一致/段未下载/传输失败/班次不匹配。

## 场景复现

```bash
cd /workspace/backend
.venv/bin/python scripts/setup_scenario.py      # 幂等写入场景初始状态
./run.sh                                          # 或 .venv/bin/uvicorn app.main:app --port 8000
.venv/bin/python scripts/run_scenario.py         # 63 项端到端断言，产出 artifacts 转录
# 重启后端进程后（验证持久化）：
.venv/bin/python scripts/next_day_recheck.py      # 隔天同包号复核，9 项断言
```

产物在 `/workspace/artifacts/`：`scenario_ids.json`、`scenario_transcript.json`
（全部请求/响应）、`scenario_result.json`（断言）、`next_day_recheck.json`。

场景固定数据：编写员 `FIEL-0702`；`TREN-0007 / 2026-06-04 / 夜班`；
首段批次 `DL-20260604-TREN0007-NIGHT-S1-R1-001`（补正前 R1，陶片 2 件）；
记录员补正为陶片 1 件（R2 + 更正说明）；后半段 S2 先有一次失败尝试
`...-S2-R2-001(failed)`，重试成功 `...-S2-R2-002`；首段按 R2 重取
`...-S1-R2-001`；旧包 `VP-...-R1-001`（陶片 2，已校核通过）；
最终包 `VP-...-R2-001`（完整，陶片 1）；回执
`RC-...-001(hold)` 与 `RC-...-002(accepted)`；报告 `FIEL-20260604`（id 19）进入待校核。
邻探方 `TREN-0006` 同晚夜班陶片 3 件记录（journal id 23）始终被排除。
