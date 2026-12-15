import { Alert, Box, Button, Paper, Stack, TextField, Typography } from '@mui/material'
import { useEffect, useState } from 'react'
import { api } from './api'
import type { Policy } from './types'
import { Page, useLoad, Waiting } from './ui'

interface Field { key: keyof Policy; label: string; help: string; unit: string }
const GROUPS: { title: string; fields: Field[] }[] = [
  { title: 'Capacity limits', fields: [
    { key: 'cpu_target_pct', label: 'CPU target', unit: '%', help: 'Choose sizes that keep peak CPU at or below this.' },
    { key: 'cpu_limit_pct', label: 'CPU limit', unit: '%', help: 'Above this, a server counts as short on capacity.' },
    { key: 'mem_target_pct', label: 'Memory target', unit: '%', help: 'Choose sizes that keep peak memory at or below this.' },
    { key: 'mem_limit_pct', label: 'Memory limit', unit: '%', help: 'Above this, a server counts as short on capacity.' },
    { key: 'ple_safe_seconds', label: 'Safe page life', unit: 'sec', help: 'SQL Server: reduce memory only if page life stays above this.' },
    { key: 'ple_limit_seconds', label: 'Page life limit', unit: 'sec', help: 'SQL Server: below this, a database is short on memory.' },
  ] },
  { title: 'Forecast', fields: [
    { key: 'lookback_days', label: 'Days to look back', unit: 'days', help: 'Use at least 35 to include month-end peaks.' },
    { key: 'horizon_days', label: 'Days to look ahead', unit: 'days', help: 'How far to project growth.' },
    { key: 'min_data_days', label: 'Days of data needed', unit: 'days', help: 'No suggestion is made with less.' },
  ] },
  { title: 'Changes', fields: [
    { key: 'min_saving_pct', label: 'Smallest saving', unit: '%', help: 'Skip reductions that save less than this.' },
    { key: 'cadence_days', label: 'Days between reviews', unit: 'days', help: 'For backtests and paper mode.' },
    { key: 'lead_days', label: 'Lead time', unit: 'days', help: 'From a decision to the change being live.' },
    { key: 'cooldown_days', label: 'Wait before reducing', unit: 'days', help: 'After any change. Adding capacity never waits.' },
    { key: 'commitment_daily_usd', label: 'Spending commitment', unit: '$/day', help: 'Savings Plan spend you owe regardless. Fleet cost cannot go below it.' },
  ] },
]

export default function SettingsPage({ version, onChange }: { version: number; onChange: () => void }) {
  const state = useLoad(api.policy, version)
  const [draft, setDraft] = useState<Record<string, string>>({})
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null)
  const policy = state.data?.policy
  const fill = (p: Policy) => setDraft(Object.fromEntries(Object.entries(p).map(([k, v]) => [k, String(v)])))
  useEffect(() => { if (policy) fill(policy) }, [policy])

  const blank = Object.values(draft).some((v) => v.trim() === '' || Number.isNaN(Number(v)))
  const changed = !!policy && Object.entries(policy).some(([k, v]) => Number(draft[k]) !== v)
  const save = async () => {
    try {
      state.set(await api.savePolicy(Object.fromEntries(Object.entries(draft).map(([k, v]) => [k, Number(v)])) as unknown as Policy))
      setMessage({ ok: true, text: 'Saved. Suggestions use the new rules now. Run the backtest again to see their effect.' })
      onChange()
    } catch (e) {
      setMessage({ ok: false, text: (e as Error).message })
    }
  }
  return (
    <Page title="Settings" intro="The rules behind every suggestion, backtest and paper trade.">
      {message && <Alert severity={message.ok ? 'success' : 'error'} onClose={() => setMessage(null)}>{message.text}</Alert>}
      <Waiting state={state}>
        {({ defaults }) => (
          <Stack spacing={2.5}>
            {GROUPS.map((g) => (
              <Paper key={g.title} sx={{ p: 2 }}>
                <Typography variant="h2" sx={{ mb: 2 }}>{g.title}</Typography>
                <Box sx={{ display: 'grid', gap: 2.5, gridTemplateColumns: { xs: '1fr', sm: '1fr 1fr', lg: '1fr 1fr 1fr' } }}>
                  {g.fields.map((f) => (
                    <TextField key={f.key} size="small" type="number" label={`${f.label} (${f.unit})`} value={draft[f.key] ?? ''}
                      onChange={(e) => setDraft({ ...draft, [f.key]: e.target.value })} helperText={`${f.help} Default: ${defaults[f.key]}.`} />
                  ))}
                </Box>
              </Paper>
            ))}
            <Stack direction="row" spacing={1.5}>
              <Button variant="contained" disabled={!changed || blank} onClick={save}>Save changes</Button>
              <Button onClick={() => fill(defaults)}>Fill in defaults</Button>
            </Stack>
          </Stack>
        )}
      </Waiting>
    </Page>
  )
}
