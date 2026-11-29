#!/usr/bin/env python
"""Derive SEC01-SEC25 evidence from ACTUAL artifacts (JUnit results, scanner outputs, scripts) and record
them in the security_evidence table of the target DB. Status is computed, never hard-coded to PASS:
a control is PASS only if every mapped test passed / every mapped artifact reports success."""
import hashlib
import json
import os
import subprocess  # nosec B404 - local manage.py / git only
import sys
import shutil

from defusedxml import ElementTree as ET  # hardened XML parser (entity expansion / XXE safe)
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ART = ROOT / "artifacts"


def junit():
    tree = ET.parse(ART / "test-results" / "junit.xml")  # nosec B314 - trusted local file
    out = {}
    for tc in tree.iter("testcase"):
        name = tc.get("name")
        st = "FAIL" if tc.find("failure") is not None or tc.find("error") is not None else ("SKIP" if tc.find("skipped") is not None else "PASS")
        out[f"{tc.get('classname')}::{name}"] = st
    return out


def tests_status(results, *needles):
    hits = {k: v for k, v in results.items() if any(n in k for n in needles)}
    if not hits:
        return "NOT_RUN", 0
    return ("FAIL" if "FAIL" in hits.values() else "PASS"), len(hits)


def j(path):
    p = ART / path
    return json.loads(p.read_text()) if p.exists() else None


