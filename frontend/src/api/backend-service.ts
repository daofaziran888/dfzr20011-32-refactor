import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type {
  ActionResult,
  BindingView,
  EntryRow,
  OverviewResult,
  PageResult,
} from '@/data/types'

export { moduleMeta }

export interface ListOptions {
  /** 同一次查询提交的名册令牌：分页与导出共用，钉住同一份冻结范围。 */
  rosterId?: string | null
  signal?: AbortSignal
}

function buildQuery(
  filters: Record<string, string> = {},
  extra: Record<string, string | number | null | undefined> = {},
): URLSearchParams {
  const query = new URLSearchParams()
  for (const [key, value] of Object.entries(filters)) {
    const text = String(value ?? '').trim()
    if (text) query.set(key, text)
  }
  for (const [key, value] of Object.entries(extra)) {
    if (value !== null && value !== undefined && String(value) !== '') {
      query.set(key, String(value))
    }
  }
  return query
}

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
  options: ListOptions = {},
): Promise<PageResult> {
  const query = buildQuery(filters, { size: '200', roster_id: options.rosterId ?? null })
  const items: EntryRow[] = []
  let rosterMeta: Pick<
    PageResult,
    'roster_id' | 'roster_scope' | 'roster_total' | 'snapshot_at' | 'condition'
  > = {}
  for (let page = 1; ; page++) {
    query.set('page', String(page))
    if (options.rosterId) query.set('roster_id', options.rosterId)
    const response = await request(`/api/${key}?${query}`, { signal: options.signal })
    if (!response.ok) throw new Error('业务数据读取失败')
    const result: PageResult = await response.json()
    if (!rosterMeta.roster_id && result.roster_id) {
      rosterMeta = {
        roster_id: result.roster_id,
        roster_scope: result.roster_scope ?? null,
        roster_total: result.roster_total ?? null,
        snapshot_at: result.snapshot_at ?? null,
        condition: result.condition ?? null,
      }
    }
    items.push(...result.items)
    if (!result.items.length || items.length >= result.total) {
      return { ...result, ...rosterMeta, items, total: items.length }
    }
  }
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
  operator?: string,
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({ action, operator: operator ?? null }),
  })
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
  options: ListOptions = {},
): Promise<void> {
  const query = buildQuery(filters, { roster_id: options.rosterId ?? null })
  const response = await request(`/api/${key}/export?${query.toString()}`, {
    signal: options.signal,
  })
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  // 下载名称沿用既有口径：<模块 key>.csv（bankline.csv / marker.csv）。
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}

// ── 沿岸名册：岸线观测影像绑定 / 核认 / 复测收口 ─────────────────────────

export async function getBanklineBindingView(
  banklineId: number,
  rosterId?: string | null,
): Promise<BindingView> {
  const query = buildQuery({}, { roster_id: rosterId ?? null })
  const response = await request(`/api/cross/bankline/${banklineId}/binding-view?${query}`)
  if (!response.ok) throw new Error('影像绑定读取失败')
  return (await response.json()) as BindingView
}

export async function bindBanklinePhoto(
  banklineId: number,
  photoId: number,
  operator: string,
  rosterId?: string | null,
): Promise<ActionResult> {
  const query = buildQuery({}, { photo_id: photoId, operator, roster_id: rosterId ?? null })
  const response = await request(
    `/api/cross/bankline/${banklineId}/bind-photo?${query.toString()}`,
    { method: 'POST' },
  )
  return (await response.json()) as ActionResult
}

export async function verifyBanklinePhoto(
  photoId: number,
  banklineId: number,
  verifier: string,
): Promise<ActionResult> {
  const query = buildQuery({}, { bankline_id: banklineId, verifier })
  const response = await request(
    `/api/cross/photo/${photoId}/verify-bankline?${query.toString()}`,
    { method: 'POST' },
  )
  return (await response.json()) as ActionResult
}

export async function completeBanklineRetest(
  banklineId: number,
  operator: string,
): Promise<ActionResult> {
  const query = buildQuery({}, { operator })
  const response = await request(
    `/api/cross/bankline/${banklineId}/complete-retest?${query.toString()}`,
    { method: 'POST' },
  )
  return (await response.json()) as ActionResult
}
