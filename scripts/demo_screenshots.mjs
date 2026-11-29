// Named demo screenshots for docs/screenshots from the loopback Docker server. Usage: node scripts/demo_screenshots.mjs docs/screenshots
// Env: BASE (default http://127.0.0.1:8000), CREDS (default secrets/demo_credentials.json). Loopback only; synthetic data only.
import { createRequire } from 'node:module';
import { execSync } from 'node:child_process';
import fs from 'node:fs';
import crypto from 'node:crypto';
const require = createRequire(execSync('npm root -g').toString().trim() + '/');
const { chromium } = require('playwright');
const OUT = process.argv[2] || 'docs/screenshots'; const BASE = process.env.BASE || 'http://127.0.0.1:8000';
if (!/^http:\/\/127\.0\.0\.1:\d+$/.test(BASE)) throw new Error('loopback only');
const creds = JSON.parse(fs.readFileSync(process.env.CREDS || 'secrets/demo_credentials.json', 'utf8'));
function totp(b32) { const a = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'; let bits = ''; for (const c of b32) bits += a.indexOf(c).toString(2).padStart(5, '0');
  const key = Buffer.from(bits.match(/.{8}/g).map(b => parseInt(b, 2))); const ctr = Buffer.alloc(8); ctr.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30000)));
  const h = crypto.createHmac('sha1', key).update(ctr).digest(); const o = h[h.length - 1] & 15; return String(((h.readUInt32BE(o) & 0x7fffffff) % 1e6)).padStart(6, '0'); }
const browser = await chromium.launch();
async function login(user) {
  const ctx = await browser.newContext({ viewport: { width: 1366, height: 860 }, deviceScaleFactor: 2 }); const p = await ctx.newPage();
  await p.goto(BASE + '/login'); await p.fill('#id_username', user); await p.fill('#id_password', creds[user].password); await p.click('#main button[type=submit]');
  if (creds[user].totp_secret) { await p.waitForURL('**/login/mfa'); await p.fill('#id_code', totp(creds[user].totp_secret)); await p.click('#main button[type=submit]'); }
  await p.waitForLoadState('load');
  if (p.url().endsWith('/workspaces')) { await p.locator('#main button[type=submit]', { hasText: '進入' }).first().click(); await p.waitForLoadState('load'); }
  return p;
}
const shot = async (p, name, path) => { if (path) await p.goto(BASE + path); await p.waitForLoadState('load'); await p.screenshot({ path: `${OUT}/${name}.png`, fullPage: true }); console.log('saved', name); };
const a = await login('analyst_a');
await a.goto(BASE + '/alerts'); await a.click('form[action="/alerts/run"] button'); await a.waitForLoadState('load');
await shot(a, '00-summary', '/summary');
await shot(a, '01-portfolio', '/portfolio');
await shot(a, '02-vintage', '/analytics/vintage?product=PERSONAL_LOAN');
await shot(a, '03-roll-rate', '/analytics/roll-rate?product=PERSONAL_LOAN');
await shot(a, '04-segments', '/analytics/segments?dimension=cohort_quarter&product=PERSONAL_LOAN');
await shot(a, '05-stress', '/analytics/stress?income_shock=20&rate_shock=200');
await shot(a, '06-quality', '/analytics/quality');
await shot(a, '07-alerts', '/alerts');
const href = await a.getAttribute('table a[href^="/alerts/"]', 'href'); await shot(a, '08-alert-detail', href);
await shot(a, '09-research', '/research');
await shot(a, '10-datasets', '/datasets');
await shot(a, '13-methodology', '/methodology');
const s = await login('auditor_a'); await shot(s, '11-security-center', '/security');
await browser.close();
