// Browser test for the AI Engineer workflow. Run it against tests_frontend/ai_engineer_server.py, the test-only
// server in which Gemini is simulated and everything else is real.
// Usage: node tests_frontend/ai_engineer_ui.js [baseURL] [screenshotDir]
// It creates a small git repository, imports it, connects Gemini in Settings → AI, then goes through every stage
// in the UI: analyse, discover, select, plan, approve plan, implement (real sandbox tests when Docker is available),
// review the diff, approve, commit, chat. It checks that push is refused without an approval and a GitHub App,
// and fails on console errors, uncaught errors, HTTP 5xx or horizontal overflow.
const { chromium } = require('playwright');
const fs = require('fs');
const os = require('os');
const path = require('path');
const { execFileSync } = require('child_process');

const base = process.argv[2] || 'http://127.0.0.1:8765';
const shots = process.argv[3] || '';
const failures = [];
let checks = 0;
const check = (ok, msg) => { checks++; if (!ok) failures.push(msg); };

function makeRepo() {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'df-ai-repo-'));
  fs.mkdirSync(path.join(root, 'tests'));
  fs.writeFileSync(path.join(root, 'calc.py'), '"""Tiny calculator."""\n\n\ndef add(a, b):\n    return a + b\n');
  fs.writeFileSync(path.join(root, 'tests', 'test_calc.py'), 'from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n');
  const env = { ...process.env, GIT_AUTHOR_NAME: 'T', GIT_AUTHOR_EMAIL: 't@example.test', GIT_COMMITTER_NAME: 'T', GIT_COMMITTER_EMAIL: 't@example.test' };
  for (const args of [['init', '-q', '-b', 'main'], ['add', '-A'], ['commit', '-qm', 'initial']]) execFileSync('git', args, { cwd: root, env });
  return root;
}

