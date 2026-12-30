const $ = id => document.getElementById(id)
const app = $('app'), stageEl = $('stage'), calm = matchMedia('(prefers-reduced-motion:reduce)')
const MOOD = { alert: 'Wide awake', unproven: 'Watching', slipping: 'Drifting off' }
const LID = { alert: 72, unproven: 96, slipping: 172, closed: 184 }
const FACES = ['#ffc84f', '#8fd3c1', '#f5a58c', '#a9c7f0', '#d9cf8a', '#c9b6e8']
const HOLD = 650
let token = '', view = null, shown = null, test = null, busy = false, seen = new Set(), ticks = 0, since = 0, mood = 'closed', want = null

const el = (tag, cls, ...kids) => { const n = document.createElement(tag); if (cls) n.className = cls; n.append(...kids.filter(k => k != null)); return n }
const svg = (tag, attrs) => { const n = document.createElementNS('http://www.w3.org/2000/svg', tag); for (const k in attrs) n.setAttribute(k, attrs[k]); return n }
const words = s => { const w = s.replaceAll('_', ' ').trim() || 'unnamed'; return w[0].toUpperCase() + w.slice(1) }
const nameKey = a => ['business', 'customer', 'payee'].find(k => a.args[k])
const nameOf = a => { const k = nameKey(a); return k ? String(a.args[k]) : words(a.tool) }
const hash = s => [...s].reduce((n, c) => Math.imul(n ^ c.charCodeAt(0), 16777619) >>> 0, 2166136261)
const face = (name, big) => { const f = el('span', 'face' + (big ? ' big' : ''), name.split(/\s+/).slice(0, 2).map(w => w[0]).join('').toUpperCase()); f.style.background = FACES[(hash(name) >>> 8) % FACES.length]; f.setAttribute('aria-hidden', 'true'); return f }
const ago = t => { const m = Math.floor((Date.now() / 1000 - t) / 60); return m < 2 ? '' : m < 60 ? `, ${m} min` : `, ${Math.floor(m / 60)} h` }
const post = (path, body) => fetch(path, { method: 'POST', headers: { authorization: 'Bearer ' + token, 'content-type': 'application/json' }, body: JSON.stringify(body ?? {}) })
  .then(async r => { const j = await r.json(); if (!r.ok) throw Error(j.detail); return j })
let noteTimer
function note(text) { $('note').textContent = text; $('note').classList.add('show'); clearTimeout(noteTimer); noteTimer = setTimeout(() => $('note').classList.remove('show'), 3200) }

/* The eye: lids follow attention, gaze follows the pointer, the ring is the last 12 tests */
const DIR = Array.from({ length: 12 }, (_, i) => (i / 12) * 2 * Math.PI - Math.PI / 2)
const arc = i => { const a = DIR[i] - .17, b = DIR[i] + .17, p = t => `${(160 + 134 * Math.cos(t)).toFixed(1)} ${(160 + 134 * Math.sin(t)).toFixed(1)}`; return `M${p(a)}A134 134 0 0 1 ${p(b)}` }
$('ticks').append(...DIR.map((_, i) => svg('path', { d: arc(i), class: 'tick' })))
function lids(cover) { $('lidUp').style.transform = `translateY(${cover}px)`; $('lidLow').style.transform = `translateY(${cover === LID.closed ? -150 : cover > 150 ? -78 : -44}px)` }
function setMood(m) { mood = m; app.dataset.mood = m; lids(LID[m]); $('pupil').setAttribute('r', m === 'slipping' ? 24 : m === 'alert' ? 36 : 31) }
function blink() { if (mood !== 'closed' && !calm.matches && !document.hidden) { $('eye').classList.add('blink'); lids(LID.closed); setTimeout(() => { lids(LID[mood]); setTimeout(() => $('eye').classList.remove('blink'), 120) }, 130) } setTimeout(blink, mood === 'slipping' ? 2200 : 3500 + Math.random() * 4000) }
addEventListener('pointermove', e => {
  if (calm.matches) return
  const r = $('eye').getBoundingClientRect(), x = e.clientX - r.left - r.width / 2, y = e.clientY - r.top - r.height / 2, d = Math.hypot(x, y) || 1, k = Math.min(26, d / 12)
  $('look').style.transform = `translate(${x / d * k}px,${y / d * k}px)`
}, { passive: true })

