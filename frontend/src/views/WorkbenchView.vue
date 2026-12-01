<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <span v-if="!onlineStatus" class="offline-badge" data-testid="offline-indicator">离线模式</span>
        <button v-if="!onlineStatus && hasOfflineQueue" class="btn" data-testid="sync-now" type="button" @click="triggerSync">
          同步离线数据({{ offlineQueueCount }})
        </button>
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-if="isRosterModule" class="filter-item">
        <span>河段（界桩与岸线共用口径）</span>
        <select
          class="filter-select"
          data-testid="filter-河段"
          :value="filters['河段'] ?? ''"
          @change="onSectionChange"
        >
          <option value="">留空 · 全河段全表</option>
          <option value="东段">东段（东堤）</option>
          <option value="西段">西段（西堤）</option>
        </select>
      </label>
      <label v-if="isBanklineRoster" class="filter-item">
        <span>当前状态</span>
        <select
          class="filter-select"
          data-testid="filter-status"
          :value="filters.status ?? ''"
          @change="onStatusChange"
        >
          <option value="">全部状态</option>
          <option v-for="status in meta.statuses" :key="status" :value="status">{{ status }}</option>
        </select>
      </label>
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <!-- 本次名册选中点：跨后台/河段/模块切换后仍保留出具时状态 -->
    <div v-if="isBanklineRoster && selectedPoint" class="roster-selection-bar" data-testid="selection-bar">
      <span class="selection-info">
        已选待复测点：
        <strong data-testid="selected-point-code">{{ selectedPoint.code }}</strong>
        <span class="selection-name">{{ selectedPoint.name }}</span>
        <span class="badge" :data-status="selectedPoint.status">
          出具时状态：<span data-testid="selected-point-issued-status">{{ selectedPoint.status }}</span>
        </span>
        <span
          class="selection-live"
          :class="{ changed: liveSelectedRow && String(liveSelectedRow.status) !== selectedPoint.status }"
          data-testid="selected-point-live-status"
        >
          当前列表状态：{{ liveSelectedRow ? String(liveSelectedRow.status) : '不在本次列表（可能已撤回或翻页）' }}
        </span>
      </span>
      <span class="selection-actions">
        <button class="btn primary" data-testid="open-binding" type="button" @click="openBinding()">
          办理影像绑定 / 核认
        </button>
        <button class="btn ghost" data-testid="clear-selection" type="button" @click="clearSelectedPoint">
          取消选择
        </button>
      </span>
    </div>

    <!-- 历史名册存档：切到别的河段/模块后可一键退回原名册 -->
    <div v-if="isBanklineRoster && archivedSelections.length" class="roster-archive" data-testid="roster-archive">
      <span class="archive-title">名册存档（本机保留选中点与出具状态）：</span>
      <button
        v-for="record in archivedSelections"
        :key="record.rosterKey"
        class="archive-chip"
        type="button"
        :data-testid="`restore-selection-${record.point?.id ?? 'none'}`"
        @click="restoreRoster(record)"
      >
        {{ record.scopeLabel }} · {{ record.point?.code }} · 出具状态 {{ record.point?.status }}
      </button>
    </div>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-if="isBanklineRoster">名册选择</th>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr
          v-for="row in rows"
          :key="String(row.id)"
          :data-testid="`row-${row.id}`"
          :data-status="String(row.status)"
          :data-selected="isRowSelected(row)"
        >
          <td v-if="isBanklineRoster" class="select-cell">
            <button
              type="button"
              class="btn select-btn"
              :class="{ active: isRowSelected(row) }"
              :data-testid="`select-row-${row.id}`"
              :aria-pressed="isRowSelected(row)"
              @click="toggleRowSelection(row)"
            >
              {{ isRowSelected(row) ? '已选' : '选中' }}
            </button>
          </td>
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-if="isBanklineRoster"
              class="link"
              type="button"
              :data-testid="`bind-row-${row.id}`"
              @click="openBinding(row)"
            >
              影像绑定
            </button>
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2 + (isBanklineRoster ? 1 : 0)" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table></div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="meta.fields.slice(0, 3).includes(field)" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <RosterBindingModal
      v-if="bindingPoint"
      :point="bindingPoint"
      :roster-id="bindingRosterId"
      @close="closeBinding"
      @changed="selectionTick++"
      @completed="onBindingCompleted"
    />

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text" data-testid="page-error">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'
import { enqueueOffline, isOnline, getOfflineQueue, syncOfflineQueue } from '@/utils/offline-queue'
import {
  clearRosterSelection,
  getRosterSelection,
  listRosterSelections,
  mintSubmissionId,
  rosterKeyOf,
  saveRosterSelection,
  sanitizeFilters,
  saveViewState,
  loadViewState,
  scopeLabelOf,
  type RosterSelectionRecord,
  type SavedRosterPoint,
} from '@/utils/roster-session'
import RosterBindingModal from '@/components/RosterBindingModal.vue'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const isRosterModule = computed(() => props.moduleKey === 'bankline' || props.moduleKey === 'marker')
const isBanklineRoster = computed(() => props.moduleKey === 'bankline')

