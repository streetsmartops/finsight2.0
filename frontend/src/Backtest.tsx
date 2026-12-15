import { Alert, Box, Button, MenuItem, Paper, Stack, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, TextField, Typography } from '@mui/material'
import { useEffect, useMemo, useState } from 'react'
import { api } from './api'
import LineChartCard from './LineChartCard'
import { count, longDay, money, number, shortDay } from './format'
import { SERIES } from './theme'
import type { BacktestResult, BacktestView, StrategyKey } from './types'
import { Change, Page, Tile, Tiles, useLoad, Waiting } from './ui'

export default function Backtest({ version }: { version: number }) {
  const state = useLoad(api.backtest, version)
  return (
    <Page title="Backtest" intro="Replays your history one day at a time. On each day a rule sees only what was known then, and is scored on what happened next.">
      <Waiting state={state}>{(view) => <Content view={view} onResult={(result) => state.set({ ...view, result })} />}</Waiting>
    </Page>
  )
}

function Content({ view, onResult }: { view: BacktestView; onResult: (r: BacktestResult) => void }) {
  const { first, last, suggested_start } = view.range
  const [start, setStart] = useState(suggested_start ?? '')
  const [end, setEnd] = useState(last ?? '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  // The range grows as data arrives.
  useEffect(() => setEnd(last ?? ''), [last])

  if (!first || !last) return <Alert severity="info">There is no history yet. Import a file on the Sources page to run a backtest now.</Alert>

  const run = async () => {
    setBusy(true)
    setError('')
    try {
      onResult(await api.runBacktest(start, end))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  const limits = { min: first, max: last }
  return (
    <Stack spacing={2.5}>
      <Paper sx={{ p: 2 }}>
        <Stack direction="row" flexWrap="wrap" gap={2} alignItems="center">
          <TextField size="small" type="date" label="From" value={start} onChange={(e) => setStart(e.target.value)} InputLabelProps={{ shrink: true }} inputProps={limits} />
          <TextField size="small" type="date" label="To" value={end} onChange={(e) => setEnd(e.target.value)} InputLabelProps={{ shrink: true }} inputProps={limits} />
          <Button variant="contained" onClick={run} disabled={busy || !start || !end}>{busy ? 'Running…' : 'Run backtest'}</Button>
          <Typography variant="body2" color="text.secondary">History: {longDay(first)} to {longDay(last)}</Typography>
        </Stack>
        {error && <Alert severity="error" sx={{ mt: 2 }}>{error}</Alert>}
      </Paper>
      {view.result && <Result result={view.result} />}
    </Stack>
  )
}

function Result({ result }: { result: BacktestResult }) {
  const by = Object.fromEntries(result.strategies.map((s) => [s.key, s])) as Record<StrategyKey, BacktestResult['strategies'][number]>
  const [shown, setShown] = useState<StrategyKey>('fused')
  const chart = useMemo(() => {
    const totals: Record<string, number> = {}
    return result.strategies[0].daily.map(({ day }, i) => {
      const row: { day: string } & Record<string, number | string> = { day }
      for (const s of result.strategies) row[s.key] = totals[s.key] = (totals[s.key] ?? 0) + (s.daily[i]?.cost_usd ?? 0)
      return row
    })
  }, [result])
  const { fused, actual } = by
  const trades = by[shown].trades
  return (
    <>
      <Tiles>
        <Tile label="FinSight would have saved" value={money(fused.saving_usd)} note={`${fused.saving_pct}% over ${count(result.days, 'day')}`} />
        <Tile label="Shortages avoided" value={number(fused.short_days_avoided)} note={`of ${count(actual.short_days, 'server-day')} that really happened`} />
        <Tile label="Shortages caused" value={number(fused.short_days_caused)} note="server-days that were fine in reality" />
        <Tile label="Best possible saving" value={`${result.hindsight.saving_pct}%`} note="one fixed size each, knowing the future" />
      </Tiles>
      <Paper>
        <Box sx={{ p: 2, pb: 1 }}>
          <Typography variant="h2">Cost and capacity together</Typography>
          <Typography variant="body2" color="text.secondary">
            {shortDay(result.start)} to {shortDay(result.end)}, {count(result.servers, 'server')}. A server-day is short when peak use passes its limit.
          </Typography>
        </Box>
        <TableContainer>
          <Table size="small">
            <TableHead><TableRow><TableCell>Rule</TableCell><TableCell align="right">Cost</TableCell><TableCell align="right">Saving</TableCell><TableCell align="right">Short server-days</TableCell><TableCell align="right">Caused</TableCell><TableCell align="right">Changes</TableCell></TableRow></TableHead>
            <TableBody>
              {result.strategies.map((s) => (
                <TableRow key={s.key} sx={s.key === 'fused' ? { bgcolor: '#f0f6fe' } : undefined}>
                  <TableCell sx={{ minWidth: 240 }}><strong>{s.label}</strong><br /><Typography variant="caption" color="text.secondary">{s.description}</Typography></TableCell>
                  <TableCell align="right">{money(s.cost_usd)}</TableCell>
                  <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>{s.key === 'actual' ? '–' : `${money(s.saving_usd)} (${s.saving_pct}%)`}</TableCell>
                  <TableCell align="right">{number(s.short_days)}</TableCell>
                  <TableCell align="right">{s.key === 'actual' ? '–' : number(s.short_days_caused)}</TableCell>
                  <TableCell align="right">{s.key === 'actual' ? '–' : s.changes}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TableContainer>
      </Paper>
      <LineChartCard title="Total cost so far" subtitle="US dollars since the start of the backtest" data={chart} format={(v) => money(v)}
        series={result.strategies.map((s) => ({ key: s.key, label: s.label, colour: SERIES[s.key] }))} />
      <Paper>
        <Stack direction="row" flexWrap="wrap" gap={2} justifyContent="space-between" alignItems="center" sx={{ p: 2, pb: 1 }}>
          <Typography variant="h2">Changes made</Typography>
          <TextField select size="small" label="Rule" value={shown} onChange={(e) => setShown(e.target.value as StrategyKey)} sx={{ minWidth: 160 }}>
            {result.strategies.filter((s) => s.key !== 'actual').map((s) => <MenuItem key={s.key} value={s.key}>{s.label}</MenuItem>)}
          </TextField>
        </Stack>
        <TableContainer sx={{ maxHeight: 400 }}>
          <Table size="small" stickyHeader>
            <TableHead><TableRow><TableCell>Decided</TableCell><TableCell>Server</TableCell><TableCell>Size</TableCell><TableCell>Why</TableCell></TableRow></TableHead>
            <TableBody>
              {trades.map((t) => (
                <TableRow key={`${t.resource_id}-${t.decided}`}>
                  <TableCell sx={{ whiteSpace: 'nowrap' }}>{shortDay(t.decided)}</TableCell><TableCell>{t.name}</TableCell>
                  <TableCell><Change action={t.action} from={t.from} to={t.to} /></TableCell><TableCell sx={{ minWidth: 260 }}>{t.reason}</TableCell>
                </TableRow>
              ))}
              {!trades.length && <TableRow><TableCell colSpan={4}>This rule made no changes.</TableCell></TableRow>}
            </TableBody>
          </Table>
        </TableContainer>
      </Paper>
      <Typography variant="body2" color="text.secondary">
        A backtest is an estimate. It assumes usage would have been the same on another size, and that cost follows list price.
      </Typography>
    </>
  )
}
