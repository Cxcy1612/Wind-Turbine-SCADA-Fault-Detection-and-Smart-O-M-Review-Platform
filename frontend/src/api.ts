export type Status = 'normal' | 'review_required' | 'anomaly'
export const labels: Record<Status, string> = { normal: '正常', review_required: '待复核', anomaly: '异常' }

export interface Summary {
  total: number
  asset_count: number
  review_required: number
  conflicts: number
  review_without_conflict: number
  normal: number
  anomaly: number
}
export interface Health {
  source: 'archive' | 'example'
  summary: Summary
  assets: string[]
  farms: string[]
  inference: {mode: string, provider?: string, report_mode?: string, retrieval_mode?: string}
}
export interface Row {
  event_id: number
  asset_id: string
  farm_id: string
  fusion_status: Status
  model_conflict: boolean
  analysis_window: {start: string, end: string}
}
export interface Page {
  total: number
  items: Row[]
  source: Health['source']
}
export interface Detail extends Row {
  source: Health['source']
  reason: string
  limitations: string[]
  offline: null | {status: Status, probability: number}
  streaming: null | {count: number, meaningful: boolean, buffer_hours: number}
  convae: {detected: boolean | null, lead_days: number | null, lookback_days: number | null, hours: number | null}
  sensors: {feature: string, mean_error: number}[]
  gaps: null | {previous_time: string, next_time: string, inside_interval: boolean, missing_grid_steps: number}[]
  sources: Record<string, string>
}
export interface Reply {
  event_id: number
  asset_id: string
  farm_id: string
  source: Health['source']
  answer: string
  requires_human_review: boolean | null
  evidence_status: string
  validation_passed: boolean | null
  citations: Record<string, string>
}

export async function request<T>(url: string, signal: AbortSignal, body?: object): Promise<T> {
  const res = await fetch(url, {
    signal, cache: 'no-store',
    ...(body && {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)}),
  })
  const data = await res.json()
  if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : '请求失败，请重试。')
  return data
}

export function friendly(e: unknown) {
  return e instanceof Error && /[\u4e00-\u9fff]/.test(e.message)
    ? e.message : '无法连接本地复核服务，请检查启动状态并重试。'
}

export const stamp = (s: string) => s.slice(0,16).replace('T',' ')
export const fmt = (n: number) => Number(n.toFixed(2)).toString()
