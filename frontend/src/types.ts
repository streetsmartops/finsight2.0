export type Status = 'short' | 'at_risk' | 'oversized' | 'right_sized' | 'unknown'
export type Action = 'add' | 'reduce' | 'keep'

export interface Facts {
  cpu_peak_pct: number
  mem_peak_pct: number | null
  ple_seconds: number | null
}

export interface Evidence {
  days_of_data?: number
  days_to_limit?: number | null
  now?: Facts
  after?: Facts
}

export interface Server {
  resource_id: string
  name: string
  service: string
  team: string
  role: 'app' | 'db'
  instance_type: string
  monthly_usd: number | null
  saving_usd: number
  status: Status
  action: Action
  to_type: string
  reason: string
  evidence: Evidence
}

export interface ServiceRow {
  service: string
  team: string
  servers: number
  monthly_usd: number
  usd_per_1k_users: number | null
  cpu_peak_pct: number | null
  mem_peak_pct: number | null
  days_to_limit: number | null
  status: Status
  saving_usd: number
}

export interface Overview {
  day: string | null
  limits: { cpu_pct: number; mem_pct: number }
  servers: Server[]
  services: ServiceRow[]
  totals: {
    monthly_usd: number
    servers: number
    reducible_usd: number
    reduce_count: number
    needed_usd: number
    add_count: number
    at_risk: number
  } | null
}

export interface Trade {
  decided: string
  effective: string
  resource_id: string
  name: string
  service: string
  action: Action
  from: string
  to: string
  reason: string
}

export type StrategyKey = 'actual' | 'cost_only' | 'capacity_only' | 'fused'

export interface Strategy {
  key: StrategyKey
  label: string
  description: string
  cost_usd: number
  saving_usd: number
  saving_pct: number
  short_days: number
  short_days_caused: number
  short_days_avoided: number
  measured_days: number
  changes: number
  daily: { day: string; cost_usd: number }[]
  by_service: Record<string, number>
  trades: Trade[]
}

export interface BacktestResult {
  id: number
  start: string
  end: string
  days: number
  servers: number
  strategies: Strategy[]
  hindsight: { cost_usd: number; saving_pct: number }
}

export interface BacktestView {
  range: { first: string | null; last: string | null; suggested_start: string | null }
  result: BacktestResult | null
}

export type OrderStatus = 'proposed' | 'approved' | 'active' | 'rejected' | 'withdrawn'

export interface Order {
  id: number
  name: string
  service: string
  team: string
  created_day: string
  action: Action
  from_type: string
  to_type: string
  reason: string
  evidence: Evidence
  expected_daily_usd: number
  status: OrderStatus
  effective_day: string | null
  days_active: number
  realised_usd: number
  short_days: number
}

export interface PaperState {
  opened: string
  current: string
  auto_approve: boolean
  days: number
  actual_usd: number
  paper_usd: number
  saving_usd: number
  saving_pct: number
  actual_short_days: number
  paper_short_days: number
  short_days_caused: number
  short_days_avoided: number
  daily: { day: string; actual_usd: number; paper_usd: number; actual_short: number; paper_short: number }[]
  orders: Order[]
}

export interface PaperView {
  paper: PaperState | null
  days_left: number | null
}

export interface SyncRun {
  id: number
  finished_at: string
  source: 'cost' | 'capacity'
  day: string
  ok: number
  servers: number
  message: string
}

export interface Sources {
  mode: 'demo' | 'live'
  day: string | null
  match: { both: number; cost_only: number; capacity_only: number; memory_unknown: number }
  linked: { cost: boolean; capacity: boolean }
  latest: Partial<Record<'cost' | 'capacity', SyncRun>>
  runs: SyncRun[]
  /** Whether Claude words the answers on the Ask page. */
  claude: boolean
}

export interface Spike {
  team: string
  region: string
  service: string
  start: string
  end: string
  days: number
  ongoing: boolean
  cause: 'servers' | 'size' | 'price'
  explanation: string
  daily_usd: number
  baseline_usd: number
  excess_usd: number
}

export interface Insights {
  day: string
  spikes: Spike[]
  forecast: {
    history: { day: string; usd: number }[]
    forecast: { day: string; usd: number; low: number; high: number }[]
    days: number
    total_usd: number
    end_usd: number
    end_low_usd: number
    end_high_usd: number
  } | null
  change: { before_usd: number; after_usd: number; services: { service: string; delta_usd: number }[] } | null
}

export interface Answer {
  question: string
  answer: string
  citations: string[]
  used_llm: boolean
  evidence: { id: string; source: string; text: string }[]
}

export interface Policy {
  lookback_days: number
  horizon_days: number
  cadence_days: number
  lead_days: number
  cooldown_days: number
  min_data_days: number
  cpu_target_pct: number
  cpu_limit_pct: number
  mem_target_pct: number
  mem_limit_pct: number
  ple_safe_seconds: number
  ple_limit_seconds: number
  min_saving_pct: number
  commitment_daily_usd: number
}

export interface PolicyView {
  policy: Policy
  defaults: Policy
}
