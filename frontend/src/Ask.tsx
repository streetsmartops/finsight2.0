import { Alert, Box, Button, Chip, CircularProgress, Link, Paper, Stack, TextField, Typography } from '@mui/material'
import { useState, type ReactNode } from 'react'
import { api } from './api'
import type { Answer } from './types'
import { Page } from './ui'

const EXAMPLES = ['Will we run out of capacity next quarter?', 'Why did our bill go up?', 'Where are we wasting money?', 'What will we spend next month?', 'Which service costs the most?']

export default function Ask({ claude }: { claude: boolean }) {
  const [question, setQuestion] = useState('')
  const [answers, setAnswers] = useState<Answer[]>([])
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const ask = async (text: string) => {
    setBusy(true)
    setError('')
    try {
      const answer = await api.ask(text)
      setAnswers((earlier) => [answer, ...earlier])
      setQuestion('')
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <Page title="Ask" intro={`Ask about cost and capacity in plain English. Every number comes from the other pages, and each answer shows its facts. ${claude ? 'Claude words the answers, so your question and the facts are sent to Anthropic.' : 'Answers are put together on this server. Nothing is sent elsewhere.'}`}>
      <Paper sx={{ p: 2 }}>
        <form onSubmit={(e) => { e.preventDefault(); if (question.trim()) ask(question.trim()) }}>
          <Stack direction="row" spacing={1.5}>
            <TextField fullWidth size="small" label="Your question" value={question} onChange={(e) => setQuestion(e.target.value)} inputProps={{ maxLength: 500 }} />
            <Button type="submit" variant="contained" disabled={busy || !question.trim()}>Ask</Button>
          </Stack>
        </form>
        <Stack direction="row" flexWrap="wrap" gap={1} sx={{ mt: 1.5 }}>
          {EXAMPLES.map((text) => <Chip key={text} label={text} variant="outlined" disabled={busy} onClick={() => ask(text)} />)}
        </Stack>
      </Paper>
      {error && <Alert severity="error">{error}</Alert>}
      {busy && <CircularProgress aria-label="Finding an answer" size={28} />}
      <Stack spacing={2.5} aria-live="polite">
        {answers.map((a, i) => <AnswerCard key={answers.length - i} answer={a} id={answers.length - i} />)}
      </Stack>
    </Page>
  )
}

/** Turns [FACT-012] into a small numbered link to the fact below. */
function cited(answer: Answer, id: number): ReactNode[] {
  return answer.answer.split(/\[((?:FACT-\d+(?:,\s*)?)+)\]/).flatMap((part, i): ReactNode[] => i % 2 === 0 ? [part]
    : part.split(/,\s*/).filter(Boolean).map((fact) => {
      const n = answer.citations.indexOf(fact) + 1
      return <Link key={`${i}-${fact}`} component="button" aria-label={`Fact ${n}`} sx={{ verticalAlign: 'super', fontSize: '0.75em', mr: 0.5 }}
        onClick={() => document.getElementById(`fact-${id}-${fact}`)?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })}>{n}</Link>
    }))
}

function AnswerCard({ answer, id }: { answer: Answer; id: number }) {
  const facts = answer.citations.map((c) => answer.evidence.find((e) => e.id === c)).filter((e) => e !== undefined)
  return (
    <Paper component="article" sx={{ p: 2 }}>
      <Typography variant="h2">{answer.question}</Typography>
      <Typography sx={{ my: 1.5, maxWidth: 820, lineHeight: 1.6, whiteSpace: 'pre-line' }}>{cited(answer, id)}</Typography>
      {/* Without Claude the answer is the facts themselves, so only their source is worth adding. */}
      {facts.length > 0 && (
        <Box component="ol" sx={{ m: 0, pl: 2.5, color: 'text.secondary', fontSize: '0.875rem' }}>
          {facts.map((f) => (
            <li key={f.id} id={`fact-${id}-${f.id}`}>
              <Link href={`#${PAGES[f.source] ?? 'overview'}`}>{f.source}</Link>{answer.used_llm && `: ${f.text}`}
            </li>
          ))}
        </Box>
      )}
    </Paper>
  )
}

const PAGES: Record<string, string> = { Overview: 'overview', Spending: 'spending', Backtest: 'backtest', 'Paper mode': 'paper' }