// 回到本模块时恢复最近一次提交的名册条件（手机退后台/跨模块后仍回原名册）。
const savedView = isRosterModule.value ? loadViewState(props.moduleKey) : null
const filters = ref<Record<string, string>>(savedView?.filters ? { ...savedView.filters } : {})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const onlineStatus = ref(isOnline())
const offlineQueueCount = ref(0)
const hasOfflineQueue = computed(() => offlineQueueCount.value > 0)
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === (meta.statuses.includes('已确认') ? '已确认' : meta.statuses[meta.statuses.length - 1])).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

// ── 一次提交 = 一份完整条件 + 一个名册令牌；列表分页与导出共用 ──────────────
const submission = ref<{ token: string; condition: Record<string, string> }>({
  token: mintSubmissionId(),
  condition: {},
})
const activeRosterId = ref<string | null>(null)
const submittedFilters = ref<Record<string, string>>({})
const selectionTick = ref(0)

const currentRosterKey = computed(() => rosterKeyOf(meta.key, submittedFilters.value))
const savedSelection = computed<RosterSelectionRecord | null>(() => {
  void selectionTick.value
  return getRosterSelection(currentRosterKey.value)
})
const selectedPoint = computed<SavedRosterPoint | null>(() => savedSelection.value?.point ?? null)
const liveSelectedRow = computed<EntryRow | undefined>(() => {
  const id = selectedPoint.value?.id
  return id == null ? undefined : rows.value.find((row) => Number(row.id) === id)
})
const archivedSelections = computed<RosterSelectionRecord[]>(() => {
  void selectionTick.value
  return listRosterSelections('bankline')
})

const bindingPoint = ref<EntryRow | null>(null)
const bindingRosterId = ref<string | null>(null)

function resetFilters() {
  filters.value = {}
  void reload()
}

function onSectionChange(event: Event) {
  filters.value['河段'] = (event.target as HTMLSelectElement).value
  void reload()
}

function onStatusChange(event: Event) {
  filters.value.status = (event.target as HTMLSelectElement).value
  void reload()
}

function isRowSelected(row: EntryRow): boolean {
  return selectedPoint.value?.id === Number(row.id)
}

function selectRow(row: EntryRow) {
  const point: SavedRosterPoint = {
    id: Number(row.id),
    code: String(row['登记编号'] ?? row.id),
    name: String(row['观测点位'] ?? ''),
    status: String(row.status),
    capturedAt: new Date().toISOString(),
    row,
  }
  const record: RosterSelectionRecord = {
    rosterKey: currentRosterKey.value,
    module: meta.key,
    conditions: { ...submittedFilters.value },
    scopeLabel: scopeLabelOf(submittedFilters.value),
    rosterId: activeRosterId.value ?? submission.value.token,
    point,
    updatedAt: new Date().toISOString(),
  }
  saveRosterSelection(record)
  selectionTick.value++
}

