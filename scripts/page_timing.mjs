// Page-load timing for a chosen dataset (first visit = cold, second = cached). Usage: node scripts/page_timing.mjs DATASET_NAME [out.json]
// Env: BASE (default http://127.0.0.1:8002), CREDS. Loopback only; synthetic data only.
import { createRequire } from 'node:module';
import { execSync } from 'node:child_process';
import fs from 'node:fs';
const require = createRequire(execSync('npm root -g').toString().trim() + '/');
const { chromium } = require('playwright');
const NAME = process.argv[2]; const OUT = process.argv[3];
const BASE = process.env.BASE || 'http://127.0.0.1:8002';
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(BASE)) throw new Error('loopback only');
const creds = JSON.parse(fs.readFileSync(process.env.CREDS || 'secrets/demo_credentials.json', 'utf8'));
const browser = await chromium.launch(); const p = await browser.newPage();
await p.goto(BASE + '/login'); await p.fill('#id_username', 'analyst_a'); await p.fill('#id_password', creds.analyst_a.password); await p.click('#main button[type=submit]');
await p.waitForLoadState('load');
if (p.url().endsWith('/workspaces')) { await p.locator('#main button[type=submit]', { hasText: '進入' }).first().click(); await p.waitForLoadState('load'); }
await p.goto(BASE + '/datasets');
const row = p.locator('tr', { hasText: NAME }).first();
if (await row.locator('button', { hasText: '選用' }).count()) { await row.locator('button', { hasText: '選用' }).click(); await p.waitForLoadState('load'); }
const pages = ['/summary', '/portfolio', '/analytics/vintage?product=PERSONAL_LOAN', '/analytics/roll-rate?product=PERSONAL_LOAN',
  '/analytics/segments?dimension=cohort_quarter&product=PERSONAL_LOAN', '/analytics/stress?income_shock=20&rate_shock=200', '/analytics/quality'];
const res = { dataset: NAME, base: BASE, pages: [] };
for (const path of pages) {
  const r = { path };
  for (const k of ['cold_ms', 'cached_ms']) { const t = Date.now(); const resp = await p.goto(BASE + path); await p.waitForLoadState('load'); r[k] = Date.now() - t; r.status = resp.status(); }
  r.ok = r.status === 200 && (await p.locator('h1').first().innerText()).length > 0;
  res.pages.push(r); console.log(JSON.stringify(r));
}
if (OUT) fs.writeFileSync(OUT, JSON.stringify(res, null, 1));
await browser.close();