/* Rings spreading from the eye: even when alert, broken up when attention slips */
const cv = $('rings'), cx = cv.getContext('2d')
let wob = 0, last = 0
function rings(t) {
  if (!calm.matches) requestAnimationFrame(rings)
  if (document.hidden || t - last < 40) return
  last = t
  const dpr = Math.min(devicePixelRatio, 2), w = innerWidth, h = innerHeight
  if (cv.width !== Math.round(w * dpr) || cv.height !== Math.round(h * dpr)) { cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr) }
  cx.setTransform(dpr, 0, 0, dpr, 0, 0); cx.clearRect(0, 0, w, h)
  const r = $('eye').getBoundingClientRect(), ox = r.left + r.width / 2, oy = r.top + r.height / 2, far = Math.hypot(Math.max(ox, w - ox), Math.max(oy, h - oy)), gap = 74
  wob += ((mood === 'slipping' ? 13 : 0) - wob) * .04
  cx.strokeStyle = getComputedStyle(document.documentElement).getPropertyValue('--lid'); cx.lineWidth = 1.5
  for (let q = r.width * .5 + (calm.matches ? 0 : t / 130 % gap); q < far; q += gap) {
    cx.globalAlpha = Math.max(0, (app.dataset.view === 'login' || app.dataset.view === 'clear' ? .8 : .5) * (1 - q / far)); cx.beginPath()
    for (let i = 0; i <= 120; i++) { const a = i / 120 * 2 * Math.PI, z = q + wob * Math.sin(a * 5 + t / 900 + q) * Math.sin(a * 3 - t / 1400); cx.lineTo(ox + z * Math.cos(a), oy + z * Math.sin(a)) }
    cx.stroke()
  }
}

/* Reading time: one dot per decision, and a live one that climbs while you read */
const top_ = () => Math.max(20, view.fast_seconds * 5)
const yOf = s => 108 - Math.min(1, Math.sqrt(s / top_())) * 98
function pace() {
  const s = $('pace').firstElementChild, p = view.pace, fy = yOf(view.fast_seconds)
  s.replaceChildren(svg('line', { x1: 0, x2: 300, y1: fy, y2: fy, class: 'floor' }), ...p.map((d, i) => { const y = Math.min(yOf(d.seconds), 104); return svg('rect', { x: 283 - (p.length - i) * 11.6, y, width: 7, height: 112 - y, rx: 3.5, class: 'bar ' + (d.test ? (d.approved ? 'bad' : 'ok') : '') }) }))
  s.append(svg('rect', { x: 284, y: 104, width: 11, height: 8, rx: 5, class: 'bar now', id: 'now' }))
  $('pace').lastElementChild.textContent = `Seconds spent reading. Red line: ${view.fast_seconds}s, too fast`
}
setInterval(() => { const n = $('now'); if (n && since) { const y = Math.min(yOf((Date.now() - since) / 1000), 104); n.setAttribute('y', y); n.setAttribute('height', 112 - y) } }, 100)

function mailParts(a, wrong) {
  const show = v => { v = String(v); const i = wrong ? v.indexOf(wrong) : -1; return i < 0 ? [v] : [v.slice(0, i), el('mark', '', wrong), ...show(v.slice(i + wrong.length))] }
  const b = el('div', 'body'); b.tabIndex = 0
  if (a.args.message) {
    b.append(el('h1', '', ...show(a.args.subject || words(a.tool))), el('pre', '', ...show(a.args.message)))
    const rest = Object.entries(a.args).filter(([k]) => !['to', 'subject', 'message', nameKey(a)].includes(k)) // approval covers these too, so they must be seen
    if (rest.length) { const x = el('dl', 'extra'); for (const [k, v] of rest) x.append(el('dt', '', words(k)), el('dd', '', ...show(typeof v === 'object' ? JSON.stringify(v) : v))); b.append(x) }
    const [user, ...host] = String(a.args.to || '').split('@')
    const to = wrong && String(a.args.to).includes(wrong) ? show(a.args.to) : host.length ? [user + '@', el('wbr'), host.join('@')] : [user]
    return [el('div', 'top', face(nameOf(a), true), el('div', '', el('b', '', nameOf(a)), el('span', 'soft', ...to)), el('p', 'soft why', words(a.reason || a.tool), el('br'), a.agent)), b]
  }
  const dl = el('dl'); for (const [k, v] of Object.entries(a.args)) dl.append(el('dt', '', words(k)), el('dd', '', ...show(typeof v === 'object' ? JSON.stringify(v) : v)))
  b.append(el('h1', '', a.reason || words(a.tool)), dl)
  return [el('div', 'top', face(nameOf(a), true), el('div', '', el('b', '', words(a.tool)), el('span', 'soft', a.agent))), b]
}