function toggleRowSelection(row: EntryRow) {
  // 再次点击已选行则取消；否则把该行按“出具时状态”存档到当前名册。
  if (isRowSelected(row)) {
    clearRosterSelection(currentRosterKey.value)
    selectionTick.value++
  } else {
    selectRow(row)
  }
}

function clearSelectedPoint() {
  clearRosterSelection(currentRosterKey.value)
  selectionTick.value++
}

function restoreRoster(record: RosterSelectionRecord) {
  filters.value = { ...record.conditions }
  void reload()
}

function openBinding(row?: EntryRow) {
  const target = row ?? selectedPoint.value?.row ?? null
  if (!target) return
  // 从行内“影像绑定”进入时，确保该点已按当前名册存档选中。
  if (row && !isRowSelected(row)) selectRow(row)
  bindingPoint.value = target
  bindingRosterId.value = activeRosterId.value ?? submission.value.token
}

function closeBinding() {
  bindingPoint.value = null
}

async function onBindingCompleted() {
  bindingPoint.value = null
  await reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    // 导出与最近一次提交共用条件和名册令牌：撤回发生在展示与出文件之间时，
    // 文件仍来自该次提交冻结的完整可见范围，不会交付半套内容。
    await downloadEntries(meta.key, submission.value.condition, {
      rosterId: submission.value.token,
    })
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    // 离线模式：暂存到本地队列
    if (!onlineStatus.value) {
      enqueueOffline({
        module: meta.key,
        values: { ...createValues.value },
      })
      showCreate.value = false
      offlineQueueCount.value = getOfflineQueue().length
      errorMessage.value = '已暂存至离线队列，恢复网络后自动同步'
      creating.value = false
      return
    }
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), action)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

// 旧响应防护：每次提交一个序号并中止上一个请求；组件卸载后不再写状态。
let reloadSequence = 0
let abortController: AbortController | null = null
let unmounted = false

