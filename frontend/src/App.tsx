import Assessment from '@mui/icons-material/AssessmentOutlined'
import Chat from '@mui/icons-material/ChatBubbleOutline'
import Dashboard from '@mui/icons-material/DashboardOutlined'
import History from '@mui/icons-material/History'
import LinkIcon from '@mui/icons-material/Link'
import ShowChart from '@mui/icons-material/ShowChart'
import Tune from '@mui/icons-material/Tune'
import { Alert, AppBar, Box, Button, Dialog, DialogActions, DialogContent, DialogTitle, Stack, Tab, Tabs, TextField, Toolbar, Typography } from '@mui/material'
import { useCallback, useEffect, useState } from 'react'
import { api, ApiError, saveToken } from './api'
import Ask from './Ask'
import Backtest from './Backtest'
import { longDay } from './format'
import Overview from './Overview'
import PaperMode from './PaperMode'
import SettingsPage from './SettingsPage'
import SourcesPage from './SourcesPage'
import Spending from './Spending'
import type { Sources } from './types'

const TABS = [
  { id: 'overview', label: 'Overview', icon: <Dashboard /> },
  { id: 'ask', label: 'Ask', icon: <Chat /> },
  { id: 'spending', label: 'Spending', icon: <ShowChart /> },
  { id: 'backtest', label: 'Backtest', icon: <History /> },
  { id: 'paper', label: 'Paper mode', icon: <Assessment /> },
  { id: 'sources', label: 'Sources', icon: <LinkIcon /> },
  { id: 'settings', label: 'Settings', icon: <Tune /> },
]
const fromHash = () => TABS.find((t) => `#${t.id}` === window.location.hash)?.id ?? 'overview'

export default function App() {
  const [tab, setTab] = useState(fromHash)
  const [version, setVersion] = useState(0)
  const [sources, setSources] = useState<Sources | null>(null)
  const [needsToken, setNeedsToken] = useState(false)
  const [error, setError] = useState('')
  const refresh = useCallback(() => setVersion((v) => v + 1), [])

  useEffect(() => {
    const update = () => setTab(fromHash())
    window.addEventListener('hashchange', update)
    return () => window.removeEventListener('hashchange', update)
  }, [])
  useEffect(() => {
    api.sources().then((s) => { setSources(s); setNeedsToken(false) }).catch((e: Error) => {
      if (e instanceof ApiError && e.status === 401) setNeedsToken(true)
      else setError(e.message)
    })
  }, [version])

  const page = { version, onChange: refresh }
  return (
    <>
      <AppBar position="static" color="inherit" elevation={0} sx={{ borderBottom: 1, borderColor: 'divider' }}>
        <Toolbar sx={{ gap: 2, flexWrap: 'wrap', maxWidth: 1280, width: '100%', mx: 'auto' }}>
          <Typography component="span" sx={{ fontWeight: 700, fontSize: '1.15rem' }}>FinSight</Typography>
          <Tabs value={tab} onChange={(_, id: string) => { window.location.hash = id }} variant="scrollable" allowScrollButtonsMobile sx={{ minWidth: 0, flex: 1 }}>
            {TABS.map((t) => <Tab key={t.id} value={t.id} label={t.label} icon={t.icon} iconPosition="start" sx={{ minHeight: 56 }} />)}
          </Tabs>
        </Toolbar>
      </AppBar>
      {sources?.mode === 'demo' && sources.day && <DemoBar day={sources.day} onChange={refresh} />}
      <Box component="main" sx={{ maxWidth: 1280, mx: 'auto', p: { xs: 2, sm: 3 } }}>
        {error && <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError('')}>{error}</Alert>}
        {needsToken ? <TokenDialog onDone={refresh} /> : sources && (
          <>
            {tab === 'overview' && <Overview version={version} />}
            {tab === 'ask' && <Ask key={version} claude={sources.claude} />}
            {tab === 'spending' && <Spending version={version} />}
            {tab === 'backtest' && <Backtest version={version} />}
            {tab === 'paper' && <PaperMode {...page} />}
            {tab === 'sources' && <SourcesPage {...page} />}
            {tab === 'settings' && <SettingsPage {...page} />}
          </>
        )}
      </Box>
    </>
  )
}

function DemoBar({ day, onChange }: { day: string; onChange: () => void }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [confirm, setConfirm] = useState(false)
  const act = async (work: () => Promise<unknown>) => {
    setBusy(true)
    setError('')
    try {
      await work()
      onChange()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <Box sx={{ bgcolor: '#e8f1fc', borderBottom: 1, borderColor: 'divider' }}>
      <Stack direction="row" flexWrap="wrap" alignItems="center" columnGap={1.5} sx={{ maxWidth: 1280, mx: 'auto', px: { xs: 2, sm: 3 }, py: 0.75 }}>
        <Typography variant="body2" sx={{ flex: 1, minWidth: 220 }}><strong>Demo with simulated data.</strong> Today is {longDay(day)}.{error && ` ${error}.`}</Typography>
        <Button size="small" disabled={busy} onClick={() => act(() => api.advance(1))}>Next day</Button>
        <Button size="small" variant="contained" disabled={busy} onClick={() => act(() => api.advance(7))}>Next week</Button>
        <Button size="small" color="inherit" disabled={busy} onClick={() => setConfirm(true)}>Reset</Button>
      </Stack>
      <Dialog open={confirm} onClose={() => setConfirm(false)}>
        <DialogTitle>Reset the demo?</DialogTitle>
        <DialogContent>This goes back to the first day and clears paper results, backtests and settings.</DialogContent>
        <DialogActions><Button onClick={() => setConfirm(false)}>Cancel</Button><Button color="error" onClick={() => { setConfirm(false); act(api.resetDemo) }}>Reset</Button></DialogActions>
      </Dialog>
    </Box>
  )
}

function TokenDialog({ onDone }: { onDone: () => void }) {
  const [token, setToken] = useState('')
  const [tried, setTried] = useState(false)
  return (
    <Dialog open>
      <form onSubmit={(e) => { e.preventDefault(); saveToken(token.trim()); setTried(true); onDone() }}>
        <DialogTitle>Enter your access token</DialogTitle>
        <DialogContent>
          <TextField autoFocus fullWidth margin="dense" type="password" label="Access token" value={token} onChange={(e) => setToken(e.target.value)}
            helperText={tried ? 'That token was not accepted. Check it and try again.' : 'Ask whoever runs FinSight for it. It is kept until you close this tab.'} error={tried} />
        </DialogContent>
        <DialogActions><Button type="submit" variant="contained" disabled={!token.trim()}>Continue</Button></DialogActions>
      </form>
    </Dialog>
  )
}