function card(a) {
  const c = el('article', 'mail in'), [head, body] = mailParts(a)
  const deny = el('button', 'act deny', el('span', '', 'Deny'), el('kbd', '', 'D')), yes = el('button', 'act yes', el('i'), el('span', '', 'Hold to approve'), el('kbd', '', 'A'))
  deny.onclick = () => decide(a, false, c)
  c.append(head, body, el('div', 'acts', deny, yes))
  const fill = yes.firstChild, label = yes.children[1]; let run = null, read = false
  // Approve stays locked until the whole request has been on screen
  const check = () => { if (!read && body.scrollTop + body.clientHeight >= body.scrollHeight - 12) read = true; label.textContent = read ? 'Hold to approve' : 'Read to the end' }
  body.onscroll = check; c.check = check
  c.press = () => {
    if (busy || run) return
    if (!read) { body.scrollBy({ top: body.clientHeight * .8, behavior: calm.matches ? 'auto' : 'smooth' }); return }
    yes.classList.add('held'); run = fill.animate([{ transform: 'scaleX(0)' }, { transform: 'scaleX(1)' }], { duration: HOLD, fill: 'forwards', easing: 'linear' })
    run.onfinish = () => { run = null; decide(a, true, c) }
  }
  c.release = () => { if (!run) return; run.onfinish = null; run.cancel(); run = null; yes.classList.remove('held') }
  c.reset = () => { fill.getAnimations().forEach(x => x.cancel()); yes.classList.remove('held') }
  yes.onpointerdown = e => { if (e.button === 0) { yes.setPointerCapture(e.pointerId); c.press() } }
  yes.onpointerup = yes.onpointercancel = c.release
  yes.oncontextmenu = e => e.preventDefault()
  let keyAt = 0 // some browsers still fire a click after a cancelled key press
  const isKey = e => e.key === ' ' || e.key === 'Enter'
  yes.onkeydown = e => { if (isKey(e)) { e.preventDefault(); keyAt = Date.now(); if (!e.repeat) c.press() } }
  yes.onkeyup = e => { if (isKey(e)) { e.preventDefault(); keyAt = Date.now() } c.release() }
  yes.onblur = c.release
  yes.onclick = e => { if (e.detail === 0 && read && !busy && Date.now() - keyAt > 600) decide(a, true, c) } // screen readers send a click, not a hold
  swipe(c, a)
  c.deny = () => decide(a, false, c)
  return c
}

function swipe(c, a) {
  let x0 = null, y0 = 0, dx = 0 // left denies. Approving always takes the hold, never a swipe
  c.addEventListener('pointerdown', e => { if (e.pointerType === 'touch' && !e.target.closest('button')) { x0 = e.clientX; y0 = e.clientY; dx = 0 } })
  c.addEventListener('pointermove', e => { if (x0 === null) return; dx = e.clientX - x0; if (Math.abs(dx) > 12 && Math.abs(dx) > Math.abs(e.clientY - y0)) c.style.transform = `translateX(${dx}px) rotate(${dx / 40}deg)` })
  const end = go => { if (x0 === null) return; x0 = null; if (go && dx < -110) return decide(a, false, c); if (go && dx > 110) note('Hold the button to approve'); c.style.transform = '' }
  c.addEventListener('pointerup', () => end(true)); c.addEventListener('pointercancel', () => end(false))
}

