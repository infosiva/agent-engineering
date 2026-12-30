"""Browser test for Otto with a stand-in for Claude, Gmail and storage. No accounts or keys.

Run: uv run --with playwright python otto/test_otto.py   (once: playwright install chromium)
"""
from pathlib import Path

from playwright.sync_api import Browser, sync_playwright

PAGE = (Path(__file__).parent / "index.html").as_uri()

FAKE_CLAUDE = r"""
const D = JSON.parse(sessionStorage.D || '{}');
window.calls = []; window.gmailCalls = [];
const sample = async (input, o) => {
  calls.push(input);
  if (!o?.tools) return {text: 'web says', sources: [{url: 'https://b.example', title: 'B<i>'}]};
  const tool = n => o.tools.find(t => t.name === n);
  await tool('add_task').execute({task: 'Task from <b>chat</b>'});
  await tool('find_email').execute({query: 'x'});
  let blocked = '';
  try { await tool('web_search').execute({query: 'private detail'}); } catch (e) { blocked = e.message; }
  return {text: '**Bold** <img src=x onerror=window.bad=1>\n- one\n' + blocked};
};
sample.json = async () => ({brief: 'Reply to the prospect first.', tasks: ['Post on HN', 'Post on HN: draft'],
  title: 'Test <i>email</i>', body: 'Hello there', why: 'Because'});
sample.limits = async () => ({webSearch: true});
const N = {
  sample,
  user: {id: async () => 'u1'},
  db: {doc: p => ({
    get: async () => ({exists: p in D, data: () => D[p], metadata: {fromCache: false}}),
    set: async v => { D[p] = v; sessionStorage.D = JSON.stringify(D); }})},
  mcp: {callTool: async (_server, t) => { gmailCalls.push(t); return {payload: t === 'search_threads'
    ? {threads: [{id: '1', messages: [{sender: 'a@b.example', subject: 'S'}]}]}
    : {messages: [{plaintextBody: 'body'}]}}; }},
};
window.claude = {use: async n => N[n] || null};
"""


def check(browser: Browser, width: int) -> None:
    ctx = browser.new_context(viewport={"width": width, "height": 800})
    ctx.add_init_script(FAKE_CLAUDE)
    page = ctx.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(PAGE, wait_until="domcontentloaded")

    # First run: pick a job, describe yourself, save.
    page.click("#j0")
    page.fill("#s-about", "I sell things")
    page.fill("#s-mail", "in:inbox")
    page.fill("#s-web", "q one\nq two\nq three")
    page.click("#s-save")
    page.click("#job")
    page.wait_for_function("!document.getElementById('job').disabled")
    assert "Reply to the prospect first." in page.inner_text("#log")

    # Chat: after reading email, web search is refused so private text can't leak into a query.
    page.fill("#ask", "Hello")
    page.keyboard.press("Enter")
    page.wait_for_function("document.body.innerText.includes('Not available after reading email')")

    # It keeps working while open, then leaves one finished piece.
    page.wait_for_selector("#r0", timeout=90_000)
    page.click("#r0")
    assert page.inner_text("#rdt") == "Test <i>email</i>"
    page.click("#rd-x")

    assert page.evaluate("window.bad") is None, "model output ran as HTML"
    assert set(page.evaluate("gmailCalls")) <= {"search_threads", "get_thread"}, "unexpected Gmail call"
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "scrolls sideways"

    # Reopening restores everything and doesn't repeat today's job.
    messages = page.locator(".m").count()
    page.reload()
    page.wait_for_selector(".m")
    page.wait_for_timeout(1000)
    assert page.locator(".m").count() == messages
    assert page.evaluate("calls.length") == 0
    assert not errors, errors
    ctx.close()


if __name__ == "__main__":
    with sync_playwright() as p:
        b = p.chromium.launch()
        for w in (1280, 390):
            check(b, w)
            print(f"{w}px ok")
        b.close()
