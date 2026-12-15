import { Alert, Box, Paper, Stack, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, Typography } from '@mui/material'
import { api } from './api'
import { count, longDay, money, shortDay } from './format'
import LineChartCard from './LineChartCard'
import { SERIES } from './theme'
import type { Insights, Spike } from './types'
import { Page, Tile, Tiles, useLoad, Waiting } from './ui'

export default function Spending({ version }: { version: number }) {
  const state = useLoad(api.insights, version)
  return (
    <Page title="Spending" intro="Cost spikes and what was behind them, what changed lately, and where spend is heading.">
      {!state.busy && !state.error && !state.data
        ? <Alert severity="info">There is no settled cost data yet. Link your apps or import a file on the Sources page.</Alert>
        : <Waiting state={state}>{(data) => <Content data={data} />}</Waiting>}
    </Page>
  )
}

const signed = (value: number) => `${value < 0 ? '−' : '+'}${money(Math.abs(value))}`

function Content({ data }: { data: Insights }) {
  const { forecast: f, change, spikes } = data
  const extra = spikes.reduce((sum, s) => sum + s.excess_usd, 0)
  return (
    <Stack spacing={2.5}>
      <Tiles>
        <Tile label="Spend now" value={change ? `${money(change.after_usd)}/day` : '–'} note="average of the last 14 days" />
        <Tile label="Change" value={change ? `${signed(change.after_usd - change.before_usd)}/day` : '–'} note="against the 14 days before" />
        <Tile label={f ? `Expected in ${f.days} days` : 'Forecast'} value={f ? `${money(f.end_usd)}/day` : '–'} note={f ? `likely ${money(f.end_low_usd)} to ${money(f.end_high_usd)}` : 'needs 28 days of cost'} />
        <Tile label="Cost of spikes" value={money(extra)} note={`${count(spikes.length, 'spike')} in 90 days`} />
      </Tiles>

      {f && (
        <LineChartCard title="Spend per day" format={(v) => money(v)}
          subtitle={`Last 60 days and the next ${f.days}, if nothing changes. The forecast adds up to ${money(f.total_usd)}.`}
          series={[{ key: 'actual', label: 'Actual', colour: SERIES.actual }, { key: 'expected', label: 'Forecast', colour: SERIES.fused }]}
          data={[...f.history.map((p) => ({ day: p.day, actual: p.usd })), ...f.forecast.map((p) => ({ day: p.day, expected: p.usd }))]} />
      )}

      <Paper>
        <Box sx={{ p: 2, pb: 1 }}>
          <Typography variant="h2">Cost spikes</Typography>
          <Typography variant="body2" color="text.secondary">Days when a service cost at least 10% more than its normal level, up to {longDay(data.day)}.</Typography>
        </Box>
        <TableContainer>
          <Table size="small">
            <TableHead><TableRow><TableCell>Service</TableCell><TableCell>When</TableCell><TableCell align="right">Cost per day</TableCell><TableCell align="right">Extra in total</TableCell><TableCell>Likely reason</TableCell></TableRow></TableHead>
            <TableBody>
              {spikes.map((s) => <SpikeRow key={`${s.service}-${s.region}-${s.team}-${s.start}`} spike={s} />)}
              {!spikes.length && <TableRow><TableCell colSpan={5}>No spikes in the last 90 days.</TableCell></TableRow>}
            </TableBody>
          </Table>
        </TableContainer>
      </Paper>

      {change && (
        <Paper>
          <Box sx={{ p: 2, pb: 1 }}>
            <Typography variant="h2">What changed</Typography>
            <Typography variant="body2" color="text.secondary">Average cost per day, last 14 days against the 14 before. Very small changes are left out.</Typography>
          </Box>
          <TableContainer>
            <Table size="small">
              <TableHead><TableRow><TableCell>Service</TableCell><TableCell align="right">Change per day</TableCell></TableRow></TableHead>
              <TableBody>
                {change.services.map((s) => <TableRow key={s.service}><TableCell>{s.service}</TableCell><TableCell align="right">{signed(s.delta_usd)}</TableCell></TableRow>)}
                {!change.services.length && <TableRow><TableCell colSpan={2}>No service changed by much.</TableCell></TableRow>}
              </TableBody>
            </Table>
          </TableContainer>
        </Paper>
      )}
    </Stack>
  )
}

function SpikeRow({ spike: s }: { spike: Spike }) {
  return (
    <TableRow>
      <TableCell><strong>{s.service}</strong><br /><Typography variant="caption" color="text.secondary">{[s.team, s.region].filter(Boolean).join(' · ')}</Typography></TableCell>
      <TableCell sx={{ whiteSpace: 'nowrap' }}>{s.days === 1 ? shortDay(s.start) : `${shortDay(s.start)} to ${shortDay(s.end)}`}{s.ongoing && ', ongoing'}</TableCell>
      <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>{money(s.daily_usd)}, normally {money(s.baseline_usd)}</TableCell>
      <TableCell align="right">{money(s.excess_usd)}</TableCell>
      <TableCell sx={{ minWidth: 280 }}>{s.explanation}</TableCell>
    </TableRow>
  )
}
