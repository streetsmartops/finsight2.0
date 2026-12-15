import { Alert, Box, Button, Dialog, DialogActions, DialogContent, DialogContentText, DialogTitle, FormControlLabel, Paper, Stack, Switch, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, Typography } from '@mui/material'
import { useMemo, useState } from 'react'
import { api } from './api'
import LineChartCard from './LineChartCard'
import { count, longDay, money, number, shortDay } from './format'
import { SERIES } from './theme'
import type { Order, OrderStatus, PaperState, PaperView } from './types'
import { Change, Page, Tile, Tiles, useLoad, Waiting } from './ui'

const STATUS: Record<OrderStatus, string> = {
  proposed: 'Waiting for you', approved: 'Starting', active: 'Active', rejected: 'Declined', withdrawn: 'Withdrawn',
}
const signed = (v: number) => `${v < -0.005 ? '−' : '+'}${money(Math.abs(v))}`

export default function PaperMode({ version, onChange }: { version: number; onChange: () => void }) {
  const state = useLoad(api.paper, version)
  const [error, setError] = useState('')
  const [confirm, setConfirm] = useState(false)
  const [busy, setBusy] = useState(false)

  const act = async (work: Promise<PaperView>) => {
    setBusy(true)
    setError('')
    try {
      state.set(await work)
      onChange()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  const paper = state.data?.paper
  return (
    <Page title="Paper mode" intro="Follow the suggestions on a copy of your fleet. Each new day of real cost and usage scores them. Nothing changes in AWS."
      actions={paper && <Button onClick={() => setConfirm(true)}>Start again</Button>}>
      {error && <Alert severity="error" onClose={() => setError('')}>{error}</Alert>}
      <Waiting state={state}>
        {(view) => view.paper
          ? <Content paper={view.paper} demo={view.days_left !== null} busy={busy} act={act} />
          : <Paper sx={{ p: 3 }}>
              <Typography sx={{ mb: 2 }}>Start with a copy of the servers you run today. You then decide which suggestions to try.</Typography>
              <Button variant="contained" disabled={busy} onClick={() => act(api.openPaper(false))}>Start paper mode</Button>
            </Paper>}
      </Waiting>
      <Dialog open={confirm} onClose={() => setConfirm(false)}>
        <DialogTitle>Start paper mode again?</DialogTitle>
        <DialogContent><DialogContentText>This deletes the current results and proposals, then starts from the servers you run now. Your cost and usage data is kept.</DialogContentText></DialogContent>
        <DialogActions>
          <Button onClick={() => setConfirm(false)}>Cancel</Button>
          <Button color="error" onClick={() => { setConfirm(false); act(api.openPaper(paper?.auto_approve ?? false)) }}>Start again</Button>
        </DialogActions>
      </Dialog>
    </Page>
  )
}

function Content({ paper, demo, busy, act }: { paper: PaperState; demo: boolean; busy: boolean; act: (w: Promise<PaperView>) => void }) {
  const open = paper.orders.filter((o) => o.status === 'proposed')
  const rest = paper.orders.filter((o) => o.status !== 'proposed')
  const chart = useMemo(() => {
    let actual = 0
    let mine = 0
    return paper.daily.map((d) => ({ day: d.day, actual: (actual += d.actual_usd), fused: (mine += d.paper_usd) }))
  }, [paper.daily])
  return (
    <Stack spacing={2.5}>
      <Tiles>
        <Tile label="Saved on paper" value={money(paper.saving_usd)} note={paper.days ? `${paper.saving_pct}% over ${count(paper.days, 'day')}` : `Opened ${shortDay(paper.opened)}`} />
        <Tile label="Cost on paper" value={money(paper.paper_usd)} note={`${money(paper.actual_usd)} in reality`} />
        <Tile label="Shortages avoided" value={number(paper.short_days_avoided)} note={`of ${count(paper.actual_short_days, 'server-day')} that happened`} />
        <Tile label="Shortages caused" value={number(paper.short_days_caused)} note="server-days that were fine in reality" />
      </Tiles>

      <Paper>
        <Stack direction="row" flexWrap="wrap" gap={1.5} justifyContent="space-between" alignItems="center" sx={{ p: 2, pb: 1 }}>
          <Box>
            <Typography variant="h2">{open.length ? count(open.length, 'suggestion') + ' to review' : 'No suggestions to review'}</Typography>
            <Typography variant="body2" color="text.secondary">New ones are added weekly. Approved changes start after the lead time in Settings.</Typography>
          </Box>
          <Stack direction="row" flexWrap="wrap" gap={1} alignItems="center">
            <FormControlLabel label="Approve automatically" control={<Switch checked={paper.auto_approve} disabled={busy} onChange={(_, on) => act(api.setAutoApprove(on))} />} />
            {open.length > 0 && <Button variant="contained" disabled={busy} onClick={() => act(api.resolveOrders(open.map((o) => o.id), true))}>Approve all {open.length}</Button>}
          </Stack>
        </Stack>
        {open.length > 0 && (
          <TableContainer sx={{ maxHeight: 420 }}>
            <Table size="small" stickyHeader>
              <TableHead><TableRow><TableCell>Server</TableCell><TableCell>Size</TableCell><TableCell>Why</TableCell><TableCell align="right">Expected saving</TableCell><TableCell /></TableRow></TableHead>
              <TableBody>
                {open.map((o) => (
                  <TableRow key={o.id}>
                    <TableCell>{o.name}</TableCell>
                    <TableCell><Change action={o.action} from={o.from_type} to={o.to_type} /></TableCell>
                    <TableCell sx={{ minWidth: 240 }}>{o.reason}</TableCell>
                    <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>{signed(o.expected_daily_usd * 365 / 12)}/mo</TableCell>
                    <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>
                      <Button size="small" disabled={busy} aria-label={`Approve ${o.name}`} onClick={() => act(api.resolveOrders([o.id], true))}>Approve</Button>
                      <Button size="small" color="inherit" disabled={busy} aria-label={`Decline ${o.name}`} onClick={() => act(api.resolveOrders([o.id], false))}>Decline</Button>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </TableContainer>
        )}
      </Paper>

      {paper.days > 0 ? (
        <LineChartCard title="Total cost so far" subtitle={`US dollars since ${longDay(paper.opened)}`} data={chart} format={(v) => money(v)}
          series={[{ key: 'actual', label: 'What you ran', colour: SERIES.actual }, { key: 'fused', label: 'On paper', colour: SERIES.fused }]} />
      ) : (
        <Alert severity="info">{demo ? 'Approve some suggestions, then select Next week at the top to see how they do.' : 'Results appear after the next sync. Recent days wait two days for costs to settle.'}</Alert>
      )}
      {rest.length > 0 && <Scorecard orders={rest} />}
    </Stack>
  )
}

function Scorecard({ orders }: { orders: Order[] }) {
  return (
    <Paper>
      <Box sx={{ p: 2, pb: 1 }}>
        <Typography variant="h2">Scorecard</Typography>
        <Typography variant="body2" color="text.secondary">What each change was expected to save, and what it has saved. A minus means it cost more, as added capacity does.</Typography>
      </Box>
      <TableContainer sx={{ maxHeight: 460 }}>
        <Table size="small" stickyHeader>
          <TableHead><TableRow><TableCell>Server</TableCell><TableCell>Size</TableCell><TableCell>Status</TableCell><TableCell align="right">Days</TableCell><TableCell align="right">Expected</TableCell><TableCell align="right">Saved</TableCell><TableCell align="right">Days short</TableCell></TableRow></TableHead>
          <TableBody>
            {orders.map((o) => (
              <TableRow key={o.id}>
                <TableCell>{o.name}</TableCell><TableCell><Change action={o.action} from={o.from_type} to={o.to_type} /></TableCell>
                <TableCell sx={{ whiteSpace: 'nowrap' }}>{STATUS[o.status]}{o.effective_day ? `, ${shortDay(o.effective_day)}` : ''}</TableCell>
                <TableCell align="right">{o.days_active || '–'}</TableCell>
                <TableCell align="right">{o.days_active ? signed(o.expected_daily_usd * o.days_active) : '–'}</TableCell>
                <TableCell align="right">{o.days_active ? signed(o.realised_usd) : '–'}</TableCell>
                <TableCell align="right">{o.days_active ? o.short_days : '–'}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </TableContainer>
    </Paper>
  )
}
