// Browser E2E (Playwright/Chromium) against the loopback server. Usage: node tests/e2e/flow.spec.mjs <e2e.json> [base]
import { createRequire } from 'node:module';
import { execSync } from 'node:child_process';
const require = createRequire(execSync('npm root -g').toString().trim() + '/');
const { chromium } = require('playwright');
import crypto from 'node:crypto';
import fs from 'node:fs';

const cfg = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const BASE = process.argv[3] || 'http://127.0.0.1:8001';
const SHOTS = process.env.E2E_SHOTS || null;
const results = [];
const step = async (name, fn) => {
  const t = Date.now();
  try { await fn(); results.push({ name, status: 'PASS', ms: Date.now() - t }); }
  catch (e) { results.push({ name, status: 'FAIL', ms: Date.now() - t, error: String(e).slice(0, 300) }); }
};
function totp(b32) {
  const alph = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'; let bits = '';
  for (const c of b32.replace(/=+$/, '')) bits += alph.indexOf(c).toString(2).padStart(5, '0');
  const key = Buffer.from(bits.match(/.{8}/g).map(b => parseInt(b, 2)));
  const ctr = Buffer.alloc(8); ctr.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30000)));
  const h = crypto.createHmac('sha1', key).update(ctr).digest(); const o = h[h.length - 1] & 15;
  return String(((h.readUInt32BE(o) & 0x7fffffff) % 1e6)).padStart(6, '0');
}
const browser = await chromium.launch();
async function session(who) {
  const ctx = await browser.newContext({ viewport: { width: 1280, height: 800 }, acceptDownloads: true });
  const page = await ctx.newPage();
  page.cspViolations = [];
  page.on('console', m => { if (/Content Security Policy|Refused to/.test(m.text())) page.cspViolations.push(m.text()); });
  page.on('pageerror', e => page.cspViolations.push('pageerror ' + e.message));
  await page.goto(BASE + '/login');
  await page.fill('#id_username', cfg[who].username);
  await page.fill('#id_password', cfg[who].password);
  await page.click('button[type=submit]');
  if (cfg[who].totp) { await page.waitForURL('**/login/mfa'); await page.fill('#id_code', totp(cfg[who].totp)); await page.click('button[type=submit]'); }
  await page.waitForURL('**/workspaces');
  await page.click('button:has-text("進入")');
  return { ctx, page };
}
const shot = async (page, name) => { if (SHOTS) await page.screenshot({ path: `${SHOTS}/${name}.png`, fullPage: false }); };

