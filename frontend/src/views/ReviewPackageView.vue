<template>
  <section class="page review-page">
    <header class="page-head">
      <div>
        <h2>校核日志包</h2>
        <p class="page-desc">
          把「下载班次 → 分段快照 → 同轮校核包 → 送审回执」固化为可回查证据：包内记录、发现件数与更正说明锁定同一轮日志；
          报告送校核关联包号与班次，接收者凭回执即可核实际采用件数与待补轮次。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn primary" type="button" data-testid="load-scenario" @click="loadScenario">载入 6月4日夜班场景</button>
      </div>
    </header>

    <div v-if="message" class="review-message" :class="message.type" data-testid="review-message">
      <span>{{ message.text }}</span>
      <button class="link" type="button" @click="message = null">×</button>
    </div>
    <pre v-if="errorDetail" class="review-error-detail" data-testid="error-detail">{{ errorDetail }}</pre>

    <!-- 班次条件 -->
    <form class="filter-bar" @submit.prevent="loadShift()">
      <label class="filter-item"><span>探方编号</span>
        <input v-model="trench" data-testid="shift-trench" placeholder="如 TREN-0007" />
      </label>
      <label class="filter-item"><span>发掘日期</span>
        <input v-model="date" data-testid="shift-date" placeholder="2026-06-04" />
      </label>
      <label class="filter-item"><span>班次</span>
        <select v-model="shift" data-testid="shift-code">
          <option value="night">夜班</option>
          <option value="day">白班</option>
        </select>
      </label>
      <label class="filter-item"><span>编写员</span>
        <input v-model="operator" data-testid="operator-id" />
      </label>
      <button class="btn primary" type="submit" data-testid="query-shift">查询班次视图</button>
      <button class="btn" type="button" data-testid="open-shift" @click="openShift">打开/建立班次导出</button>
    </form>

    <!-- 班次状态 -->
    <section v-if="shiftView" class="review-card" data-testid="shift-panel">
      <div class="review-card-head">
        <h3>
          {{ shiftView.trench }} · {{ shiftView.date }} · {{ shiftView.shift_name }}
          <code class="shift-key">{{ shiftView.shift_key }}</code>
        </h3>
        <span class="state-badge" :data-state="shiftView.state" data-testid="shift-state">{{ shiftView.state_label }}</span>
      </div>
      <div class="review-meta-row">
        <span>当前日志轮次：<strong data-testid="current-round">R{{ shiftView.current_round }}</strong></span>
        <span>下载轮次一致性：
          <strong :class="shiftView.round_state === 'current' ? 'ok-text' : 'warn-text'">
            {{ shiftView.round_state === 'current' ? '各段快照均对应当前轮' : `存在过时段次：${shiftView.stale_segments.join('、')}` }}
          </strong>
        </span>
        <span>打开人：{{ shiftView.opened_by_name || shiftView.opened_by || '—' }}（{{ shiftView.opened_at || '—' }}）</span>
      </div>

      <div class="review-actions-row">
        <label class="inline-check"><input type="checkbox" v-model="simulateFailure" data-testid="sim-fail" /> 下一次单段下载模拟传输失败</label>
        <button class="btn" type="button" :disabled="busy === 'S1'" data-testid="download-s1" @click="downloadSegment('S1')">下载首段 S1</button>
        <button class="btn" type="button" :disabled="busy === 'S2'" data-testid="download-s2" @click="downloadSegment('S2')">下载后半段 S2</button>
        <button class="btn primary" type="button" data-testid="download-all" @click="downloadAll">补正后取完整夜班资料（整班）</button>
      </div>

      <div class="table-scroll">
        <table class="data-table">
          <thead>
            <tr><th>段次</th><th>工作记录</th><th>下载状态</th><th>最新批次</th><th>冻结轮次</th><th>下载件数</th><th>尝试</th><th>操作</th></tr>
          </thead>
          <tbody>
            <tr v-for="seg in shiftView.segments" :key="seg.segment_code" :data-testid="`segment-${seg.segment_code}`">
              <td>{{ seg.segment_name }}（{{ seg.segment_code }}）</td>
              <td>{{ seg.work_records }}</td>
              <td><span class="state-badge small" :data-state="seg.state">{{ segmentStateLabel(seg.state) }}</span>
                <div v-if="seg.latest_error" class="error-text small-text">{{ seg.latest_error }}</div>
              </td>
              <td class="mono small-text">{{ seg.latest_succeeded_batch_no || seg.latest_batch_no || '—' }}</td>
              <td>{{ seg.latest_round ? `R${seg.latest_round}` : '—' }}</td>
              <td>
                <span v-if="seg.downloaded_counts" data-testid="seg-counts">{{ countsText(seg.downloaded_counts) }}</span>
                <span v-else class="warn-text" data-testid="seg-counts-null">未知（{{ seg.state === 'transfer_failed' ? '传输失败' : '未下载' }}，不计 0）</span>
              </td>
              <td>{{ seg.attempts }}</td>
              <td><button class="link" type="button" @click="downloadSegment(seg.segment_code)">重新下载该段</button></td>
            </tr>
          </tbody>
        </table>
      </div>

      <h4>本班日志清单（严格限定探方，共 {{ shiftView.roster.length }} 条）</h4>
      <div class="table-scroll">
        <table class="data-table">
          <thead><tr><th>日志ID</th><th>段次</th><th>工作内容</th><th>重要发现</th><th>结构化件数</th><th>记录人</th><th>条目轮次</th></tr></thead>
          <tbody>
            <tr v-for="row in shiftView.roster" :key="row.journal_id" :data-testid="`roster-${row.journal_id}`">
              <td>{{ row.journal_id }}</td>
              <td>{{ row.segment_name }}</td>
              <td>{{ row.work }}</td>
              <td>{{ row.finding_text }}</td>
              <td>{{ countsText(row.counts) || '—' }}</td>
              <td>{{ row.recorder }}</td>
              <td>R{{ row.entry_revision }}（包快照盖 R{{ row.log_round }}）</td>
            </tr>
          </tbody>
        </table>
      </div>

      <h4>同晚邻探方记录（已排除，不进入本班清单/校核包）</h4>
      <div class="table-scroll">
        <table class="data-table">
          <thead><tr><th>日志ID</th><th>探方</th><th>段次</th><th>工作内容</th><th>重要发现</th><th>件数</th></tr></thead>
          <tbody>
            <tr v-for="n in shiftView.excluded_neighbors" :key="n.journal_id" data-testid="excluded-neighbor">
              <td>{{ n.journal_id }}</td><td>{{ n.trench }}</td><td>{{ n.segment }}</td>
              <td>{{ n.work }}</td><td>{{ n.finding_text }}</td><td>{{ countsText(n.counts) }}</td>
            </tr>
            <tr v-if="!shiftView.excluded_neighbors.length"><td colspan="6" class="empty-state">同晚无其他探方记录</td></tr>
          </tbody>
        </table>
      </div>
      <p class="page-desc">{{ shiftView.exclusion_rule }}</p>

      <!-- 补正 -->
      <h4>记录员补正（产生新一轮日志与更正说明）</h4>
      <form class="correction-form" @submit.prevent="submitCorrection" data-testid="correction-form">
        <label class="filter-item"><span>更正日志条目</span>
          <select v-model="correctJournalId" data-testid="correct-journal-id">
            <option value="" disabled>选择本班日志</option>
            <option v-for="row in shiftView.roster" :key="row.journal_id" :value="row.journal_id">
              #{{ row.journal_id }} {{ row.finding_text || row.work }}
            </option>
          </select>
        </label>
        <label class="filter-item"><span>发现物</span><input v-model="correctName" data-testid="correct-name" /></label>
        <label class="filter-item"><span>更正后件数</span><input type="number" min="0" v-model.number="correctCount" data-testid="correct-count" /></label>
        <label class="filter-item wide"><span>重要发现文本</span><input v-model="correctText" data-testid="correct-text" /></label>
        <label class="filter-item wide"><span>更正说明（随轮次冻结入包）</span>
          <input v-model="correctNote" placeholder="如：原记2件中1件为扰层混入且重复计数，更正为1件" data-testid="correct-note" />
        </label>
        <button class="btn primary" type="submit" :disabled="busy === 'correct'" data-testid="submit-correction">提交补正</button>
      </form>

      <div v-if="shiftView.round_notes.length" class="round-notes">
        <h5>本轮次说明</h5>
        <ul>
          <li v-for="note in shiftView.round_notes" :key="note.round + note.at">
            <strong>R{{ note.round }}</strong>（{{ note.at }} · {{ note.recorder }}）：{{ note.note }}
          </li>
        </ul>
      </div>
    </section>

    <!-- 校核包列表 -->
    <section class="review-card" data-testid="packages-panel">
      <div class="review-card-head">
        <h3>校核日志包（不可变快照）</h3>
        <div class="page-actions">
          <input v-model="pkgFilterFinding" placeholder="按发现物，如 陶片" class="inline-input" data-testid="pkg-filter-finding" />
          <input v-model.number="pkgFilterCount" type="number" placeholder="原件数，如 2" class="inline-input narrow" data-testid="pkg-filter-count" />
          <button class="btn" type="button" data-testid="query-packages" @click="loadPackages">查包</button>
          <button class="btn primary" type="button" data-testid="create-package" @click="createPackage">按各段最新成功快照建同轮包</button>
        </div>
      </div>
      <div class="table-scroll">
        <table class="data-table">
          <thead><tr><th>包号</th><th>轮次</th><th>完整性</th><th>冻结件数</th><th>段次批次</th><th>校核状态</th><th>建立时间/人</th><th>操作</th></tr></thead>
          <tbody>
            <tr v-for="p in packages" :key="p.package_no" :data-testid="`package-${p.package_no}`">
              <td class="mono small-text">{{ p.package_no }}</td>
              <td>R{{ p.log_round }}</td>
              <td><span class="state-badge small" :data-state="p.completeness">{{ p.completeness === 'complete' ? '完整' : '部分' }}</span></td>
              <td data-testid="pkg-counts">{{ countsText(p.counts) || '—' }}</td>
              <td class="small-text">{{ p.segments.join('、') }}<div class="mono small-text">{{ p.batch_nos.join('，') }}</div></td>
              <td>{{ p.review_status }}<div v-if="p.reviewed_by_name" class="small-text muted">{{ p.reviewed_by_name }} {{ p.reviewed_at }}</div></td>
              <td class="small-text">{{ p.created_at }}<div>{{ p.created_by_name }}</div></td>
              <td class="row-actions">
                <button class="link" type="button" @click="openPackage(p.package_no)" data-testid="open-package">查看/校核</button>
                <button class="link" type="button" @click="recheck(p.package_no)">跨天复核</button>
              </td>
            </tr>
            <tr v-if="!packages.length"><td colspan="8" class="empty-state">暂无校核包；先下载班次段次再建包</td></tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- 包详情 -->
    <section v-if="selectedPackage" class="review-card" data-testid="package-detail">
      <div class="review-card-head">
        <h3>包详情 · <code class="shift-key">{{ selectedPackage.package_no }}</code></h3>
        <button class="btn ghost" type="button" @click="selectedPackage = null">关闭</button>
      </div>
      <div class="review-meta-row">
        <span>班次：{{ selectedPackage.shift_key }}</span>
        <span>轮次：<strong>R{{ selectedPackage.log_round }}</strong></span>
        <span>完整性：{{ selectedPackage.completeness }}<template v-if="selectedPackage.missing_segments?.length">（缺 {{ selectedPackage.missing_segments.join('、') }}）</template></span>
        <span>记录数：{{ selectedPackage.manifest?.length ?? 0 }}</span>
        <span>哈希：<code class="mono small-text">{{ selectedPackage.manifest_hash }}</code></span>
      </div>
      <div class="review-meta-row">
        <span>冻结件数：<strong data-testid="detail-counts">{{ countsText(selectedPackage.counts) }}</strong>（按“件”计 {{ selectedPackage.piece_total }}）</span>
      </div>
      <div v-if="selectedPackage.round_notes?.length" class="round-notes">
        <h5>包内同轮更正说明</h5>
        <ul>
          <li v-for="note in selectedPackage.round_notes" :key="note.round + note.at">
            <strong>R{{ note.round }}</strong>（{{ note.at }} · {{ note.recorder }}）：{{ note.note }}
          </li>
        </ul>
      </div>
      <div class="table-scroll">
        <table class="data-table">
          <thead><tr><th>日志ID</th><th>段</th><th>工作内容</th><th>发现文本</th><th>件数</th><th>快照轮</th></tr></thead>
          <tbody>
            <tr v-for="e in selectedPackage.manifest" :key="e.journal_id">
              <td>{{ e.journal_id }}</td><td>{{ e.segment_name }}</td><td>{{ e.work }}</td>
              <td>{{ e.finding_text }}</td><td>{{ countsText(e.counts) }}</td><td>R{{ e.log_round }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div class="review-actions-row">
        <input v-model="reviewerName" class="inline-input" placeholder="校核人" data-testid="reviewer-name" />
        <input v-model="reviewNote" class="inline-input wide-input" placeholder="校核意见" data-testid="review-note" />
        <button class="btn primary" type="button" data-testid="review-pass" @click="doReview('校核通过')">校核通过</button>
        <button class="btn" type="button" data-testid="review-return" @click="doReview('退回补轮')">退回补轮</button>
        <button class="btn" type="button" data-testid="do-recheck" @click="doRecheck">哈希复核（可隔天）</button>
      </div>
      <div v-if="recheckResult" class="recheck-box" :class="{ ok: recheckResult.integrity_ok }" data-testid="recheck-result">
        <strong>{{ recheckResult.message }}</strong>
        <div class="small-text">复核时间 {{ recheckResult.checked_at }} · {{ recheckResult.checked_by }} · hash_match={{ String(recheckResult.hash_match) }}</div>
        <div class="small-text">冻结件数：{{ countsText(recheckResult.frozen?.counts) }} · 关联回执 {{ recheckResult.linked_receipts?.map((r: any) => r.receipt_no).join('、') }}</div>
      </div>
    </section>

    <!-- 报告送校核与回执 -->
    <section class="review-card" data-testid="submission-panel">
      <div class="review-card-head"><h3>田野报告送校核（关联校核包 + 下载班次）</h3></div>
      <form class="filter-bar" @submit.prevent="submitReport">
        <label class="filter-item"><span>报告编号</span><input v-model="reportCode" data-testid="sub-report-code" /></label>
        <label class="filter-item"><span>校核包号</span>
          <select v-model="submitPackageNo" data-testid="sub-package-no">
            <option value="">（使用当前查看的包）</option>
            <option v-for="p in packages" :key="p.package_no" :value="p.package_no">{{ p.package_no }} · R{{ p.log_round }} · {{ countsText(p.counts) }}</option>
          </select>
        </label>
        <button class="btn primary" type="submit" data-testid="submit-report">提交送校核并生成回执</button>
      </form>

      <div v-if="lastReceipt" class="receipt-box" :class="lastReceipt.can_proceed ? 'accepted' : 'hold'" data-testid="last-receipt">
        <div class="receipt-head">
          <h4>回执 {{ lastReceipt.receipt_no }}</h4>
          <span class="state-badge" :data-state="lastReceipt.can_proceed ? 'download_complete' : 'transfer_failed'">
            {{ lastReceipt.decision_label }}
          </span>
        </div>
        <div class="review-meta-row">
          <span>报告：{{ lastReceipt.report.report_code }}（{{ lastReceipt.report.chapter }}）</span>
          <span>班次：{{ lastReceipt.shift.shift_key }}</span>
          <span>包：{{ lastReceipt.package.package_no }}（R{{ lastReceipt.package.log_round }}，{{ lastReceipt.package.completeness }}）</span>
          <span>送审人：{{ lastReceipt.submitter_name }} · {{ lastReceipt.created_at }}</span>
        </div>
        <div class="adopted-line">
          接收者实际可核采用件数（冻结自当次包）：
          <strong data-testid="receipt-adopted-counts">{{ countsText(lastReceipt.adopted.counts) }}</strong>
          （第 R{{ lastReceipt.adopted.round }} 轮 · {{ lastReceipt.adopted.records }} 条记录 · 按“件” {{ lastReceipt.adopted.piece_total }}）
        </div>
        <div v-if="lastReceipt.blockers.length" class="blocker-list">
          <h5>不能继续的原因 / 待补轮次</h5>
          <ul>
            <li v-for="(b, i) in lastReceipt.blockers" :key="i"><code>{{ b.code }}</code> {{ b.message }}</li>
          </ul>
          <ul>
            <li v-for="(a, i) in lastReceipt.next_actions" :key="'a' + i" class="action-item">下一步：{{ a }}</li>
          </ul>
        </div>
        <div v-else class="ok-text">包与班次同轮且完整，送校核可继续；报告状态已流转为「待校核」。</div>
      </div>

      <form class="filter-bar" @submit.prevent="lookupReceipt">
        <label class="filter-item"><span>回执号回查（接收者重开当次回执）</span>
          <input v-model="receiptLookupNo" placeholder="如 RC-20260604-TREN0007-NIGHT-002" data-testid="receipt-lookup" />
        </label>
        <button class="btn" type="submit" data-testid="lookup-receipt">打开回执</button>
      </form>
      <div v-if="lookedReceipt" class="receipt-box" :class="lookedReceipt.can_proceed ? 'accepted' : 'hold'" data-testid="looked-receipt">
        <div class="receipt-head"><h4>{{ lookedReceipt.receipt_no }}</h4>
          <span class="state-badge" :data-state="lookedReceipt.can_proceed ? 'download_complete' : 'transfer_failed'">{{ lookedReceipt.decision_label }}</span>
        </div>
        <div class="adopted-line">当时采用：<strong>{{ countsText(lookedReceipt.adopted.counts) }}</strong>（R{{ lookedReceipt.adopted.round }}）</div>
        <ul v-if="lookedReceipt.blockers.length">
          <li v-for="(b, i) in lookedReceipt.blockers" :key="i"><code>{{ b.code }}</code> {{ b.message }}</li>
        </ul>
        <ul><li v-for="(a, i) in lookedReceipt.next_actions" :key="i">下一步：{{ a }}</li></ul>
      </div>
    </section>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { reviewApi, type PackageSummary, type Receipt, type ShiftView } from '@/api/review'

const trench = ref('TREN-0007')
const date = ref('2026-06-04')
const shift = ref('night')
const operator = ref('FIEL-0702')
const simulateFailure = ref(false)
const busy = ref('')
const message = ref<{ type: 'ok' | 'err'; text: string } | null>(null)
const errorDetail = ref('')

const shiftView = ref<ShiftView | null>(null)
const packages = ref<PackageSummary[]>([])
const pkgFilterFinding = ref('')
const pkgFilterCount = ref<number | ''>('')
const selectedPackage = ref<PackageSummary | null>(null)
const recheckResult = ref<any>(null)
const reviewerName = ref('校核员沈知')
const reviewNote = ref('')

const correctJournalId = ref<number | ''>('')
const correctName = ref('陶片')
const correctCount = ref(1)
const correctText = ref('出土陶片1件')
const correctNote = ref('')

const reportCode = ref('FIEL-20260604')
const submitPackageNo = ref('')
const lastReceipt = ref<Receipt | null>(null)
const receiptLookupNo = ref('')
const lookedReceipt = ref<Receipt | null>(null)

function flash(type: 'ok' | 'err', text: string) {
  message.value = { type, text }
}

function showError(error: unknown, fallback: string) {
  const e = error as Error & { details?: unknown; code?: string }
  flash('err', `${fallback}：${e.message || '未知错误'}`)
  errorDetail.value = e.details ? JSON.stringify(e.details, null, 2) : ''
}

function countsText(counts: Record<string, number> | null | undefined): string {
  if (!counts) return ''
  const entries = Object.entries(counts).filter(([, v]) => Number(v) > 0)
  return entries.length ? entries.map(([k, v]) => `${k} ${v}`).join('、') : ''
}

function segmentStateLabel(state: string): string {
  return ({
    not_downloaded: '未下载',
    transfer_failed: '传输失败',
    downloaded: '已下载',
    empty: '空班',
    download_incomplete: '下载未完成',
    download_complete: '下载完成',
  } as Record<string, string>)[state] || state
}

async function loadShift(announce = false) {
  try {
    errorDetail.value = ''
    shiftView.value = await reviewApi.shift(trench.value, date.value, shift.value)
    if (correctJournalId.value === '' && shiftView.value.roster.length) {
      const pottery = shiftView.value.roster.find((r) => r.counts?.['陶片'])
      if (pottery) correctJournalId.value = pottery.journal_id
    }
    if (announce) flash('ok', `班次视图已刷新：${shiftView.value.state_label}`)
  } catch (error) {
    showError(error, '班次视图读取失败')
  }
}

async function openShift() {
  try {
    await reviewApi.openShift({
      trench: trench.value, date: date.value, shift: shift.value,
      operator_id: operator.value, operator_name: `编写员 ${operator.value}`,
    })
    flash('ok', '班次导出已打开/确认，计划段次：首段 S1、后半段 S2')
    await loadShift()
  } catch (error) {
    showError(error, '打开班次失败')
  }
}

async function downloadSegment(code: string) {
  busy.value = code
  try {
    const res = await reviewApi.download({
      trench: trench.value, date: date.value, shift: shift.value,
      segments: [code], operator_id: operator.value,
      operator_name: `编写员 ${operator.value}`,
      simulate_failure: simulateFailure.value,
    })
    if (res.status === 'failed' || res.ok === false) {
      flash('err', `段次 ${code} 下载失败已登记（件数按未知处理，不计零）：${res.batch?.error || res.message}`)
    } else {
      flash('ok', `${res.batch?.segment_name || code} 已冻结为批次 ${res.batch?.batch_no}，件数 ${countsText(res.batch?.counts) || '无计数'}`)
      simulateFailure.value = false
    }
    await loadShift()
  } catch (error) {
    showError(error, '下载失败')
  } finally {
    busy.value = ''
  }
}

async function downloadAll() {
  busy.value = 'ALL'
  try {
    const res = await reviewApi.download({
      trench: trench.value, date: date.value, shift: shift.value,
      segments: ['ALL'], operator_id: operator.value,
      operator_name: `编写员 ${operator.value}`,
    })
    const failed = (res.results || []).filter((r: any) => !r.ok)
    flash(failed.length ? 'err' : 'ok',
      failed.length ? `整班下载有 ${failed.length} 个段失败，已登记且不计零` : '夜班完整资料已按当前同一轮下载完毕')
    await loadShift()
    await loadPackages()
  } catch (error) {
    showError(error, '整班下载失败')
  } finally {
    busy.value = ''
  }
}

async function submitCorrection() {
  if (correctJournalId.value === '') {
    flash('err', '请先选择要补正的日志条目')
    return
  }
  if (!correctNote.value.trim()) {
    flash('err', '补正必须填写更正说明')
    return
  }
  busy.value = 'correct'
  try {
    const res = await reviewApi.correct(Number(correctJournalId.value), {
      note: correctNote.value,
      recorder_id: 'REC-NIGHT-04',
      recorder_name: '记录员',
      finding_counts: [{ name: correctName.value, count: Number(correctCount.value), unit: '件' }],
      finding_text: correctText.value,
    })
    flash('ok', `补正已生效：班次进入第 R${res.round} 轮，${correctName.value} 当前 ${res.current_counts?.[correctName.value] ?? correctCount.value} 件；更正说明已绑定该轮`)
    correctNote.value = ''
    await loadShift()
  } catch (error) {
    showError(error, '补正失败')
  } finally {
    busy.value = ''
  }
}

async function loadPackages() {
  try {
    const params: Record<string, string> = { trench: trench.value, date: date.value, shift: shift.value }
    if (pkgFilterFinding.value.trim()) params.finding = pkgFilterFinding.value.trim()
    if (pkgFilterCount.value !== '') params.count = String(pkgFilterCount.value)
    const res = await reviewApi.listPackages(params)
    packages.value = res.items
  } catch (error) {
    showError(error, '校核包列表读取失败')
  }
}

async function createPackage() {
  try {
    const pkg = await reviewApi.createPackage({
      trench: trench.value, date: date.value, shift: shift.value,
      created_by: operator.value, created_by_name: `编写员 ${operator.value}`,
    })
    flash('ok', `校核包 ${pkg.package_no} 已建立：R${pkg.log_round}，${pkg.completeness}，采用件数 ${countsText(pkg.counts)}`)
    await loadPackages()
    await openPackage(pkg.package_no)
  } catch (error) {
    showError(error, '建包被拒绝')
  }
}

async function openPackage(no: string) {
  try {
    selectedPackage.value = await reviewApi.getPackage(no)
    recheckResult.value = null
  } catch (error) {
    showError(error, '包详情读取失败')
  }
}

async function doReview(result: string) {
  if (!selectedPackage.value) return
  try {
    const res = await reviewApi.reviewPackage(selectedPackage.value.package_no, {
      result, reviewer_id: 'REV-SHEN', reviewer_name: reviewerName.value, note: reviewNote.value,
    })
    selectedPackage.value = res.package
    flash('ok', res.message)
    await loadPackages()
  } catch (error) {
    showError(error, '校核操作失败')
  }
}

async function doRecheck() {
  if (!selectedPackage.value) return
  try {
    recheckResult.value = await reviewApi.recheckPackage(selectedPackage.value.package_no, {
      checked_by: reviewerName.value,
    })
    flash(recheckResult.value.integrity_ok ? 'ok' : 'err', recheckResult.value.message)
  } catch (error) {
    showError(error, '复核失败')
  }
}

async function recheck(no: string) {
  await openPackage(no)
  await doRecheck()
}

async function submitReport() {
  const packageNo = submitPackageNo.value || selectedPackage.value?.package_no
  if (!packageNo) {
    flash('err', '请选择或打开一个校核包')
    return
  }
  try {
    const res = await reviewApi.submit({
      package_no: packageNo, report_code: reportCode.value,
      trench: trench.value, date: date.value, shift: shift.value,
      submitter_id: operator.value, submitter_name: `编写员 ${operator.value}`,
    })
    lastReceipt.value = res.receipt
    flash(res.receipt.can_proceed ? 'ok' : 'err', res.message)
    await loadPackages()
  } catch (error) {
    showError(error, '送校核失败')
  }
}

async function lookupReceipt() {
  if (!receiptLookupNo.value.trim()) return
  try {
    lookedReceipt.value = await reviewApi.getReceipt(receiptLookupNo.value.trim())
  } catch (error) {
    showError(error, '回执读取失败')
  }
}

async function loadScenario() {
  trench.value = 'TREN-0007'
  date.value = '2026-06-04'
  shift.value = 'night'
  reportCode.value = 'FIEL-20260604'
  correctJournalId.value = 19
  correctName.value = '陶片'
  correctCount.value = 1
  correctText.value = '出土陶片1件'
  errorDetail.value = ''
  await loadShift()
  await loadPackages()
  flash('ok', '已载入 TREN-0007 / 2026-06-04 / 夜班场景（含已执行的补正与校核包状态）')
}

onMounted(() => {
  void loadShift()
  void loadPackages()
})
</script>

<style scoped>
.review-page { display: flex; flex-direction: column; gap: 14px; }
.review-message { display: flex; justify-content: space-between; align-items: center; padding: 10px 14px; border-radius: 8px; font-size: 13px; border: 1px solid var(--border); }
.review-message.ok { background: #ecfdf3; border-color: #a6f4c5; color: #067647; }
.review-message.err { background: #fef3f2; border-color: #fecdca; color: #b42318; }
.review-error-detail { background: #1e293b; color: #e2e8f0; padding: 12px; border-radius: 8px; font-size: 12px; overflow-x: auto; max-height: 260px; }
.review-card { background: #fff; border: 1px solid var(--border); border-radius: 10px; padding: 14px 16px; }
.review-card-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; }
.review-card h3 { margin: 0; font-size: 15px; }
.review-card h4 { margin: 16px 0 8px; font-size: 14px; }
.review-card h5 { margin: 10px 0 6px; font-size: 13px; color: var(--muted); }
.shift-key { font-size: 11px; color: var(--muted); font-weight: 400; margin-left: 8px; }
.review-meta-row { display: flex; flex-wrap: wrap; gap: 16px; margin: 8px 0; font-size: 13px; color: #334155; }
.review-actions-row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin: 10px 0; }
.inline-check { font-size: 13px; display: flex; align-items: center; gap: 6px; color: #475569; }
.inline-input { padding: 6px 10px; border: 1px solid var(--border); border-radius: 6px; font-size: 13px; }
.inline-input.narrow { width: 110px; }
.wide-input { min-width: 260px; flex: 1; }
.state-badge { display: inline-block; padding: 2px 10px; border-radius: 999px; font-size: 12px; font-weight: 600; background: #f1f5f9; color: #475569; border: 1px solid var(--border); white-space: nowrap; }
.state-badge.small { padding: 1px 8px; font-size: 11px; }
.state-badge[data-state='download_complete'], .state-badge[data-state='downloaded'], .state-badge[data-state='complete'], .state-badge[data-state='accepted'] { background: #ecfdf3; color: #067647; border-color: #a6f4c5; }
.state-badge[data-state='empty'] { background: #eff6ff; color: #175cd3; border-color: #b2ddff; }
.state-badge[data-state='download_incomplete'], .state-badge[data-state='partial'] { background: #fffaeb; color: #b54708; border-color: #fedf89; }
.state-badge[data-state='transfer_failed'], .state-badge[data-state='hold'], .state-badge[data-state='not_downloaded'] { background: #fef3f2; color: #b42318; border-color: #fecdca; }
.mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
.small-text { font-size: 12px; }
.muted { color: var(--muted); }
.warn-text { color: #b54708; font-weight: 600; }
.ok-text { color: #067647; font-weight: 600; }
.small-text { font-size: 12px; }
.correction-form { display: flex; flex-wrap: wrap; gap: 10px; align-items: flex-end; padding: 12px; background: #f8fafc; border: 1px dashed var(--border); border-radius: 8px; }
.correction-form .filter-item.wide { min-width: 240px; flex: 1; }
.round-notes { background: #f8fafc; border-left: 3px solid var(--brand); padding: 8px 12px; border-radius: 0 8px 8px 0; margin-top: 10px; }
.round-notes ul { margin: 0; padding-left: 18px; font-size: 12.5px; line-height: 1.9; }
.receipt-box { border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; margin: 12px 0; }
.receipt-box.accepted { background: #f6fef9; border-color: #a6f4c5; }
.receipt-box.hold { background: #fffcf5; border-color: #fedf89; }
.receipt-head { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
.receipt-head h4 { margin: 0; font-size: 14px; }
.adopted-line { font-size: 13.5px; margin: 8px 0; }
.blocker-list h5 { color: #b42318; }
.blocker-list ul { margin: 4px 0; padding-left: 18px; font-size: 12.5px; line-height: 1.8; }
.blocker-list code { background: #fee4e2; padding: 1px 6px; border-radius: 4px; font-size: 11px; color: #b42318; }
.action-item { color: #b54708; }
.recheck-box { margin-top: 12px; padding: 10px 14px; border-radius: 8px; background: #f8fafc; border: 1px solid var(--border); font-size: 13px; display: flex; flex-direction: column; gap: 4px; }
.recheck-box.ok { background: #ecfdf3; border-color: #a6f4c5; }
.table-scroll { overflow-x: auto; margin: 8px 0; }
</style>
