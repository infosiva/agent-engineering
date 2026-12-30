// Drop-in AI gateway client. Copy to <project>/lib/gateway.ts. See docs/ai-gateway.md.
// Tier order: ai-core gateway (LiteLLM + Jev) -> freellmapi -> Groq -> Gemini -> OpenRouter -> Mistral -> Cerebras. First tier that answers wins.
// Env (all optional, a tier with no key is skipped): AI_GATEWAY_KEY, AI_GATEWAY_URL, AI_GATEWAY_MODEL, SITE_ID,
//   FREELLM_API_KEY + FREELLM_API_URL, GROQ_API_KEY, GEMINI_API_KEY, OPENROUTER_API_KEY, MISTRAL_API_KEY, CEREBRAS_API_KEY.
// A tier that fails (429, 5xx, timeout) is skipped for 60s so a dead tier never slows every request.

export type GatewayMsg = { role: 'system' | 'user' | 'assistant'; content: string }
export interface GatewayResult { text: string; model: string; tier: string }
export interface GatewayOpts { maxTokens?: number; temperature?: number; task?: string; json?: boolean; timeoutMs?: number }

const URL_BASE = (process.env.AI_GATEWAY_URL || 'https://api.prismlane.app').replace(/\/+$/, '')
const MODEL = process.env.AI_GATEWAY_MODEL || 'core-jev'
const PROJECT = process.env.SITE_ID || process.env.VERCEL_PROJECT_NAME || 'unknown'
const COOLDOWN_MS = 60_000
const TIER_TIMEOUT_MS = 8_000

type Chat = { choices?: Array<{ message?: { content?: string } }>; model?: string }
interface Tier { name: string; url: string; key?: string; models: string[]; headers?: Record<string, string>; extra?: Record<string, unknown> }

const cooldown = new Map<string, number>()
const cache = new Map<string, { at: number; r: GatewayResult }>()
const CACHE_MS = 5 * 60_000

function tiers(): Tier[] {
  const e = process.env
  const list: Tier[] = [
    { name: 'gateway', url: `${URL_BASE}/v1/chat/completions`, key: e.AI_GATEWAY_KEY, models: [MODEL], headers: { 'x-project': PROJECT },
      extra: { user: PROJECT, metadata: { project: PROJECT, tags: [`project:${PROJECT}`] } } },
    { name: 'freellm', url: `${(e.FREELLM_API_URL || '').replace(/\/+$/, '')}/v1/chat/completions`, key: e.FREELLM_API_URL ? e.FREELLM_API_KEY : undefined, models: ['auto'] },
    { name: 'groq', url: 'https://api.groq.com/openai/v1/chat/completions', key: e.GROQ_API_KEY, models: ['openai/gpt-oss-20b', 'openai/gpt-oss-120b', 'qwen/qwen3.8-27b'] },
    { name: 'gemini', url: 'https://generativelanguage.googleapis.com/v1beta/openai/chat/completions', key: e.GEMINI_API_KEY, models: ['gemini-2.5-flash', 'gemini-2.5-flash-lite'] },
    { name: 'openrouter', url: 'https://openrouter.ai/api/v1/chat/completions', key: e.OPENROUTER_API_KEY, models: ['google/gemma-4-31b-it:free', 'nvidia/nemotron-3-super-120b-a12b:free', 'minimax/minimax-m3.1-flash:free'] },
    { name: 'mistral', url: 'https://api.mistral.ai/v1/chat/completions', key: e.MISTRAL_API_KEY, models: ['mistral-small-latest', 'ministral-8b-latest'] },
    { name: 'cerebras', url: 'https://api.cerebras.ai/v1/chat/completions', key: e.CEREBRAS_API_KEY, models: ['llama-3.3-70b'] },
  ]
  return list.filter(t => t.key)
}

/** Returns the completion (with the tier that served it), or throws. Callers must catch and return a non-AI fallback, never a 500. */
export async function gatewayChat(messages: GatewayMsg[], opts: GatewayOpts = {}): Promise<GatewayResult> {
  const ck = JSON.stringify([messages, opts.maxTokens, opts.json])
  const hit = cache.get(ck)
  if (hit && Date.now() - hit.at < CACHE_MS) return hit.r

  const errs: string[] = []
  for (const t of tiers()) {
    if ((cooldown.get(t.name) ?? 0) > Date.now()) { errs.push(`${t.name}: cooling down`); continue }
    for (const model of t.models) {
      try {
        const res = await fetch(t.url, {
          method: 'POST',
          headers: { 'content-type': 'application/json', authorization: `Bearer ${t.key}`, ...t.headers },
          body: JSON.stringify({
            model, messages, max_tokens: opts.maxTokens ?? 1024,
            ...(opts.temperature !== undefined ? { temperature: opts.temperature } : {}),
            ...(opts.json ? { response_format: { type: 'json_object' } } : {}),
            ...t.extra,
          }),
          signal: AbortSignal.timeout(Math.min(opts.timeoutMs ?? TIER_TIMEOUT_MS, 15_000)),
        })
        if (res.ok) {
          const d = (await res.json()) as Chat
          const text = d.choices?.[0]?.message?.content?.trim() ?? ''
          if (text) {
            const r = { text, model: d.model ?? model, tier: t.name }
            if (cache.size > 200) cache.clear()
            cache.set(ck, { at: Date.now(), r })
            return r
          }
          errs.push(`${t.name}: empty`)
        } else {
          errs.push(`${t.name}: ${res.status}`)
          if (res.status === 429 || res.status >= 500 || res.status === 401 || res.status === 403) { cooldown.set(t.name, Date.now() + COOLDOWN_MS); break }
        }
      } catch (e) {
        errs.push(`${t.name}: ${(e as Error).message?.slice(0, 40) ?? 'network'}`)
        cooldown.set(t.name, Date.now() + COOLDOWN_MS)
        break
      }
    }
  }
  throw new Error(`AI unavailable: ${errs.join('; ') || 'no AI keys configured'}`)
}

/** Convenience: system + user prompt in, text out. */
export async function gatewayAsk(system: string, user: string, opts: GatewayOpts = {}): Promise<string> {
  return (await gatewayChat([{ role: 'system', content: system }, { role: 'user', content: user }], opts)).text
}