await step('failure path: wrong password shows generic error', async () => {
  const ctx = await browser.newContext(); const p = await ctx.newPage();
  await p.goto(BASE + '/login'); await p.fill('#id_username', cfg.analyst.username); await p.fill('#id_password', 'definitely-wrong-password');
  await p.click('button[type=submit]'); await p.waitForSelector('text=帳號或密碼錯誤'); await ctx.close();
});
const A = await session('analyst');
await step('analyst: empty workspace shows empty state', async () => { await A.page.goto(BASE + '/portfolio'); await A.page.waitForSelector('text=沒有已發布的資料版本'); });
await step('analyst: import 4 CSVs via wizard and publish atomically', async () => {
  const p = A.page; await p.goto(BASE + '/datasets');
  await p.fill('#i_name', 'e2e-batch'); await p.check('input[name=declare_synthetic]'); await p.click('button:has-text("建立匯入批次")');
  await p.waitForURL(/\/datasets\/imports\//);
  for (const kind of ['customers', 'loans', 'monthly_snapshots', 'customer_monthly_snapshots']) {
    const form = p.locator(`form:has(input[name=kind][value=${kind}])`);
    await form.locator('input[type=file]').setInputFiles(cfg.csv[kind]);
    await form.locator('button').click(); await p.waitForLoadState('load');
  }
  await p.click('button:has-text("交叉驗證並原子發布")'); await p.waitForURL('**/datasets');
  await p.waitForSelector('text=使用中'); await shot(p, 'datasets');
});
await step('analyst: portfolio dashboard renders KPIs + chart with data version', async () => {
  const p = A.page; await p.goto(BASE + '/portfolio');
  await p.waitForSelector('text=Active exposure'); await p.waitForSelector('svg.chart'); await p.waitForSelector('text=內容雜湊'); await shot(p, 'portfolio');
});
for (const [path, marker] of [['/analytics/vintage?product=PERSONAL_LOAN', 'Vintage 分析'], ['/analytics/roll-rate', 'Cure rate'],
  ['/analytics/segments?dimension=cohort_quarter&product=PERSONAL_LOAN', 'Wilson 95% CI'], ['/analytics/stress?income_shock=20&rate_shock=200', 'DBR proxy'],
  ['/analytics/quality', '缺月率熱度圖'], ['/research', 'ROC-AUC'], ['/analytics/vintage?product=PERSONAL_LOAN#fpd', '首期逾期 proxy']]) {
  await step(`analyst: ${path} renders`, async () => { await A.page.goto(BASE + path); await A.page.waitForSelector(`text=${marker}`); await shot(A.page, path.replace(/[^a-z]+/gi, '_').slice(1, 40)); });
}
await step('analyst: SQL workbench executes approved template and shows SQL + hash', async () => {
  const p = A.page; await p.goto(BASE + '/analytics/sql'); await p.selectOption('#w_t', 'roll_rate'); await p.click('button:has-text("執行")');
  await p.waitForSelector('text=result_hash'); await p.waitForSelector('pre'); await shot(p, 'sql');
});
await step('analyst: evaluate alert rules', async () => {
  const p = A.page; await p.goto(BASE + '/alerts'); await p.click('button:has-text("評估規則")'); await p.waitForSelector('text=評估完成'); await shot(p, 'alerts');
});
let reportUrl = null;
await step('analyst: create report draft', async () => {
  const p = A.page; await p.goto(BASE + '/reports'); await p.selectOption('#r_t', 'vintage_by_cohort'); await p.fill('#r_title', 'E2E vintage report');
  await p.click('button:has-text("建立草稿")'); await p.waitForURL(/\/reports\/[0-9a-f-]{36}$/); reportUrl = p.url();
});
await step('failure path: analyst cannot open security center (403)', async () => {
  const r = await A.page.goto(BASE + '/security'); if (r.status() !== 403) throw new Error('status ' + r.status());
});
const R = await session('reviewer');
await step('reviewer: approve, re-authenticate and download watermarked CSV', async () => {
  const p = R.page; await p.goto(reportUrl); await p.click('button:has-text("核准報表")'); await p.waitForSelector('text=APPROVED');
  await p.fill('#d_r', 'E2E monthly review'); await p.click('button:has-text("下載")');
  await p.waitForURL('**/reauth**'); await p.fill('#id_password', cfg.reviewer.password); await p.click('#main button[type=submit]');
  await p.waitForURL(reportUrl); await p.fill('#d_r', 'E2E monthly review');
  const [dl] = await Promise.all([p.waitForEvent('download'), p.click('button:has-text("下載")')]);
  const body = fs.readFileSync(await dl.path(), 'utf8');
  if (!body.includes('SYNTHETIC / RESEARCH ONLY') || /SYN-C\d/.test(body)) throw new Error('watermark/aggregate check failed');
});
await step('reviewer: review alert with reason', async () => {
  const p = R.page; await p.goto(BASE + '/alerts'); const first = p.locator('td a[href^="/alerts/"]').first();
  if (await first.count() === 0) return; await first.click();
  await p.selectOption('#t_s', 'INVESTIGATING'); await p.fill('#t_r', 'E2E: checking batch'); await p.click('button:has-text("送出")');
  await p.waitForSelector('text=INVESTIGATING');
});
const S = await session('auditor');
await step('auditor (TOTP MFA): security center, verify chain, see audit trail', async () => {
  const p = S.page; await p.waitForURL('**/security'); await p.click('button:has-text("驗證稽核 hash chain")'); await p.waitForSelector('text=稽核鏈驗證通過');
  await shot(p, 'security'); await p.goto(BASE + '/security/audit?action=report.downloaded'); await p.waitForSelector('td:has-text("report.downloaded")'); await shot(p, 'audit');
});
await step('no CSP violations or page errors in any session', async () => {
  const v = [...A.page.cspViolations, ...R.page.cspViolations, ...S.page.cspViolations]; if (v.length) throw new Error(v.join(' | '));
});
await step('mobile viewport: aggregate charts viewable, sensitive actions hidden', async () => {
  const ctx = await browser.newContext({ viewport: { width: 390, height: 844 }, storageState: await A.ctx.storageState() }); const p = await ctx.newPage();
  await p.goto(BASE + '/alerts'); const btn = p.locator('button:has-text("評估規則")'); if (await btn.isVisible()) throw new Error('sensitive action visible on mobile');
  await p.goto(BASE + '/portfolio'); await p.waitForSelector('svg.chart'); await ctx.close();
});
await browser.close();
const summary = { executed_at: new Date().toISOString(), base: BASE, browser: 'chromium (playwright)', results,
  passed: results.filter(r => r.status === 'PASS').length, failed: results.filter(r => r.status === 'FAIL').length };
fs.writeFileSync('artifacts/test-results/e2e_playwright.json', JSON.stringify(summary, null, 1));
console.log(JSON.stringify(summary, null, 1)); process.exit(summary.failed ? 1 : 0);
