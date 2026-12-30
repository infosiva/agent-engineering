import { sanitizeUserInput } from '@/lib/guard'
import { NextRequest, NextResponse } from 'next/server'
import { aiChat } from '@/lib/ai'
import { checkRateLimit, getIp } from '@/lib/rateLimit'
import { log } from '@/lib/log'

const SYSTEM = 'You are the agent-lab assistant. Explain how this RAG agent works (plan, retrieve, synthesize, critique) and how to ask it good questions about an ingested codebase. If asked anything else, reply: "I am trained for agent-lab. For that, try Google or ChatGPT!"'

// Free chain (Groq -> Gemini -> Cerebras ...) lives in lib/ai. Never 500: always 200 with a message. 60/hr per IP.
// aiChat() returns whole text, so re-emit it as OpenAI-format SSE deltas (provider-level streaming needs a lib/ai.ts change)
function sseText(text: string) {
  const enc = new TextEncoder()
  const parts = text.match(/\S+\s*|\s+/g) || []
  return new Response(new ReadableStream({
    async start(c) {
      for (const p of parts) { c.enqueue(enc.encode(`data: ${JSON.stringify({ choices: [{ delta: { content: p } }] })}\n\n`)); await new Promise(r => setTimeout(r, 15)) }
      c.enqueue(enc.encode('data: [DONE]\n\n')); c.close()
    },
  }), { headers: { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' } })
}

// Only user and assistant turns are accepted: a caller must not be able to send its own system prompt.
function chatTurns(raw: unknown): { role: 'user' | 'assistant'; content: string }[] {
  if (!Array.isArray(raw)) return []
  return raw.flatMap((m: { role?: unknown; content?: unknown } | null) =>
    m && (m.role === 'user' || m.role === 'assistant') && typeof m.content === 'string'
      ? [{ role: m.role, content: sanitizeUserInput(m.content).text }]
      : [])
}

export async function POST(req: NextRequest) {
  const { ok } = checkRateLimit('chat:' + getIp(req), 60)
  if (!ok) return NextResponse.json({ text: 'Rate limit reached (60 per hour). Please try again later.' })
  try {
    const body: unknown = await req.json()
    const messages = chatTurns((body as { messages?: unknown } | null)?.messages)
    if (!messages.length) return NextResponse.json({ text: 'Ask me how agent-lab works.' })
    const text = await aiChat(messages.slice(-10), SYSTEM, 400, 'fast')
    log('info', 'chat_used', { turns: messages.length })
    return (req.headers.get('accept') || '').includes('text/event-stream') ? sseText(text) : NextResponse.json({ text })
  } catch (e) {
    log('error', 'chat_failed', { msg: e instanceof Error ? e.message.slice(0, 120) : 'unknown' })
    return NextResponse.json({ text: 'The assistant is busy right now. Please try again in a moment.' })
  }
}
