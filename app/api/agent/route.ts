import { NextRequest, NextResponse } from 'next/server'
import { runAgent } from '@/lib/graph'
import { checkRateLimit, getIp } from '@/lib/rateLimit'
import { log } from '@/lib/log'
import { sanitizeUserInput } from '@/lib/guard'

export const runtime = 'nodejs'

export async function POST(req: NextRequest) {
  const { ok, remaining } = checkRateLimit(getIp(req), 20)
  if (!ok) {
    return NextResponse.json({ error: 'Rate limit exceeded — 20 requests/hour' }, { status: 429 })
  }

  try {
    const body: unknown = await req.json()
    const { text: question, flagged } = sanitizeUserInput((body as { question?: unknown } | null)?.question)
    if (!question.trim()) {
      return NextResponse.json({ error: 'question required' }, { status: 400 })
    }
    // Prompt-injection guard: a question that tries to rewrite the assistant's instructions is refused, not run.
    if (flagged) {
      log('warn', 'injection_blocked', { len: question.length })
      return NextResponse.json({ error: 'That question looks like an attempt to change the assistant\'s instructions, so it was not run. Ask about the codebase instead.' }, { status: 400 })
    }

    const result = await runAgent(question)
    return NextResponse.json({ ...result, remaining })
  } catch (err) {
    log('error', 'agent_failed', { msg: err instanceof Error ? err.message.slice(0, 120) : 'unknown' })
    return NextResponse.json({ error: 'The agent could not answer right now. Please try again in a moment.' }, { status: 200 })
  }
}
