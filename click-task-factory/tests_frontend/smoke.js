// Browser smoke test for the legacy factory dashboard (served at /factory).
// Usage: node tests_frontend/smoke.js [baseURL] [screenshotDir]
// Visits all 10 pages at desktop, tablet and phone sizes and fails on:
// console errors, uncaught page errors, HTTP 5xx responses, an error box
// on a page whose data exists, or horizontal page overflow.
const { chromium, devices } = require('playwright');
const fs = require('fs');
const base = process.argv[2] || 'http://127.0.0.1:8000';
const shots = process.argv[3] || '';
const PAGES = ['overview','analysis','discovery','generator','tasks','quality','harbor','analytics','export','docs'];
const VIEWPORTS = {
  desktop: { viewport: { width: 1440, height: 900 }, deviceScaleFactor: Number(process.env.SHOT_SCALE || 1) },
  tablet: { ...devices['iPad (gen 7)'] },
  phone: { ...devices['iPhone 13'] },
};
(async () => {
  if (shots) fs.mkdirSync(shots, { recursive: true });
  const browser = await chromium.launch();
  const failures = [];
  let checks = 0;
  for (const [name, opts] of Object.entries(VIEWPORTS)) {
    const ctx = await browser.newContext(opts);
    const page = await ctx.newPage();
    const errs = [];
    page.on('pageerror', e => errs.push('pageerror: ' + e.message));
    page.on('console', m => { if (m.type() === 'error') errs.push('console: ' + m.text()); });
    page.on('response', r => { if (r.status() >= 500) errs.push(`HTTP ${r.status()} ${r.url()}`); });
    for (const p of PAGES) {
      errs.length = 0;
      await page.goto(`${base}/factory#${p}`);
      await page.waitForFunction(() => !document.querySelector('#view .spinner') || document.querySelector('#view h1'), null, { timeout: 30000 });
      await page.waitForTimeout(800);
      const info = await page.evaluate(() => ({
        h1: document.querySelector('#view h1')?.textContent || '',
        unavailable: [...document.querySelectorAll('#view .pill.bad')].filter(e => e.textContent === 'unavailable').length,
        overflow: document.documentElement.scrollWidth - window.innerWidth,
      }));
      checks++;
      const problems = [...errs];
      if (!info.h1) problems.push('no page heading rendered');
      if (info.unavailable) problems.push(`${info.unavailable} "unavailable" error box(es)`);
      if (info.overflow > 1) problems.push(`horizontal overflow ${info.overflow}px`);
      if (problems.length) failures.push(`${name}/${p}: ${problems.join('; ')}`);
      if (shots) await page.screenshot({ path: `${shots}/${name}-${p}.png`, fullPage: false });
    }
    if (name === 'phone') {
      await page.goto(`${base}/factory#overview`);
      await page.click('#menu');
      await page.waitForTimeout(300);
      const open = await page.evaluate(() => document.querySelector('#sidenav').classList.contains('open'));
      checks++;
      if (!open) failures.push('phone: navigation drawer did not open');
      await page.click('nav button[data-p="harbor"]');
      await page.waitForTimeout(800);
      const h = await page.evaluate(() => [location.hash, document.querySelector('#sidenav').classList.contains('open')]);
      checks++;
      if (h[0] !== '#harbor' || h[1]) failures.push(`phone: drawer navigation failed ${JSON.stringify(h)}`);
    }
    await ctx.close();
  }
  await browser.close();
  console.log(`checks: ${checks}, failures: ${failures.length}`);
  failures.forEach(f => console.log('FAIL ' + f));
  process.exit(failures.length ? 1 : 0);
})();
