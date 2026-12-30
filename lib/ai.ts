import { gatewayChat, type GatewayMsg } from './gateway'
// AI gateway client. Every model call from this project goes through ai-core (LiteLLM + Jev router),
// never straight to a provider. Routing, fallback, budgets, caching and tracing live in the gateway;
// change them in ai-core (see ai-core/README.md and the hub control pane), not here.
// Enforced by design-system/scripts/source-audit.mjs ("gateway" rule).

export type Quality = 'fast' | 'balanced' | 'best'
type Msg = { role: 'user' | 'assistant'; content: string }
export interface AIResponse { text: string; provider: string; model: string }

const GATEWAY_URL = (process.env.AI_GATEWAY_URL || 'https://api.prismlane.app').replace(/\/+$/, '')
const MODEL = process.env.AI_GATEWAY_MODEL || 'core-jev' // Jev decides the tier; set a core-chat-* alias to pin one
const PROJECT = process.env.SITE_ID || process.env.VERCEL_PROJECT_NAME || 'unknown'
const TIMEOUT_MS = Number(process.env.AI_TIMEOUT_MS) || 45_000

type ChatResponse = { choices?: Array<{ message?: { content?: string } }>; model?: string }

// Delegates to lib/gateway.ts: gateway -> freellm -> Groq -> Gemini -> Cerebras, with circuit breaker.
export async function callAI(
  system: string,
  messages: Msg[],
  maxTokens = 1024,
  _quality: Quality = 'balanced',
  task?: string,
): Promise<AIResponse> {
  const r = await gatewayChat([{ role: 'system', content: system }, ...messages] as GatewayMsg[], { maxTokens, task })
  return { text: r.text, provider: r.tier, model: r.model }
}

// ── Convenience wrappers ──────────────────────────────────────────────────────
export async function aiChat(
  messages: Msg[],
  systemPrompt?: string,
  maxTokens = 700,
  quality: Quality = 'balanced',
): Promise<string> {
  const system = systemPrompt ?? 'You are a helpful AI assistant.'
  const { text } = await callAI(system, messages, maxTokens, quality)
  return text
}

// ── In-memory response cache (1h TTL) ────────────────────────────────────────
const _cache = new Map<string, { text: string; ts: number }>()
const CACHE_TTL = 60 * 60 * 1000

export async function aiCached(key: string, fn: () => Promise<string>): Promise<string> {
  const hit = _cache.get(key)
  if (hit && Date.now() - hit.ts < CACHE_TTL) return hit.text
  const text = await fn()
  _cache.set(key, { text, ts: Date.now() })
  return text
}

// ── Debug helper ──────────────────────────────────────────────────────────────
export async function getProviderStatus(): Promise<Record<string, { hasKey: boolean; models: string[] }>> {
  return { gateway: { hasKey: !!process.env.AI_GATEWAY_KEY, models: [MODEL] } }
}
