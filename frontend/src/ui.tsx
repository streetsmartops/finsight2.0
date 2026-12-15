/** Small shared pieces. */
import ArrowDownward from '@mui/icons-material/ArrowDownward'
import ArrowUpward from '@mui/icons-material/ArrowUpward'
import CheckCircle from '@mui/icons-material/CheckCircleOutline'
import ErrorIcon from '@mui/icons-material/ErrorOutline'
import Help from '@mui/icons-material/HelpOutline'
import Savings from '@mui/icons-material/SavingsOutlined'
import Warning from '@mui/icons-material/WarningAmber'
import { Alert, Box, Button, CircularProgress, Paper, Stack, Typography } from '@mui/material'
import { useCallback, useEffect, useState, type ReactNode } from 'react'
import type { Action, Status } from './types'

export interface Loaded<T> {
  data: T | null
  error: string
  busy: boolean
  set: (data: T) => void
  reload: () => void
}

/** Load on mount and whenever `version` changes. Old data stays on screen while new data loads. */
export function useLoad<T>(load: () => Promise<T>, version: number): Loaded<T> {
  const [data, setData] = useState<T | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(true)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    let current = true
    setBusy(true)
    load()
      .then((value) => current && (setData(value), setError('')))
      .catch((e: Error) => current && setError(e.message))
      .finally(() => current && setBusy(false))
    return () => {
      current = false
    }
  }, [load, version, attempt])
  return { data, error, busy, set: setData, reload: useCallback(() => setAttempt((n) => n + 1), []) }
}

export function Page({ title, intro, actions, children }: { title: string; intro: string; actions?: ReactNode; children: ReactNode }) {
  return (
    <Stack spacing={2.5}>
      <Stack direction="row" flexWrap="wrap" gap={2} justifyContent="space-between" alignItems="flex-start">
        <Box>
          <Typography variant="h1">{title}</Typography>
          <Typography color="text.secondary" sx={{ mt: 0.5, maxWidth: 720 }}>{intro}</Typography>
        </Box>
        {actions}
      </Stack>
      {children}
    </Stack>
  )
}

export function Waiting<T>({ state, children }: { state: Loaded<T>; children: (data: NonNullable<T>) => ReactNode }) {
  return (
    <>
      {state.error && (
        <Alert severity="error" action={<Button color="inherit" onClick={state.reload}>Try again</Button>}>{state.error}</Alert>
      )}
      {state.data ? (
        <Box sx={{ opacity: state.busy ? 0.6 : 1, transition: 'opacity 150ms' }}>{children(state.data)}</Box>
      ) : (
        !state.error && <CircularProgress aria-label="Loading" sx={{ alignSelf: 'center', my: 8 }} />
      )}
    </>
  )
}

export function Tiles({ children }: { children: ReactNode }) {
  return (
    <Box sx={{ display: 'grid', gap: 2, gridTemplateColumns: { xs: '1fr 1fr', md: 'repeat(4, 1fr)' } }}>{children}</Box>
  )
}

export function Tile({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <Paper sx={{ p: 2 }}>
      <Typography variant="body2" color="text.secondary">{label}</Typography>
      <Typography sx={{ fontSize: { xs: '1.35rem', sm: '1.7rem' }, fontWeight: 650, lineHeight: 1.3 }}>{value}</Typography>
      {note && <Typography variant="body2" color="text.secondary">{note}</Typography>}
    </Paper>
  )
}

const STATUS: Record<Status, { label: string; colour: string; icon: ReactNode }> = {
  short: { label: 'Short on capacity', colour: '#b92c2d', icon: <ErrorIcon fontSize="small" /> },
  at_risk: { label: 'Running out', colour: '#8f5600', icon: <Warning fontSize="small" /> },
  oversized: { label: 'Larger than needed', colour: '#1b64be', icon: <Savings fontSize="small" /> },
  right_sized: { label: 'Right size', colour: '#006c10', icon: <CheckCircle fontSize="small" /> },
  unknown: { label: 'Not enough data', colour: '#666666', icon: <Help fontSize="small" /> },
}

export function StatusLabel({ status }: { status: Status }) {
  const { label, colour, icon } = STATUS[status]
  return (
    <Stack direction="row" spacing={0.75} alignItems="center" sx={{ whiteSpace: 'nowrap' }}>
      <Box sx={{ color: colour, display: 'flex' }}>{icon}</Box>
      <span>{label}</span>
    </Stack>
  )
}

export function Change({ action, from, to }: { action: Action; from: string; to: string }) {
  const Icon = action === 'add' ? ArrowUpward : ArrowDownward
  return (
    <Stack direction="row" spacing={0.75} alignItems="center" sx={{ whiteSpace: 'nowrap' }}>
      <Icon fontSize="inherit" titleAccess={action === 'add' ? 'Larger' : 'Smaller'} sx={{ color: 'text.secondary' }} />
      <span>{from} → {to}</span>
    </Stack>
  )
}

/** Expected peak as a share of this size, with a mark at the limit. */
export function Meter({ value, limit }: { value: number | null; limit: number }) {
  if (value === null) return <>–</>
  const colour = value > limit ? '#dc3c3d' : '#257de0'
  return (
    <Stack direction="row" spacing={1} alignItems="center">
      <Box aria-hidden sx={{ position: 'relative', width: 72, height: 8, borderRadius: 4, bgcolor: value > limit ? '#f8d9d9' : '#cce3fd' }}>
        <Box sx={{ width: `${Math.min(value, 100)}%`, height: '100%', borderRadius: 4, bgcolor: colour }} />
        <Box sx={{ position: 'absolute', left: `${limit}%`, top: -2, width: '1.5px', height: 12, bgcolor: 'text.secondary' }} />
      </Box>
      <Box component="span" sx={{ fontVariantNumeric: 'tabular-nums', minWidth: 38 }}>{Math.round(value)}%</Box>
    </Stack>
  )
}
