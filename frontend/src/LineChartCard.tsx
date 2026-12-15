import { Box, Button, Paper, Stack, Table, TableBody, TableCell, TableContainer, TableHead, TableRow, Typography } from '@mui/material'
import { useState } from 'react'
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { shortDay } from './format'
import { INK } from './theme'

export interface Series {
  key: string
  label: string
  colour: string
}

/** A series can leave out days it has no value for. */
type Point = { day: string } & Record<string, number | string | undefined>

interface Props {
  title: string
  subtitle: string
  data: Point[]
  series: Series[]
  format: (value: number) => string
}

const compact = (v: number) => new Intl.NumberFormat('en-US', { notation: v >= 10000 ? 'compact' : 'standard' }).format(v)

function Key({ colour }: { colour: string }) {
  return <Box component="span" aria-hidden sx={{ display: 'inline-block', width: 16, height: 3, borderRadius: 2, bgcolor: colour, mr: 1, verticalAlign: 'middle' }} />
}

export default function LineChartCard({ title, subtitle, data, series, format }: Props) {
  const [asTable, setAsTable] = useState(false)
  return (
    <Paper sx={{ p: 2 }}>
      <Stack direction="row" justifyContent="space-between" alignItems="flex-start" gap={2}>
        <Box>
          <Typography variant="h2">{title}</Typography>
          <Typography variant="body2" color="text.secondary">{subtitle}</Typography>
        </Box>
        <Button size="small" onClick={() => setAsTable(!asTable)} sx={{ whiteSpace: 'nowrap' }}>{asTable ? 'Show chart' : 'Show table'}</Button>
      </Stack>
      <Stack direction="row" flexWrap="wrap" columnGap={2.5} sx={{ my: 1.5 }}>
        {series.map((s) => <Typography key={s.key} variant="body2"><Key colour={s.colour} />{s.label}</Typography>)}
      </Stack>
      {asTable ? (
        <TableContainer sx={{ maxHeight: 300 }}>
          <Table size="small" stickyHeader>
            <TableHead><TableRow><TableCell>Day</TableCell>{series.map((s) => <TableCell key={s.key} align="right">{s.label}</TableCell>)}</TableRow></TableHead>
            <TableBody>
              {data.map((row) => (
                <TableRow key={row.day}>
                  <TableCell>{shortDay(row.day)}</TableCell>
                  {series.map((s) => <TableCell key={s.key} align="right" sx={{ fontVariantNumeric: 'tabular-nums' }}>{row[s.key] === undefined ? '–' : format(Number(row[s.key]))}</TableCell>)}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </TableContainer>
      ) : (
        <Box role="img" aria-label={`${title}. ${subtitle}. Select Show table for the values.`}>
          <ResponsiveContainer width="100%" height={300}>
            <LineChart data={data} margin={{ top: 8, right: 16, bottom: 0, left: 0 }}>
              <CartesianGrid vertical={false} stroke={INK.grid} />
              <XAxis dataKey="day" tickFormatter={shortDay} tick={{ fill: INK.secondary, fontSize: 12 }} stroke={INK.axis} tickLine={false} minTickGap={48} />
              <YAxis tickFormatter={compact} tick={{ fill: INK.secondary, fontSize: 12 }} axisLine={false} tickLine={false} width={52} />
              <Tooltip
                cursor={{ stroke: INK.axis }}
                content={({ active, payload, label }) => active && payload?.length ? (
                  <Paper sx={{ p: 1.25 }}>
                    <Typography variant="body2" color="text.secondary">{shortDay(String(label))}</Typography>
                    {series.map((s) => {
                      const value = payload.find((p) => p.dataKey === s.key)?.value
                      if (value === undefined) return null
                      return <Typography key={s.key} variant="body2"><Key colour={s.colour} /><strong>{format(Number(value))}</strong> {s.label}</Typography>
                    })}
                  </Paper>
                ) : null}
              />
              {series.map((s) => (
                <Line key={s.key} dataKey={s.key} stroke={s.colour} strokeWidth={2} dot={data.length === 1} isAnimationActive={false}
                  strokeLinecap="round" strokeLinejoin="round" activeDot={{ r: 5, stroke: '#fff', strokeWidth: 2 }} />
              ))}
            </LineChart>
          </ResponsiveContainer>
        </Box>
      )}
    </Paper>
  )
}
