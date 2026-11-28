// Capture demo screenshots from the loopback server (analyst + auditor). Usage: node scripts/screenshots.mjs <outdir> <scale>
import { createRequire } from 'node:module';
import { execSync } from 'node:child_process';
import fs from 'node:fs';
import crypto from 'node:crypto';
const require = createRequire(execSync('npm root -g').toString().trim() + '/');
const { chromium } = require('playwright');
const OUT = process.argv[2]; const SCALE = Number(process.argv[3] || 1); const BASE = process.env.BASE || 'http://127.0.0.1:8000';
const creds = JSON.parse(fs.readFileSync(process.env.CREDS || 'secrets/demo_credentials.json', 'utf8'));
function totp(b32) { const a = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'; let bits = ''; for (const c of b32) bits += a.indexOf(c).toString(2).padStart(5, '0');
  const key = Buffer.from(bits.match(/.{8}/g).map(b => parseInt(b, 2))); const ctr = Buffer.alloc(8); ctr.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30000)));
  const h = crypto.createHmac('sha1', key).update(ctr).digest(); const o = h[h.length - 1] & 15; return String(((h.readUInt32BE(o) & 0x7fffffff) % 1e6)).padStart(6, '0'); }
const browser = await chromium.launch();
async function login(user) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 }, deviceScaleFactor: SCALE }); const p = await ctx.newPage();
  await p.goto(BASE + '/login'); await p.fill('#id_username', user); await p.fill('#id_password', creds[user].password); await p.click('#main button[type=submit]');
  if (creds[user].totp_secret) { await p.waitForURL('**/login/mfa'); await p.fill('#id_code', totp(creds[user].totp_secret)); await p.click('#main button[type=submit]'); }
  await p.waitForURL('**/workspaces'); await p.click('button:has-text("進入")'); await p.waitForLoadState('load'); return p;
}
const pages = (process.env.PAGES || '').split(',').filter(Boolean);
const shots = pages.length ? pages : ['portfolio|/portfolio', 'vintage|/analytics/vintage?product=PERSONAL_LOAN', 'roll|/analytics/roll-rate?product=PERSONAL_LOAN',
  'segments|/analytics/segments?dimension=cohort_quarter&product=PERSONAL_LOAN', 'stress|/analytics/stress?income_shock=20&rate_shock=200', 'quality|/analytics/quality',
  'alerts|/alerts', 'sql|/analytics/sql'];
const p = await login('analyst_a');
for (const s of shots) { const [name, path] = s.split('|'); await p.goto(BASE + path); await p.screenshot({ path: `${OUT}/${name}.png`, fullPage: true }); }
if (!pages.length) { const a = await login('auditor_a'); await a.screenshot({ path: `${OUT}/security.png`, fullPage: true }); }
await browser.close(); console.log('ok');
