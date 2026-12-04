/** 校核日志包接口封装：班次视图、补正、分段下载、校核包、送审回执、跨天复核。 */
import { request } from './client'

export type ApiError = Error & { status?: number; details?: Record<string, unknown>; code?: string }

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await request(path, init)
  const text = await response.text()
  let data: any = null
  try {
    data = text ? JSON.parse(text) : null
  } catch {
    data = { _raw: text }
  }
  if (!response.ok || (data && data.ok === false)) {
    const error = new Error(data?.message || `接口返回 ${response.status}`) as ApiError
    error.status = response.status
    error.code = data?.error
    error.details = data?.details
    throw error
  }
  return data as T
}

function post<T>(path: string, body: Record<string, unknown>): Promise<T> {
  return call<T>(path, { method: 'POST', body: JSON.stringify(body) })
}

export interface ShiftSegment {
  segment_code: string
  segment_name: string
  work_records: number
  state: 'not_downloaded' | 'transfer_failed' | 'downloaded' | string
  latest_batch_no: string | null
  latest_status: string | null
  latest_error: string | null
  latest_round: number | null
  latest_succeeded_batch_no: string | null
  downloaded_counts: Record<string, number> | null
  downloaded_piece_total: number | null
  attempts: number
}

export interface ShiftView {
  ok: boolean
  shift_key: string
  trench: string
  date: string
  shift_code: string
  shift_name: string
  session_exists: boolean
  opened_by: string
  opened_by_name: string
  opened_at: string | null
  current_round: number
  round_notes: Array<{ round: number; at: string; recorder: string; note: string }>
  state: 'empty' | 'download_incomplete' | 'transfer_failed' | 'download_complete' | string
  state_label: string
  has_work_records: boolean
  download_completed: boolean
  round_state: 'current' | 'stale' | string
  stale_segments: string[]
  missing_segments: string[]
  failed_segments: string[]
  plan: Array<{ code: string; name: string }>
  segments: ShiftSegment[]
  roster: Array<Record<string, any>>
  live_counts: Record<string, number>
  excluded_neighbors: Array<Record<string, any>>
  exclusion_rule: string
}

export interface PackageSummary {
  package_no: string
  shift_key: string
  trench: string
  date: string
  shift_code: string
  shift_name: string
  log_round: number
  segments: string[]
  batch_nos: string[]
  counts: Record<string, number>
  unit_counts: Array<{ name: string; count: number; unit: string }>
  piece_total: number
  manifest_hash: string
  completeness: 'complete' | 'partial' | string
  missing_segments: string[]
  round_notes: Array<Record<string, any>>
  created_by_name: string
  created_at: string
  review_status: string
  reviewed_by_name: string
  reviewed_at: string
  review_note: string
  manifest?: Array<Record<string, any>>
  batches?: Array<Record<string, any>>
}

export interface Receipt {
  receipt_no: string
  decision: 'accepted' | 'hold' | string
  can_proceed: boolean
  decision_label: string
  created_at: string
  submitter_name: string
  report: { report_id: number; report_code: string; site_code: string; chapter: string; writer: string; status_before: string }
  shift: Record<string, any>
  package: Record<string, any>
  adopted: { round: number; counts: Record<string, number>; unit_counts: any[]; piece_total: number; records: number; round_notes: any[] }
  blockers: Array<Record<string, any>>
  missing_rounds: Array<Record<string, any>>
  next_actions: string[]
}

export const reviewApi = {
  meta: () => call<Record<string, any>>('/api/review/meta'),
  shift: (trench: string, date: string, shift = 'night') =>
    call<ShiftView>(`/api/review/shift?${new URLSearchParams({ trench, date, shift })}`),
  openShift: (body: Record<string, unknown>) => post<ShiftView>('/api/review/shifts/open', body),
  correct: (journalId: number, body: Record<string, unknown>) =>
    post<Record<string, any>>(`/api/review/journal/${journalId}/correct`, body),
  download: (body: Record<string, unknown>) => post<Record<string, any>>('/api/review/downloads', body),
  listBatches: (params: Record<string, string> = {}) =>
    call<{ items: Array<Record<string, any>>; total: number }>(
      `/api/review/downloads?${new URLSearchParams(params)}`,
    ),
  createPackage: (body: Record<string, unknown>) => post<PackageSummary>('/api/review/packages', body),
  listPackages: (params: Record<string, string> = {}) =>
    call<{ items: PackageSummary[]; total: number }>(
      `/api/review/packages?${new URLSearchParams(params)}`,
    ),
  getPackage: (no: string) => call<PackageSummary>(`/api/review/packages/${encodeURIComponent(no)}`),
  reviewPackage: (no: string, body: Record<string, unknown>) =>
    post<{ ok: boolean; package: PackageSummary; message: string }>(
      `/api/review/packages/${encodeURIComponent(no)}/review`, body),
  recheckPackage: (no: string, body: Record<string, unknown>) =>
    post<Record<string, any>>(`/api/review/packages/${encodeURIComponent(no)}/recheck`, body),
  submit: (body: Record<string, unknown>) =>
    post<{ ok: boolean; receipt: Receipt; message: string }>('/api/review/report-submissions', body),
  getReceipt: (no: string) => call<Receipt>(`/api/review/receipts/${encodeURIComponent(no)}`),
}
