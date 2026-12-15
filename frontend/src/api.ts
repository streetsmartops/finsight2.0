import type { Answer, BacktestResult, BacktestView, Insights, Overview, PaperView, Policy, PolicyView, Sources } from './types'

const TOKEN_KEY = 'finsight-token'

export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message)
  }
}

export const saveToken = (token: string) => sessionStorage.setItem(TOKEN_KEY, token)

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const headers: Record<string, string> = {}
  const token = sessionStorage.getItem(TOKEN_KEY)
  if (token) headers.Authorization = `Bearer ${token}`
  const isFile = body instanceof Blob
  if (body !== undefined) headers['Content-Type'] = isFile ? 'text/csv' : 'application/json'
  let response: Response
  try {
    response = await fetch(`/api${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : isFile ? body : JSON.stringify(body),
    })
  } catch {
    throw new ApiError('FinSight is not responding. Check that the server is running.', 0)
  }
  const data = await response.json().catch(() => null)
  if (!response.ok) {
    const detail = typeof data?.detail === 'string' ? data.detail : `Something went wrong (${response.status})`
    throw new ApiError(detail, response.status)
  }
  return data as T
}

export const api = {
  overview: () => call<Overview>('GET', '/overview'),
  insights: () => call<Insights | null>('GET', '/insights'),
  ask: (question: string) => call<Answer>('POST', '/ask', { question }),
  backtest: () => call<BacktestView>('GET', '/backtest'),
  runBacktest: (start: string, end: string) => call<BacktestResult>('POST', '/backtest', { start, end }),
  paper: () => call<PaperView>('GET', '/paper'),
  openPaper: (auto_approve: boolean) => call<PaperView>('POST', '/paper/open', { auto_approve }),
  setAutoApprove: (auto_approve: boolean) => call<PaperView>('PUT', '/paper/auto-approve', { auto_approve }),
  resolveOrders: (ids: number[], approve: boolean) => call<PaperView>('POST', '/paper/orders', { ids, approve }),
  advance: (days: number) => call<PaperView>('POST', '/demo/advance', { days }),
  resetDemo: () => call<PaperView>('POST', '/demo/reset'),
  sources: () => call<Sources>('GET', '/sources'),
  sync: () => call<unknown>('POST', '/sources/sync'),
  importCsv: (file: File) =>
    call<{ rows: number; servers: number; unknown_types: string[] }>('POST', '/sources/import', file),
  policy: () => call<PolicyView>('GET', '/policy'),
  savePolicy: (policy: Policy) => call<PolicyView>('PUT', '/policy', policy),
}