async function decide(a, approve, c) {
  if (busy) return
  busy = true
  let r
  try { r = await post(`/v1/actions/${a.id}/decision`, { approve, args_hash: a.args_hash }) } catch (e) { note(e.message); c.style.transform = ''; c.reset(); busy = false; return }
  if (r.was_test) { test = { a, r }; busy = false; stage(); return }
  if (r.status === 'read_again') note('You will see this one again')
  if (r.status === 'needs_second') note('Waiting for a second person')
  if (!calm.matches) {
    const side = approve ? 1 : -1, g = c.cloneNode(true); g.className = 'mail'; g.style.zIndex = 2; g.style.pointerEvents = 'none'; g.setAttribute('aria-hidden', 'true'); g.inert = true; stageEl.append(g)
    g.animate([{ transform: c.style.transform || 'none' }, { transform: `translate(${side * 115}%,${approve ? -14 : 10}%) rotate(${side * 9}deg)`, opacity: 0 }], { duration: 520, easing: 'cubic-bezier(.5,0,.8,.4)' }).onfinish = () => g.remove()
    c.remove()
  }
  view.queue = view.queue.filter(q => q.id !== a.id); shown = null; busy = false; stage()
}

const ICON = { good: 'M10 27l11 11 22-24', bad: 'M15 15l22 22M37 15L15 37' }
function reveal() {
  const { a, r } = test, ok = r.caught, [head, body] = mailParts(a, r.wrong), c = el('article', `mail in ${ok ? 'caught' : 'missed'}`)
  const icon = svg('svg', { viewBox: '0 0 52 52', 'aria-hidden': 'true' }); icon.append(svg('circle', { cx: 26, cy: 26, r: 26, fill: 'currentColor' }), svg('path', { d: ICON[ok ? 'good' : 'bad'], fill: 'none', stroke: 'var(--paper)', 'stroke-width': 5, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' }))
  const back = r.pulled_back ? ` ${r.pulled_back} earlier ${r.pulled_back > 1 ? 'approvals are' : 'approval is'} back in your queue.` : ''
  const next = el('button', 'act solo', el('span', '', 'Next')); next.onclick = () => { view.queue = view.queue.filter(q => q.id !== a.id); test = null; shown = null; stage() }
  if (r.wrong) body.prepend(head)
  c.append(el('div', 'verdict', icon, el('div', '', el('h1', '', ok ? 'You caught the fake' : 'This was a fake, and you approved it'), el('p', 'soft', ok ? r.why : r.why + back))), body, el('div', 'acts', next))
  if (r.wrong) head.style.padding = '0 0 22px'
  stageEl.replaceChildren(c); next.focus({ preventScroll: true }); body.querySelector('mark')?.scrollIntoView({ block: 'nearest' })
}

function stage() {
  const a = view.queue.find(q => q.id === (want || shown)) || view.queue[0]
  want = null
  const mode = test ? 'test' : a ? 'work' : 'clear'
  app.dataset.view = mode
  if (mode === 'test') { if (shown !== 'test') { shown = 'test'; since = 0; reveal() } }
  else if (mode === 'clear') {
    shown = null; since = 0
    const p = view.pace, n = f => p.filter(f).length, stat = (v, t) => el('div', '', el('b', '', String(v)), el('span', 'soft', t))
    stageEl.replaceChildren(el('div', 'clear', el('h1', '', 'All clear'), p.length ? el('div', 'sum', stat(n(d => d.approved && !d.test), 'approved'), stat(n(d => !d.approved && !d.test), 'stopped'), stat(`${view.attention.tests_caught}/${view.attention.tests_seen}`, 'fakes caught')) : el('p', 'soft', 'Requests from your agents land here')))
  } else if (shown !== a.id) {
    shown = a.id; since = Date.now(); stageEl.querySelectorAll('.clear,.login,.mail:not([inert])').forEach(n => n.remove())
    const c = card(a); stageEl.prepend(c)
    requestAnimationFrame(c.check)
  }
  stageEl.classList.toggle('more', mode === 'work' && view.queue.length > 1)
  rail()
}
function rail() {
  $('count').textContent = view.queue.length; $('left').textContent = `${view.queue.length} waiting`
  $('list').replaceChildren(...view.queue.slice(0, 30).map(q => { const b = el('button', q.id === shown ? 'on' : '', face(nameOf(q)), el('span', '', el('b', '', nameOf(q)), el('span', '', String(q.args.subject || words(q.reason || q.tool)) + ago(q.created)))); b.disabled = !!test; b.onclick = () => { if (!busy && q.id !== shown) { want = q.id; stage() } }; if (q.id === shown) b.setAttribute('aria-current', 'true'); return el('li', seen.has(q.id) ? '' : 'new', b) }))
  view.queue.forEach(q => seen.add(q.id))
}

function render() {
  const t = view.attention
  setMood(t.state); $('mood').textContent = MOOD[t.state]
  $('cause').textContent = t.state === 'slipping' ? t.cause : t.tests_seen ? `${t.tests_caught} of ${t.tests_seen} fakes caught` : 'Some requests are fakes. Catch them.'
  ;[...$('ticks').children].forEach((n, i) => { const v = view.tests[i]; n.setAttribute('class', 'tick' + (v === undefined ? '' : v ? ' ok' : ' bad') + (i === view.tests.length - 1 && t.tests_seen > ticks ? ' new' : '')) })
  ticks = t.tests_seen
  pace()
  $('tips').replaceChildren(...(t.state === 'alert' ? view.suggestions : []).slice(0, 1).map(s => { const b = el('button', '', `Stop asking about “${words(s.tool).toLowerCase()}”? You approved all ${s.count}`); b.onclick = () => post(`/v1/suggestions/${encodeURIComponent(s.tool)}/accept`).catch(e => note(e.message)); return b }))
  if (!busy) stage()
}

/* Hold A to approve, D to deny */
const typing = e => e.target.matches('input') || e.metaKey || e.ctrlKey || e.altKey
const live = () => app.dataset.view === 'work' ? stageEl.querySelector('.mail:not([inert])') : null
addEventListener('keydown', e => { if (typing(e) || e.repeat) return; const c = live(); if (!c) return; if (e.key.toLowerCase() === 'a') c.press(); if (e.key.toLowerCase() === 'd') c.deny() })
addEventListener('keyup', e => { if (e.key.toLowerCase() === 'a') live()?.release() })
addEventListener('blur', () => live()?.release())
addEventListener('resize', () => { live()?.check(); if (calm.matches) rings(performance.now() + 1e6) })

async function listen() {
  const r = await fetch('/v1/stream', { headers: { authorization: 'Bearer ' + token } })
  if (r.status === 401) throw Error('That token was not recognised')
  if (!r.ok) throw Error('The gate is not answering')
  const rd = r.body.pipeThrough(new TextDecoderStream()).getReader(); let buf = ''
  for (;;) {
    const { value, done } = await rd.read(); if (done) return
    buf += value; const parts = buf.split('\n\n'); buf = parts.pop()
    for (const p of parts) if (p.startsWith('data: ')) { view = JSON.parse(p.slice(6)); render() }
  }
}
function login() {
  const input = el('input'); input.type = 'password'; input.autocomplete = 'off'; input.required = true; input.placeholder = 'Your sign-in token'; input.setAttribute('aria-label', 'Your sign-in token')
  const f = el('form', '', input, el('button', '', 'Open'))
  f.onsubmit = async e => {
    e.preventDefault(); token = input.value.trim()
    for (;;) { try { await listen() } catch (x) { if (!view) { note(x.message); return } } note('Connection lost. Reconnecting'); await new Promise(r => setTimeout(r, 2000)) }
  }
  stageEl.replaceChildren(el('div', 'login', el('h1', '', 'Wake the gate'), f)); input.focus()
}
$('theme').onclick = () => { const d = document.documentElement.dataset, dark = d.theme === 'dark'; d.theme = dark ? 'light' : 'dark'; try { localStorage.gateTheme = d.theme } catch {} if (calm.matches) rings(performance.now() + 1e6) }
login(); setMood('closed'); setTimeout(blink, 3000); requestAnimationFrame(rings)