(async () => {
  if (shots) fs.mkdirSync(shots, { recursive: true });
  const repo = makeRepo();
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  const page = await ctx.newPage();
  const errs = [];
  page.on('pageerror', (e) => errs.push('pageerror: ' + e.message));
  page.on('console', (m) => { if (m.type() === 'error' && !/status of 40[39]/.test(m.text())) errs.push('console: ' + m.text()); });
  page.on('response', (r) => { if (r.status() >= 500) errs.push(`HTTP ${r.status()} ${r.url()}`); });
  const settle = async () => {
    await page.waitForFunction(() => !document.querySelector('#main .loading') && document.querySelector('#main h1, .auth h1'), null, { timeout: 30000 });
    await page.waitForTimeout(300);
  };
  const shot = async (name) => { if (shots) await page.screenshot({ path: `${shots}/${name}.png`, fullPage: true }); };
  const overflow = async (label) => {
    const o = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
    check(o <= 1, `${label}: horizontal overflow ${o}px`);
  };
  // wait until the session page shows no running step, then return the stage text
  const idle = async (timeout = 300000) => {
    // the running card appears once the step is queued (it may already be gone for a fast step)
    await page.waitForFunction(() => /Running: agent\./.test(document.querySelector('#main')?.textContent || ''), null, { timeout: 5000 }).catch(() => {});
    await page.waitForFunction(() => !/Running: agent\./.test(document.querySelector('#main')?.textContent || '') && !document.querySelector('#main .loading'), null, { timeout });
    await page.waitForTimeout(400);
  };
  const seen = async (text, timeout = 15000) => page.locator('#main').getByText(text).first().waitFor({ timeout }).then(() => true, () => false);
  const click = async (text) => { await page.locator('#main button', { hasText: text }).first().click(); };
  const confirm = async () => { await page.locator('dialog button.btn.primary').click(); };

  try {
    await page.goto(`${base}/app#/signup`);
    await settle();
    await page.fill('input[name=display_name]', 'AI Tester');
    await page.fill('input[name=email]', `ai-${Date.now()}@example.test`);
    await page.fill('input[name=password]', 'Ai-engineer-test-1');
    await page.fill('input[name=workspace_name]', 'AI workspace');
    await page.click('form button[type=submit]');
    await page.waitForFunction(() => location.hash === '#/dashboard', null, { timeout: 20000 });

    // AI Agents before Gemini is connected: the page says why nothing can run
    await page.goto(`${base}/app#/agents`);
    await settle();
    check(await page.locator('text=The AI Engineer cannot run yet.').count() === 1, 'agents page should explain that Gemini is not set up');

    await page.goto(`${base}/app#/repos`);
    await settle();
    await page.fill('input[name=url]', `file://${repo}`);
    await page.click('form.row button[type=submit]');
    await page.waitForFunction(() => /^#\/repo\/\d+/.test(location.hash), null, { timeout: 120000 });

    // Settings → AI: save a (test) Gemini key with an allowed model, run the connection test
    await page.goto(`${base}/app#/settings/ai`);
    await settle();
    const gem = page.locator('#main .card', { has: page.locator('b', { hasText: /^gemini$/ }) });
    await gem.locator('input[type=password]').fill('AIzaSyUI-TEST-not-a-real-key-0123456789');
    await gem.locator('select[name=model]').selectOption('gemini-2.5-flash-lite');
    await gem.locator('button[type=submit]').click();
    await page.waitForTimeout(800);
    await settle();
    await gem.locator('button', { hasText: 'Run connection test' }).click();
    await page.waitForFunction(() => /connection test passed/.test(document.querySelector('.toasts')?.textContent || ''), null, { timeout: 30000 });
    await settle();
    check((await page.content()).indexOf('AIzaSyUI-TEST') === -1, 'the API key must never appear in the page');
    await shot('ai-settings');

    // start a session
    await page.goto(`${base}/app#/agents`);
    await settle();
    check(await page.locator('text=The AI Engineer cannot run yet.').count() === 0, 'agents page should be ready after a passing test');
    await overflow('agents list');
    await shot('ai-agents');
    await page.click('#main form button[type=submit]');
    await page.waitForFunction(() => /^#\/agent\/\d+/.test(location.hash), null, { timeout: 20000 });
    await settle();

    await click('Analyse repository');
    await idle();
    check(await seen('Only addition is implemented'), 'analysis findings shown');
    check(await page.locator('#main a', { hasText: 'calc.py:4' }).count() > 0, 'finding evidence links to the file');

    await click('Discover features');
    await idle();
    await page.locator('#main .card', { hasText: 'Add subtract()' }).locator('button', { hasText: 'Select' }).click();
    await idle();
    await click('Create plan for');
    await idle();
    check(await seen('Development plan: Add subtract to calc'), 'plan shown');
    await shot('ai-plan');
    await click('Approve plan');
    await idle();
    check(await page.locator('#main a', { hasText: /^DF-\d+$/ }).count() > 0, 'approving the plan creates a task');

    await click('Implement in isolated branch');
    await idle();
    await seen('Code change preview', 30000);
    const body = await page.textContent('#main');
    check(/Code change preview/.test(body) && /\+def subtract\(a, b\):/.test(body), 'diff preview with the new function');
    check(/Test and validation results \(run by the server\)/.test(body), 'server test results shown');
    const testStatus = await page.locator('#main .card', { hasText: 'Test and validation results' }).locator('.pill').first().textContent();
    console.log(`server test run status shown in the UI: ${testStatus}`);
    check(['passed', 'not run'].includes(testStatus.trim()), `unexpected test status ${testStatus}`);
    check(/AI code review \(advisory\)/.test(body), 'advisory review shown');
    await overflow('session after implementation');
    await shot('ai-change');

    await click('Approve this change');
    await confirm();
    await idle();
    await click('Commit locally');
    await confirm();
    await idle();
    check(/committed/.test(await page.textContent('#main .sub')), 'stage is committed');

    // push needs a GitHub App installation with write access: the server refuses, the UI says so
    await click('Approve and push branch');
    await confirm();
    await page.waitForFunction(() => /not approved|installation|write access/.test(document.querySelector('.toasts')?.textContent || ''), null, { timeout: 20000 });
    check(true, 'push refused without a GitHub App installation');

    // chat answers from a real tool result
    await page.fill('#main textarea[placeholder^="Ask about"]', 'How long is calc.py?');
    await page.locator('#main form button', { hasText: 'Send' }).click();
    await idle();
    await page.waitForFunction(() => /calc\.py has \d+ lines/.test(document.querySelector('#main')?.textContent || ''), null, { timeout: 60000 });
    check(/calc\.py has 9 lines/.test(await page.textContent('#main')), 'chat answer reflects the work tree (9 lines after the change)');
    check(await page.locator('text=Agent activity and execution history').count() === 1, 'activity history shown');
    await shot('ai-session');

    // phone layout of the session page
    await page.setViewportSize({ width: 390, height: 844 });
    await page.reload();
    await settle();
    await overflow('session on a phone');
  } catch (e) {
    failures.push(`aborted: ${e.message.split('\n')[0]}`);
    await shot('ai-failure');
  }
  check(errs.length === 0, `browser errors: ${errs.join(' | ')}`);
  await browser.close();
  fs.rmSync(repo, { recursive: true, force: true });
  console.log(`${checks} checks, ${failures.length} failures`);
  failures.forEach((f) => console.log(`FAIL ${f}`));
  process.exit(failures.length ? 1 : 0);
})();
