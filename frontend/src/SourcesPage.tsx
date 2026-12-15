import CheckCircle from '@mui/icons-material/CheckCircleOutline'
import ErrorIcon from '@mui/icons-material/ErrorOutline'
import LinkOff from '@mui/icons-material/LinkOff'
import { Alert, Box, Button, Paper, Stack, Typography } from '@mui/material'
import { useRef, useState } from 'react'
import { api } from './api'
import { count, longDay } from './format'
import type { Sources } from './types'
import { Page, Tile, Tiles, useLoad, Waiting } from './ui'

const APPS = {
  cost: { title: 'Cost management app', detail: 'Daily cost of each server, with your markup and Savings Plan fees.' },
  capacity: { title: 'Capacity management app', detail: 'Servers, CPU, memory, database pressure and active users.' },
} as const

export default function SourcesPage({ version, onChange }: { version: number; onChange: () => void }) {
  const state = useLoad(api.sources, version)
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null)
  const [busy, setBusy] = useState(false)
  const file = useRef<HTMLInputElement>(null)

  const act = async (work: () => Promise<string>) => {
    setBusy(true)
    setMessage(null)
    try {
      setMessage({ ok: true, text: await work() })
      onChange()
    } catch (e) {
      setMessage({ ok: false, text: (e as Error).message })
    } finally {
      setBusy(false)
    }
  }
  const upload = (chosen: File | undefined) => chosen && act(async () => {
    const r = await api.importCsv(chosen)
    const unknown = r.unknown_types.length ? ` These sizes are not in the catalog, so they get no suggestions: ${r.unknown_types.join(', ')}.` : ''
    return `Imported ${count(r.rows, 'row')} for ${count(r.servers, 'server')}.${unknown}`
  })
  return (
    <Page title="Sources" intro="FinSight reads both apps at the same time and joins them by EC2 instance ID. It only reads; it never writes to either one."
      actions={<Button variant="contained" disabled={busy} onClick={() => act(async () => { await api.sync(); return 'Sync finished. The result for each app is below.' })}>{busy ? 'Working…' : 'Sync now'}</Button>}>
      {message && <Alert severity={message.ok ? 'success' : 'error'} onClose={() => setMessage(null)}>{message.text}</Alert>}
      <Waiting state={state}>
        {(data) => (
          <Stack spacing={2.5}>
            <Box sx={{ display: 'grid', gap: 2, gridTemplateColumns: { xs: '1fr', md: '1fr 1fr' } }}>
              <AppCard app="cost" data={data} /><AppCard app="capacity" data={data} />
            </Box>
            <Tiles>
              <Tile label="Matched in both" value={count(data.match.both, 'server')} note={data.day ? longDay(data.day) : undefined} />
              <Tile label="Cost only" value={count(data.match.cost_only, 'server')} note="no usage, so no suggestions" />
              <Tile label="Usage only" value={count(data.match.capacity_only, 'server')} note="no cost yet" />
              <Tile label="Memory not reported" value={count(data.match.memory_unknown, 'server')} note="memory is never reduced" />
            </Tiles>
            {data.mode === 'live' && (
              <Paper sx={{ p: 2 }}>
                <Typography variant="h2">Import history</Typography>
                <Typography color="text.secondary" sx={{ my: 1 }}>The capacity app keeps only recent usage. Import a CSV file to backtest without waiting. The configuration guide lists the columns.</Typography>
                <input ref={file} type="file" accept=".csv,text/csv" hidden onChange={(e) => { upload(e.target.files?.[0]); e.target.value = '' }} />
                <Button variant="outlined" disabled={busy} onClick={() => file.current?.click()}>Choose CSV file</Button>
              </Paper>
            )}
          </Stack>
        )}
      </Waiting>
    </Page>
  )
}

function AppCard({ app, data }: { app: 'cost' | 'capacity'; data: Sources }) {
  const run = data.latest[app]
  const linked = data.linked[app]
  const [Icon, colour, text] = !linked
    ? [LinkOff, 'text.secondary', 'Not linked. See the configuration guide.'] as const
    : !run ? [LinkOff, 'text.secondary', 'Linked. Not synced yet.'] as const
    : run.ok ? [CheckCircle, 'success.main', `${count(run.servers, 'server')} read for ${longDay(run.day)}`] as const
    : [ErrorIcon, 'error.main', run.message] as const
  return (
    <Paper sx={{ p: 2 }}>
      <Typography variant="h2">{APPS[app].title}{data.mode === 'demo' && ' (simulated)'}</Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 1.5 }}>{APPS[app].detail}</Typography>
      <Stack direction="row" spacing={1} alignItems="center"><Icon fontSize="small" sx={{ color: colour }} /><span>{text}</span></Stack>
    </Paper>
  )
}