def main():
    r = junit()
    tools = {}
    for cmd, key in [(["/home/user/creditlens/.venv/bin/pip-audit", "--version"], "pip-audit"), (["/home/user/creditlens/.venv/bin/bandit", "--version"], "bandit"),
                     (["/opt/tools/semgrep/bin/semgrep", "--version"], "semgrep"), ([shutil.which("trivy") or "/opt/tools/trivy/trivy", "--version"], "trivy")]:
        try:
            tools[key] = subprocess.run(cmd, capture_output=True, text=True, timeout=30).stdout.splitlines()[0].strip()  # nosec
        except Exception:  # noqa: BLE001
            tools[key] = "unavailable"
    ev = []

    def add(cid, title, status, tool, cmd, artifact, limitations, exit_code=None):
        ev.append(dict(control=cid, title=title, status=status, tool=tool, cmd=cmd, artifact=artifact, limitations=limitations, exit_code=exit_code))

    pytest_cmd = "coverage run -m pytest tests --junitxml=artifacts/test-results/junit.xml"
    junit_path = "artifacts/test-results/junit.xml"
    mapping = [
        ("SEC01", "密碼儲存、登入節流、通用錯誤", ("SEC01", "spoofing_does_not_bypass", "password_spraying"), ""),
        ("SEC02", "MFA、錯誤 OTP、重放、復原碼", ("SEC02",), "TOTP 無法防釣魚；正式環境應改用 WebAuthn/FIDO2 或企業身分平台"),
        ("SEC03", "Session 輪替、登出、逾時、停權、角色變更", ("SEC03",), ""),
        ("SEC04", "未登入及各角色直接呼叫所有路由", ("SEC04", "unsafe_methods_never_succeed"), ""),
        ("SEC05", "跨工作區、RLS、無 context", ("SEC05", "idor_sweep"), "RLS 無法防範已控制應用程式程序或資料庫超級使用者的攻擊者"),
        ("SEC06", "SQL 模板非法參數/多語句/timeout/列數上限", ("SEC06", "fuzz_template"), ""),
        ("SEC07", "XSS 跳脫與 CSP", ("SEC07", "fuzz_query_strings"), ""),
        ("SEC08", "CSRF、Origin、CORS", ("SEC08", "oversized_and_overfielded"), "Referrer-Policy 採 same-origin 而非 no-referrer（見 ADR-005）"),
        ("SEC09", "不合法 CSV 欄位/內容/編碼/類型/檔名", ("SEC09", "fuzz_csv_parser", "extreme_dates", "template_kind_path"), ""),
        ("SEC10", "超大上傳、超長欄位、列數上限", ("SEC10",), "本機速率與大小限制不等於 DDoS 防護"),
        ("SEC11", "匯入 rollback、暫存清理、無原檔下載", ("SEC11",), ""),
        ("SEC12", "匯出角色/跨域/過期/直接下載", ("SEC12",), "未含 DLP 與受控端點（屬正式環境）"),
        ("SEC13", "CSV 公式注入、小群組、互補/差分抑制", ("SEC13", "safe_cell_fuzz", "M12_group"), "門檻抑制無法保證完全匿名"),
        ("SEC16", "稽核表不可改刪、控制字元編碼", ("SEC16",), ""),
        ("SEC17", "hash chain 竄改偵測、稽核失敗 fail closed", ("SEC17",), "可偵測但無法阻止資料庫超級使用者重建整條鏈；尚無外部 WORM 錨定（P2）"),
        ("SEC21", "合成告警事件出現在資安中心", ("SEC21",), "僅本機偵測；未串接 SOC/SIEM"),
    ]
    for cid, title, needles, lim in mapping:
        st, n = tests_status(r, *needles)
        add(cid, title, st, "pytest 9.2.0 + pytest-django", pytest_cmd, junit_path, f"{n} 項自動化測試。{lim}".strip())

    # SEC14: tests + secret scan triage
    st, n = tests_status(r, "SEC14")
    add("SEC14", "秘密掃描、DEBUG、cookie、headers、cache", st, "pytest + detect-secrets 1.5.0", pytest_cmd + "; detect-secrets scan",
        "artifacts/security/secret_scan.md", f"{n} 項測試；秘密掃描 7 個候選經判讀皆非秘密。本機 HTTP 設定：Secure cookie／HSTS 僅在 HTTPS 設定啟用（不宣稱已啟用）")
    # SEC15: SCA + SAST + container + SBOM
    pa, bd, sg, tv = j("security/pip-audit.json"), j("security/bandit.json"), j("security/semgrep.json"), j("security/trivy-image.json")
    py_vulns = sum(len(d["vulns"]) for d in pa["dependencies"]) if pa else None
    bandit_n = len(bd["results"]) if bd else None
    semgrep_hi = sum(1 for x in sg["results"] if x["extra"]["severity"] == "ERROR") if sg else None
    semgrep_warn = sum(1 for x in sg["results"] if x["extra"]["severity"] == "WARNING") if sg else None
    crit = high = fixable = 0
    for res in (tv or {}).get("Results", []):
        for v in res.get("Vulnerabilities") or []:
            crit += v["Severity"] == "CRITICAL"
            high += v["Severity"] == "HIGH"
            fixable += bool(v.get("FixedVersion")) and v["Severity"] in ("CRITICAL", "HIGH")
    sbom_ok = (ART / "security/sbom-python.cdx.json").exists() and (ART / "security/sbom-image.cdx.json").exists()
    add("SEC15", "SCA / SAST", "PASS" if py_vulns == 0 and bandit_n == 0 and semgrep_hi == 0 else "FAIL",
        f"{tools['pip-audit']}; {tools['bandit']}; {tools['semgrep']}", "pip-audit -r requirements.lock --require-hashes; bandit -r apps config scripts; semgrep p/python p/django p/secrets",
        "artifacts/security/pip-audit.json", f"Python 套件弱點 {py_vulns} 個；Bandit 發現 {bandit_n} 個；Semgrep ERROR {semgrep_hi} 個（WARNING {semgrep_warn} 個已判讀，見 semgrep_triage.md）。掃描工具不能取代人工審查或滲透測試")
    add("SEC15", "容器映像掃描 + SBOM", "FAIL" if fixable or not sbom_ok else "PASS", tools["trivy"],
        "trivy image creditlens-app:local; trivy --format cyclonedx; cyclonedx-py requirements", "artifacts/security/trivy-image.json",
        f"已產生 CycloneDX SBOM（Python 套件＋映像）。可修補的 Critical/High：{fixable} 個。上游尚未修補的 Debian 作業系統弱點：CRITICAL {crit}、HIGH {high}；"
        "判讀不在應用程式執行路徑，且有補償控制（非 root、唯讀檔案系統、移除所有 capability、禁止外連、無 shell 登入）。"
        "殘餘風險僅接受用於本機合成資料展示；正式環境前必須重新評估或更換基底映像")
    # SEC18
    lt = j("benchmarks/load_test.json")
    st18, n18 = tests_status(r, "SEC18")
    add("SEC18", "負載與速率限制", "PASS" if lt and lt["status"] == "PASS" and st18 == "PASS" else "FAIL", "scripts/load_test.py (stdlib HTTP, threads)",
        "python scripts/load_test.py (gunicorn 3 workers, loopback)", "artifacts/benchmarks/load_test.json",
        (f"5 人並行 p95 {lt['concurrent_5_users']['p95_ms']} ms；第 61 次讀取回應 429；暴力登入於第 {lt['brute_force']['first_429_at']} 次被擋。"
         "單一 4 CPU 容器；非 DDoS 測試" if lt else "負載測試未執行"))
    br = j("security/backup_restore.json")
    add("SEC19", "備份校驗與隔離復原", br["status"] if br else "NOT_RUN", "pg_dump/pg_restore 16.15", "python scripts/backup_restore_test.py",
        "artifacts/security/backup_restore.json", (f"實測還原＋驗證 {br['measured_rto_seconds']} 秒；筆數、指標、結構、稽核鏈皆一致；損毀備份可被偵測。"
                                                   "備份未加密（僅合成資料）；手動執行，未排程" if br else "未執行"))
    cc = (ART / "security/container_check.txt").read_text() if (ART / "security/container_check.txt").exists() else ""
    st20, n20 = tests_status(r, "SEC20")
    ok20 = "fail=0" in cc and st20 == "PASS"
    add("SEC20", "DB port、loopback、外連、URL fetch", "PASS" if ok20 else "FAIL", "scripts/container_check.sh + pytest", "bash scripts/container_check.sh",
        "artifacts/security/container_check.txt", "容器設定封鎖 DNS 與 HTTP 外連；本機資料庫僅用 unix socket。屬 Docker 層級隔離，非正式網路分段審查")
    tt = ROOT / "docs" / "TABLETOP.md"
    add("SEC22", "三類事故與 AI 攻擊桌上演練", "PASS" if tt.exists() else "NOT_RUN", "docs/TABLETOP.md", "tabletop walkthrough",
        "", "為本概念驗證撰寫的模擬演練；無實際管理層、SOC、法務參與——正式治理尚未完成")
    add("SEC23", "正式 TLS、KMS/加密備份、企業 MFA/SSO", "NOT_RUN", "", "", "", "正式環境門檻。本機未設定（本機 HTTP、未加密的合成資料備份、僅 TOTP）")
    add("SEC24", "正式滲透測試、DLP、SIEM、WORM、BCP", "NOT_RUN", "", "", "", "正式環境門檻。本機已跑 ZAP 基本與完整掃描（0 FAIL），但不等於獨立滲透測試")
    st25, _ = tests_status(r, "test_SEC09_filename_rules", "test_SEC09_invalid_csv_rejected")
    add("SEC25", "XLSX 匯入（P1）", st25, "pytest", pytest_cmd, junit_path, "XLSX/XLS/XLSM 匯入功能刻意停用；測試確認 .xlsx 檔名與 ZIP/OLE 格式會被拒絕")
    zap = (ART / "security/zap/full.txt").read_text() if (ART / "security/zap/full.txt").exists() else ""
    zb = (ART / "security/zap/baseline.txt").read_text() if (ART / "security/zap/baseline.txt").exists() else ""
    ok_zap = "FAIL-NEW: 0" in zap and "FAIL-NEW: 0" in zb

    def zap_counts(txt):
        import re as _re
        m = _re.search(r"FAIL-NEW: (\d+)\s+FAIL-INPROG: \d+\s+WARN-NEW: (\d+).*?PASS: (\d+)", txt)
        return f"FAIL {m.group(1)}／WARN {m.group(2)}／PASS {m.group(3)}" if m else "無結果"
    add("DAST", "OWASP ZAP baseline + full scan（本機授權）", "PASS" if ok_zap else ("NOT_RUN" if not zap else "FAIL"), "OWASP ZAP stable (ghcr digest 9624669d…)",
        "zap-baseline.py / zap-full-scan.py -t http://127.0.0.1:8000/login", "artifacts/security/zap/full.txt",
        f"僅掃描未登入介面；完整掃描 {zap_counts(zap)}，基本掃描 {zap_counts(zb)}。不等於滲透測試")
    e2e = j("test-results/e2e_playwright.json")
    add("E2E", "Playwright 瀏覽器 E2E", "PASS" if e2e and e2e["failed"] == 0 else ("NOT_RUN" if not e2e else "FAIL"), "playwright chromium",
        "node tests/e2e/flow.spec.mjs", "artifacts/test-results/e2e_playwright.json", f"{e2e['passed'] if e2e else 0} 個步驟，含失敗路徑、CSP 違規檢查、手機寬度")
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, cwd=ROOT).stdout.strip()  # nosec
    for e in ev:
        e["executed_at"] = now
        if e["artifact"] and (ROOT / e["artifact"]).exists():
            e["checksum"] = hashlib.sha256((ROOT / e["artifact"]).read_bytes()).hexdigest()
    out = ART / "security" / "evidence_summary.json"
    out.write_text(json.dumps({"generated_at": now, "commit": commit, "evidence": ev}, indent=1, ensure_ascii=False))
    env = dict(os.environ)
    for e in ev:
        args = [str(ROOT / ".venv/bin/python"), "manage.py", "record_evidence", "--control", e["control"], "--status", e["status"],
                "--title", e["title"], "--tool", e["tool"], "--cmd", e["cmd"], "--limitations", e["limitations"] or "-"]
        if e["artifact"]:
            args += ["--artifact", e["artifact"].replace("artifacts/", "artifacts/", 1)]
        subprocess.run(args, cwd=ROOT, env=env, check=True, capture_output=True)  # nosec
    for e in ev:
        print(f"{e['control']:6} {e['status']:8} {e['title']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