async function reload() {
  const sequence = ++reloadSequence
  abortController?.abort()
  const controller = new AbortController()
  abortController = controller
  errorMessage.value = ''
  const condition = sanitizeFilters(filters.value)
  const token = mintSubmissionId()
  submission.value = { token, condition }
  try {
    const payload = await listEntries(meta.key, condition, {
      rosterId: token,
      signal: controller.signal,
    })
    // 旧页面/旧河段的迟到响应一律丢弃，不能覆盖当前新页面。
    if (unmounted || sequence !== reloadSequence) return
    rows.value = payload.items
    total.value = payload.total
    activeRosterId.value = payload.roster_id ?? token
    submittedFilters.value = condition
    saveViewState({
      module: meta.key,
      filters: condition,
      rosterKey: rosterKeyOf(meta.key, condition),
      updatedAt: new Date().toISOString(),
    })
    selectionTick.value++
  } catch (error) {
    if (unmounted || sequence !== reloadSequence || controller.signal.aborted) return
    errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

async function triggerSync() {
  errorMessage.value = ''
  try {
    const result = await syncOfflineQueue()
    offlineQueueCount.value = getOfflineQueue().length
    if (result.synced > 0) {
      await reload()
    }
    if (result.failed > 0) {
      errorMessage.value = `同步完成：成功${result.synced}条，失败${result.failed}条`
    }
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '同步失败'
  }
}

let checkInterval: ReturnType<typeof setInterval> | null = null

onMounted(() => {
  void reload()
  offlineQueueCount.value = getOfflineQueue().length
  // 定期检查在线状态和队列
  checkInterval = setInterval(() => {
    onlineStatus.value = isOnline()
    offlineQueueCount.value = getOfflineQueue().length
  }, 3000)
})

onUnmounted(() => {
  unmounted = true
  abortController?.abort()
  if (checkInterval) {
    clearInterval(checkInterval)
    checkInterval = null
  }
})
</script>

<style scoped>
.filter-select {
  font: inherit;
  max-width: 100%;
  border: 1px solid #9eafa4;
  border-radius: 6px;
  padding: 8px;
  background: #fff;
  min-width: 168px;
}
.roster-selection-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  background: #eef5ec;
  border: 1px solid #b9cfb2;
  border-radius: 10px;
  padding: 10px 14px;
  margin: 4px 0 12px;
  font-size: 13px;
}
.selection-info {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.selection-name {
  color: #344e40;
}
.selection-live {
  color: var(--muted, #50665e);
  font-size: 12px;
}
.selection-live.changed {
  color: #b42318;
  font-weight: 600;
}
.selection-actions {
  display: flex;
  gap: 8px;
}
.roster-archive {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin: 0 0 12px;
  font-size: 12px;
  color: var(--muted, #50665e);
}
.archive-title {
  width: 100%;
}
.archive-chip {
  border: 1px solid #b9cfb2;
  background: #fff;
  color: #163e32;
  border-radius: 999px;
  padding: 5px 12px;
  font-size: 12px;
  cursor: pointer;
}
.archive-chip:hover {
  background: #dce9cc;
}
.select-cell {
  white-space: nowrap;
}
.select-btn {
  min-height: 32px;
  padding: 4px 10px;
  font-size: 12px;
}
.select-btn.active {
  background: #175849;
  border-color: #175849;
  color: #fff;
}
.data-table tr[data-selected='true'] td {
  background: #eef5ec;
}
.badge {
  display: inline-block;
  border-radius: 999px;
  padding: 2px 10px;
  font-size: 12px;
  background: #e6ede7;
  color: #344e40;
  white-space: nowrap;
}
.badge.verified {
  background: #dce9cc;
  color: #163e32;
}
.binding-modal {
  width: min(760px, 100%);
}
.binding-head {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  align-items: flex-start;
}
.binding-head h3 {
  margin: 0 0 6px;
}
.binding-point {
  margin: 0 0 4px;
  font-size: 14px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}
.binding-code {
  color: var(--muted, #50665e);
  font-size: 12px;
}
.binding-scope {
  margin: 0;
  font-size: 12px;
  color: var(--muted, #50665e);
}
.binding-hint {
  color: var(--muted, #50665e);
  font-size: 13px;
}
.binding-message {
  background: #eef5ec;
  border: 1px solid #b9cfb2;
  color: #163e32;
  border-radius: 6px;
  padding: 8px 10px;
  font-size: 13px;
}
.operator-row {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
  margin: 12px 0;
}
.operator-field {
  flex: 1;
  min-width: 220px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: var(--muted, #50665e);
}
.operator-field input {
  border: 1px solid #9eafa4;
  border-radius: 6px;
  padding: 8px;
  font: inherit;
}
.binding-section {
  border-top: 1px solid var(--border, #cfdbd5);
  padding-top: 10px;
  margin-top: 10px;
}
.binding-section h4 {
  margin: 0 0 8px;
  font-size: 13px;
}
.photo-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.photo-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  border: 1px solid var(--border, #cfdbd5);
  border-radius: 8px;
  padding: 8px 10px;
  background: #fafbfc;
}
.photo-item.candidate {
  background: #fff;
}
.photo-meta {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 12px;
  min-width: 0;
}
.photo-location {
  color: var(--muted, #50665e);
}
.complete-btn {
  margin-top: 10px;
}
@media (max-width: 720px) {
  .selection-actions {
    width: 100%;
  }
  .selection-actions .btn {
    flex: 1;
  }
  .photo-item {
    flex-direction: column;
    align-items: stretch;
  }
}
</style>
