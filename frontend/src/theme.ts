import { createTheme } from '@mui/material/styles'
import type { StrategyKey } from './types'

export const INK = { primary: '#191919', secondary: '#666666', grid: '#e7e7e7', axis: '#c2c2c2' }

/** Each series keeps its colour on every chart. What really ran is always the neutral one. */
export const SERIES: Record<StrategyKey, string> = {
  actual: '#8a8a8a',
  fused: '#257de0',
  cost_only: '#f47230',
  capacity_only: '#00b894',
}

export const theme = createTheme({
  palette: {
    primary: { main: '#1b64be' },
    background: { default: '#f7f8fa', paper: '#ffffff' },
    text: { primary: INK.primary, secondary: INK.secondary },
    success: { main: '#006c10' },
    warning: { main: '#8f5600' },
    error: { main: '#b92c2d' },
    divider: INK.grid,
  },
  shape: { borderRadius: 8 },
  typography: {
    fontFamily: 'system-ui, -apple-system, "Segoe UI", sans-serif',
    h1: { fontSize: '1.5rem', fontWeight: 650 },
    h2: { fontSize: '1.05rem', fontWeight: 650 },
    button: { textTransform: 'none', fontWeight: 600 },
  },
  components: {
    MuiPaper: { defaultProps: { variant: 'outlined' } },
    MuiButton: { defaultProps: { disableElevation: true } },
    MuiTableCell: { styleOverrides: { head: { fontWeight: 600, color: INK.secondary, whiteSpace: 'nowrap' }, root: { borderColor: INK.grid } } },
  },
})
