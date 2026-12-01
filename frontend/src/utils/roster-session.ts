/**
 * 沿岸名册的本地办理记忆。
 *
 * 手机切后台、切换河段或跳到别的模块再回来时，WorkbenchView 会因路由
 * key 变化而重建，内存选中状态会丢失。这里把“某一份提交条件的名册”
 * 及其选中点（含出具时的状态快照）持久化到 localStorage：
 *
 * - selections：按名册身份（模块 + 规范化条件签名）保存选中的待复测点，
 *   点上的 status 是名册出具/查询时的冻结状态；
 * - viewState：每个模块最近一次提交的条件，回到该模块时恢复原名册；
 * - operator：登记人/核认复测员姓名，便于“另一名复测员核认”的办理。
 */
import type { EntryRow } from '@/data/types'

const SELECTION_KEY = 'watershed_patrol_roster_selections_v1'
const VIEW_KEY = 'watershed_patrol_roster_view_v1'
const OPERATOR_KEY = 'watershed_patrol_roster_operator_v1'

export interface SavedRosterPoint {
  id: number
  code: string
  name: string
  /** 名册出具（该次查询快照）时的状态，例如“待复测”。 */
  status: string
  capturedAt: string
  /** 出具时该行的完整快照，供退回/重选时核对编号与状态一一对应。 */
  row: EntryRow
}

export interface RosterSelectionRecord {
  rosterKey: string
  module: string
  conditions: Record<string, string>
  scopeLabel: string
  rosterId: string | null
  point: SavedRosterPoint | null
  updatedAt: string
}

export interface RosterViewState {
  module: string
  filters: Record<string, string>
  rosterKey: string
  updatedAt: string
}

/** 去掉空值并 trim，得到真正提交给后端的条件。 */
export function sanitizeFilters(filters: Record<string, string>): Record<string, string> {
  const out: Record<string, string> = {}
  for (const [key, value] of Object.entries(filters ?? {})) {
    const text = String(value ?? '').trim()
    if (text) out[key] = text
  }
  return out
}

/** 名册身份：同一模块 + 同一份完整条件才是同一份名册。 */
export function rosterKeyOf(module: string, filters: Record<string, string>): string {
  const clean = sanitizeFilters(filters)
  const parts = Object.keys(clean)
    .sort()
    .map((key) => `${key}=${clean[key]}`)
  return `${module}|${parts.join('&')}`
}

export function scopeLabelOf(filters: Record<string, string>): string {
  const section = sanitizeFilters(filters)['河段'] ?? ''
  if (section) return section
  return '全河段'
}

function readJsonMap<T>(key: string): Record<string, T> {
  try {
    const raw = localStorage.getItem(key)
    return raw ? (JSON.parse(raw) as Record<string, T>) : {}
  } catch {
    return {}
  }
}

function writeJsonMap(key: string, value: Record<string, unknown>): void {
  try {
    localStorage.setItem(key, JSON.stringify(value))
  } catch {
    // 隐私模式或配额不足时静默降级为内存态（本次会话仍可用）。
  }
}

export function loadRosterSelections(): Record<string, RosterSelectionRecord> {
  return readJsonMap<RosterSelectionRecord>(SELECTION_KEY)
}

export function getRosterSelection(rosterKey: string): RosterSelectionRecord | null {
  return loadRosterSelections()[rosterKey] ?? null
}

export function listRosterSelections(module?: string): RosterSelectionRecord[] {
  return Object.values(loadRosterSelections())
    .filter((record) => !module || record.module === module)
    .sort((a, b) => (a.updatedAt < b.updatedAt ? 1 : -1))
}

export function saveRosterSelection(record: RosterSelectionRecord): void {
  const all = loadRosterSelections()
  all[record.rosterKey] = record
  writeJsonMap(SELECTION_KEY, all)
}

export function clearRosterSelection(rosterKey: string): void {
  const all = loadRosterSelections()
  delete all[rosterKey]
  writeJsonMap(SELECTION_KEY, all)
}

export function loadViewState(module: string): RosterViewState | null {
  return readJsonMap<RosterViewState>(VIEW_KEY)[module] ?? null
}

export function saveViewState(state: RosterViewState): void {
  const all = readJsonMap<RosterViewState>(VIEW_KEY)
  all[state.module] = state
  writeJsonMap(VIEW_KEY, all)
}

export type OperatorKind = 'registrar' | 'verifier'

export function getOperatorName(kind: OperatorKind): string {
  const fallback = kind === 'registrar' ? '周敏' : '李核'
  try {
    return localStorage.getItem(`${OPERATOR_KEY}:${kind}`) || fallback
  } catch {
    return fallback
  }
}

export function setOperatorName(kind: OperatorKind, name: string): void {
  try {
    localStorage.setItem(`${OPERATOR_KEY}:${kind}`, name)
  } catch {
    /* ignore */
  }
}

/** 每次查询提交生成一个办理令牌；列表分页与导出共用它以钉住同一份快照。 */
export function mintSubmissionId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `sub_${crypto.randomUUID()}`
  }
  return `sub_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`
}
