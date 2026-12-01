/** 工作台的记录、分页结果与操作回执。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: string | number | boolean
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  hold?: { action: string; source: string; match_field: string; source_status: string; message: string } | null
  metrics: string[]
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
  /** 本次查询提交的冻结名册令牌（列表/导出共用）。 */
  roster_id?: string | null
  roster_scope?: string | null
  roster_total?: number | null
  snapshot_at?: number | null
  condition?: Record<string, unknown> | null
}

export type ActionResult = {
  ok: boolean
  message: string
  entry?: EntryRow | null
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}

/** 影像挂接的核认状态（存储在 cross_refs 对应的 link_states 中）。 */
export type LinkState = {
  ref_key?: string
  bound_by?: string | null
  bound_at?: string | null
  verified?: boolean
  verified_by?: string | null
  verified_at?: string | null
  note?: string | null
  [key: string]: unknown
}

export type BoundPhotoItem = {
  photo: EntryRow
  state: LinkState
  verified: boolean
}

export type BindingView = {
  point: EntryRow
  roster_id?: string | null
  in_roster: boolean
  scope?: string | null
  scope_label?: string | null
  bound: BoundPhotoItem[]
  candidates: EntryRow[]
  bound_total: number
  verified_total: number
  all_verified: boolean
}
