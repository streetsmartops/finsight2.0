import { Alert, Box, Paper, Stack, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, ToggleButton, ToggleButtonGroup, Typography } from '@mui/material'
import { useState } from 'react'
import { api } from './api'
import { count, longDay, money, runway } from './format'
import type { Overview as Data, Server } from './types'
import { Change, Meter, Page, StatusLabel, Tile, Tiles, useLoad, Waiting } from './ui'

type Filter = 'changes' | 'add' | 'reduce' | 'all'

export default function Overview({ version }: { version: number }) {
  const state = useLoad(api.overview, version)
  return (
    <Page title="Overview" intro="What each service costs, how close it is to its limit, and the size that balances the two.">
      <Waiting state={state}>{(data) => <Content data={data} />}</Waiting>
    </Page>
  )
}

function Content({ data }: { data: Data }) {
  const [filter, setFilter] = useState<Filter>('changes')
  const t = data.totals
  if (!t || !data.day) return <Alert severity="info">There is no data yet. Link your apps or import a file on the Sources page.</Alert>
  const shown = data.servers
    .filter((s) => filter === 'all' || (filter === 'changes' ? s.action !== 'keep' : s.action === filter))
    .sort((a, b) => Number(b.action === 'add') - Number(a.action === 'add') || b.saving_usd - a.saving_usd || a.name.localeCompare(b.name))
  return (
    <Stack spacing={2.5}>
      <Tiles>
        <Tile label="Compute cost" value={`${money(t.monthly_usd)}/mo`} note={`${count(t.servers, 'server')}, ${longDay(data.day)}`} />
        <Tile label="Could be saved" value={`${money(t.reducible_usd)}/mo`} note={`by shrinking ${count(t.reduce_count, 'server')}`} />
        <Tile label="Needs more capacity" value={count(t.add_count, 'server')} note={`would add ${money(t.needed_usd)}/mo`} />
        <Tile label="Net change" value={`${money(t.needed_usd - t.reducible_usd)}/mo`} note="if every suggestion is followed" />
      </Tiles>

      <Paper>
        <Box sx={{ p: 2, pb: 1 }}>
          <Typography variant="h2">Services</Typography>
          <Typography variant="body2" color="text.secondary">
            Peaks are for the busiest server, including expected growth. The mark on each bar is the limit.
          </Typography>
        </Box>
        <TableContainer>
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell>Service</TableCell><TableCell>Status</TableCell><TableCell align="right">Cost per month</TableCell>
                <TableCell align="right">Per 1,000 users</TableCell><TableCell>Peak CPU</TableCell><TableCell>Peak memory</TableCell>
                <TableCell>Time to limit</TableCell><TableCell align="right">If resized</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {data.services.map((s) => (
                <TableRow key={s.service}>
                  <TableCell><strong>{s.service}</strong><br /><Typography variant="caption" color="text.secondary">{[s.team, count(s.servers, 'server')].filter(Boolean).join(' · ')}</Typography></TableCell>
                  <TableCell><StatusLabel status={s.status} /></TableCell>
                  <TableCell align="right">{money(s.monthly_usd)}</TableCell>
                  <TableCell align="right">{money(s.usd_per_1k_users)}</TableCell>
                  <TableCell><Meter value={s.cpu_peak_pct} limit={data.limits.cpu_pct} /></TableCell>
                  <TableCell><Meter value={s.mem_peak_pct} limit={data.limits.mem_pct} /></TableCell>
                  <TableCell sx={{ whiteSpace: 'nowrap' }}>{s.status === 'unknown' ? '–' : runway(s.days_to_limit)}</TableCell>
                  <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>{Math.abs(s.saving_usd) < 0.5 ? 'No change' : `${s.saving_usd > 0 ? '−' : '+'}${money(Math.abs(s.saving_usd))}/mo`}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TableContainer>
      </Paper>

      <Paper>
        <Stack direction="row" flexWrap="wrap" gap={1.5} justifyContent="space-between" sx={{ p: 2, pb: 1 }}>
          <Box>
            <Typography variant="h2">Suggested sizes</Typography>
            <Typography variant="body2" color="text.secondary">FinSight never changes AWS. Try these in Paper mode first.</Typography>
          </Box>
          <ToggleButtonGroup size="small" exclusive value={filter} onChange={(_, v: Filter | null) => v && setFilter(v)} aria-label="Filter servers">
            <ToggleButton value="changes">All changes</ToggleButton><ToggleButton value="add">Larger</ToggleButton>
            <ToggleButton value="reduce">Smaller</ToggleButton><ToggleButton value="all">Every server</ToggleButton>
          </ToggleButtonGroup>
        </Stack>
        <TableContainer sx={{ maxHeight: 520 }}>
          <Table size="small" stickyHeader>
            <TableHead><TableRow><TableCell>Server</TableCell><TableCell>Size</TableCell><TableCell>Why</TableCell><TableCell align="right">Cost change</TableCell></TableRow></TableHead>
            <TableBody>
              {shown.map((s) => <ServerRow key={s.resource_id} server={s} />)}
              {!shown.length && <TableRow><TableCell colSpan={4}>No servers match this filter.</TableCell></TableRow>}
            </TableBody>
          </Table>
        </TableContainer>
      </Paper>
    </Stack>
  )
}

function ServerRow({ server: s }: { server: Server }) {
  return (
    <TableRow>
      <TableCell>{s.name}</TableCell>
      <TableCell>{s.action === 'keep' ? s.instance_type : <Change action={s.action} from={s.instance_type} to={s.to_type} />}</TableCell>
      <TableCell sx={{ minWidth: 260 }}>{s.reason}</TableCell>
      <TableCell align="right" sx={{ whiteSpace: 'nowrap' }}>
        {s.action === 'keep' || s.monthly_usd === null ? '–' : `${s.saving_usd > 0 ? '−' : '+'}${money(Math.abs(s.saving_usd))}/mo`}
      </TableCell>
    </TableRow>
  )
}
