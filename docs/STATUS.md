# STATUS — CreditLens（2026-11-29，台北時間）

```text
Release status: LOCAL_SYNTHETIC_DEMO_READY
```
**意義**：本機、合成資料、loopback 展示可用。**不是 production-ready**；正式銀行環境門檻（SEC23/SEC24）未執行，見文末。所有數字均來自實際執行的證據檔（`artifacts/`），沒有執行的項目標 `NOT_RUN`。

## 驗收執行環境
Linux 容器（4 CPU）、Python 3.13.18、PostgreSQL 16.15（unix socket，無 TCP）、Docker 29.9.3 / Compose v5.7.1、Chromium（Playwright）。證據為 2026-11-29 第三輪修正後、與本文件同一個 commit 的工作樹上重新執行（測試、E2E、規模比對、靜態掃描、Trivy、容器檢查、備份復原、ZAP；截圖為全新 Docker 安裝）。

## 已完成功能（P0 全部 + P1）

| ID | 功能 | 主要檔案 | 測試證據 |
|---|---|---|---|
| F01 | 登入（Argon2id、節流）、TOTP MFA、RBAC、工作區隔離（FORCE RLS）、稽核 hash chain | `apps/accounts`、`apps/audit`、`apps/core/migrations` | SEC01–05、16、17 |
| F02 | 合成資料（seed=42）、四檔 CSV 匯入 wizard、**外部單檔欄位對應匯入**（UTF-8/Big5、日期/千分位/百分比、值對應、合成代號、轉換紀錄、**個資欄位上傳即移除**（ADR-015））、資料品質、原子發布、版本雜湊 | `apps/datasets`（`mapping.py`） | SEC09–11、`test_financial_fixtures`、`test_field_mapping`（來回轉換後全部指標與原始資料完全一致） |
| F03 | 組合總覽、自動事實摘要、產品走勢、DPD 區間分布、LTV/使用率 | `apps/portfolio`、`apps/analytics/insights.py` | `test_insights`、cross-check |
| F04 | 分群事件率 + Wilson CI + 抑制（最小 n、互補、差分）+ 近 6 月走勢 | `sql/approved/group_event_rate.sql` | M12、SEC13 |
| F05 | Vintage（熱度表 + 組成一致之季別曲線 + CI 篩選）、Roll Rate、Cure、走勢、首期逾期 proxy | `sql/approved/*` | M08–M11 |
| F06 | DBR／償債比、收入與浮動利率壓力 | `dbr_stress.sql`、`finance.py` | M04/M05/F06 |
| F07 | 預警 A1–A4（`rules-2026.11-v4`）、人工覆核、下鑽 | `apps/alerts` | `test_insights`、SEC04 |
| F08 | SQL 工作台：9 個核准模板、唯讀角色、5 秒、1,000 列 | `apps/analytics/engine.py` | SEC06、fuzz |
| F09 | 受控聚合報表：草稿→他人核准→重新驗證+理由→浮水印 CSV、限額 | `apps/reports` | SEC12、SEC13 |
| F10 | 資安中心：證據、告警偵測、稽核查詢、hash chain 驗證、摘要匯出 | `apps/security` | SEC14–22 |
| F11 | XLSX 匯入：**刻意停用**（.xlsx/.xls/.xlsm、ZIP/OLE 一律拒絕） | `importer.py` | SEC25 |
| F12 | UCI 公開資料 Logistic Regression 研究 + **真實資料逾期遷移矩陣**（離線、聚合） | `research/`、`/research` | `test_research_page_is_aggregate_only`、`test_uci_roll_research_*`、MODEL_CARD |

## 測試總覽（`make test`）
- **375 passed、2 skipped、0 failed**，242 秒，覆蓋率 89%（2026-11-29 加入大檔匯入後）。
- 2 個 skipped：「缺漏資料型」變異測試在完全乾淨的資料設定下本來就觀察不到（設計使然）。
- 覆蓋率（`apps/`）：**89%**（見 `artifacts/test-results/coverage.txt`）。核心：finance 100%、engine 99%、importer 97%、summary 96%、stats 95%、audit 95%、csvsafe 94%、rules 93%、insights 90%、authz 88%。

## 金融驗算（Financial validation）

| 指標 | 手算 fixture（期望 = 實際） | 參考實作逐格比對 |
|---|---|---|
| M01–M03 | 4 筆 OPEN：30+ 件數 75%、餘額 90%；90+ 件數 25%、餘額 40%；CLOSED 排除；dpd 缺漏另計；零分母 N/A | 6 種資料設定 × 4 產品 × 2 as_of |
| M04/M05/F06 | DBR 12、償債比 30%；收入 −20% → DBR 15、償債比 37.5%；兩筆貸款不重複；缺漏/0 收入 N/A；+100bps 月付差與 Decimal 公式差 <1e-7；固定利率不重新定價 | 4 種情境 |
| 分期公式 | P=120,000、0%、12 期 → 10,000；P=100,000、12%、12 期 → 8,884.88 | — |
| M08 | M1 25% → M2 50%（恢復不降低累計）；缺月 → 未知；未成熟不產生 | 3 產品 × 2 as_of |
| M09/M10 | 3 筆 CURRENT → CURRENT/30-59/缺資料 各 1/3、列和 100%；終態；無下一期窗口拒絕；Cure 1/3、UNKNOWN 另列 | 4 產品 × 5 觀察月 |
| M11 | 4 筆：可評估 3、事件 1、未知 1；未成熟 1 | 4 產品 × 2 as_of |
| M12 | n=29 抑制、n=30 互補抑制、基準 0 倍數 N/A、Wilson 10/100 = 5.52%–17.44% | 6 維度 × 2 as_of |
| M13 | 收入缺漏 1/2、缺月 1/2、dpd 缺漏 1/3 | 全部列 |
| 時間旅行 | as_of 之後的資料不影響歷史結果 | — |

**規模驗證（50,000 客戶，約 126 萬列）**：5,377 項比對，**0 不一致**（2026-11-29 第三輪修正後重跑，`artifacts/benchmarks/accuracy_scale_50000.json`）。變異測試證明，故意改錯的 SQL 會被比對抓出。

## 資安控制（SEC01–SEC25）

| ID | 狀態 | 證據 | 限制 |
|---|---|---|---|
| SEC01 | PASS | 6 tests + 暴力登入（第 6 次 429；封鎖中正確密碼也拒） | — |
| SEC02 | PASS | 3 tests（MFA 前無資源、錯誤/重放 OTP、復原碼單次） | TOTP 非抗釣魚 |
| SEC03 | PASS | 5 tests（輪替、登出、閒置/絕對逾時、停權、角色異動撤銷） | — |
| SEC04 | PASS | 19 tests（所有路由匿名/角色矩陣、全方法） | — |
| SEC05 | PASS | 8 tests + IDOR 全路由 × 3 角色 × 5 方法 | RLS 不防已控制 app/DB superuser 者 |
| SEC06 | PASS | 14 tests + 3,000 組參數 fuzz | — |
| SEC07 | PASS | 跳脫、CSP、模板無 inline script/style、查詢字串 fuzz | — |
| SEC08 | PASS | CSRF、Origin、無 CORS（含靜態檔）、超大/超多欄位請求 | Referrer-Policy 改 same-origin（ADR-005） |
| SEC09 | PASS | 15 類惡意 CSV + 6,000 筆變異 fuzz + 檔名規則 + 極端日期 | — |
| SEC10 | PASS | 413/列數/欄位長度 | 本機限額非 DDoS 防護 |
| SEC11 | PASS | rollback、暫存清除、PII 整批拒絕、冪等重匯 | — |
| SEC12 | PASS | 角色、他人核准、重新驗證、理由、過期、限額、GET 405 | 無 DLP |
| SEC13 | PASS | 公式注入（含全形/控制字元）5,000 例、抑制、差分防護 | 抑制非完整匿名保證 |
| SEC14 | PASS | 設定/headers/no-store 測試；detect-secrets 7 候選皆非秘密 | loopback 無 TLS（不宣稱） |
| SEC15 | PASS（附條件） | pip-audit 0（app + research）；Bandit 0；Semgrep 0 ERROR（2 WARNING 已判讀，見 `semgrep_triage.md`）；Trivy 可修補 Critical/High = **0**；CycloneDX SBOM（python 13、image） | **Debian 12 上游未修補 CVE：CRITICAL 1、HIGH 34**，判讀不在 app 執行路徑，有補償控制；**僅限本機展示接受**，正式環境前須重評或更換基底 |
| SEC16 | PASS | app 角色 UPDATE/DELETE/TRUNCATE 稽核表被拒；CR/LF 編碼 | — |
| SEC17 | PASS | superuser 竄改被 hash chain 偵測；稽核失敗 → 503 且無資料寫入 | 無外部 WORM 錨定（P2） |
| SEC18 | PASS | 5 人並行 p95 2,368 ms、0 錯誤；讀取第 61 次 429（2026-11-29 重跑） | 單機 4 CPU；非 DDoS 測試 |
| SEC19 | PASS | 備份 0.98 s；隔離還原 + 驗證 2.21 s；列數/指標/schema/稽核鏈一致；損毀備份偵測 | 備份未加密（僅合成資料） |
| SEC20 | PASS | 容器檢查 16/16（非 root、唯讀、cap 0、DNS/HTTP 外連阻擋、DB 無 port、映像無 pip/研究環境）；DB 無 TCP | Docker 層隔離，非正式網段審查 |
| SEC21 | PASS | 合成登入爆量/跨工作區拒絕 → 告警出現在資安中心 | 無 SOC/SIEM |
| SEC22 | PASS | `docs/TABLETOP.md` 四案 | 模擬推演，無經營階層/SOC 參與 |
| SEC23 | **NOT_RUN** | 正式門檻：TLS、KMS/加密備份、企業 MFA/SSO | 本機未配置 |
| SEC24 | **NOT_RUN** | 正式門檻：獨立滲透測試、DLP、SIEM、WORM、BCP | ZAP 掃描不等於滲透測試 |
| SEC25 | PASS | XLSX 功能停用，相關檔案一律拒絕 | — |
| DAST | PASS | OWASP ZAP：baseline 0 FAIL（60 PASS、2 資訊性 WARN）；full/active 0 FAIL、0 WARN（114 PASS） | 僅未登入面 |
| E2E | PASS | Playwright 20/20（含失敗路徑、CSP 違規檢查、手機寬度） | — |

## 效能（設計目標 vs 實測）
| 項目 | 目標 | 實測 |
|---|---|---|
| 單人頁面 p95（10k 客戶） | < 2 s | 最慢 組合總覽 767 ms（新增產品別抑制檢查）；Vintage 664 ms |
| 5 人並行分析 p95 | < 5 s | 2,368 ms（max 2,503 ms），0 個非 200 |
| 聚合查詢 p95（50k 客戶） | < 3 s | Vintage 1,931 ms 最慢；其餘 ≤ 1,221 ms（2026-11-29 第三輪後重跑） |
| 匯入 | 25 MiB 內完成或清楚拒絕 | 10k 客戶（24.8 萬列）約 32 s；50k 客戶約 148 s（測試程式路徑，ADR-009） |

## 已執行命令（皆 exit 0，除另註明）
`make test` · `scripts/accuracy_at_scale.py` · `pip-audit`（app/research）· `bandit` · `semgrep`（2 WARNING）· `trivy image` + CycloneDX · `detect-secrets` · `scripts/container_check.sh` · `zap-baseline.py`/`zap-full-scan.py` · `scripts/backup_restore_test.py` · `scripts/load_test.py` · `node tests/e2e/flow.spec.mjs` · `research/uci_default/run.py` · `scripts/record_all_evidence.py` · `ruff check`（All checks passed）

## 驗證中發現並修正的實際缺陷（1–14 為單項缺陷；15–19 為各輪審查的彙整）
1. `Referrer-Policy: no-referrer` 使 Chromium 送 `Origin: null` → 所有表單 CSRF 失敗（E2E 發現；ADR-005）
2. 速率限制在 HTTP 方法檢查前計數（fuzz 發現）
3. 日期 9999-12-31 造成 500（fuzz 發現）
4. 新匯入資料無統計 → 分析逾時（ADR-003）
5. 靜態檔 wildcard CORS（ZAP 發現）
6. RLS 表不允許 COPY（ADR-002）
7. 單月資料 Roll Rate 頁錯誤頁 → 頁內說明
8. Vintage 季別曲線組成效應造成假性下降 → 只畫到全季成熟 MOB
9. 異常批次篩選以點估計誤選小樣本季別 → 改 Wilson 下限、多 MOB
10. 0 事件群組因浮點誤差被選中
11. 研究流程以 `assert` 做敏感欄位排除檢查（`python -O` 會失效）→ 明確檢查
12. 證據腳本 XML 解析與環境變數決定執行檔（Semgrep ERROR）→ defusedxml、移除環境變數
13. 研究虛擬環境被打包進正式映像，帶回 pip 附帶套件的 HIGH 弱點（Trivy 發現）→ `.dockerignore`，並新增回歸檢查
14. 預警嚴重度僅看倍數，低基準年輕批次被列 HIGH → v2 同時考量絕對差距
15. 程式碼審查（2026-11-28，10 項，全部修正並加回歸測試）：
    - 跨工作區物件 404 未寫稽核 → 補 `access.denied`。
    - `init` 把整個 secrets 目錄設 400，導致重新 seed 失敗 → 只鎖金鑰檔，憑證檔改原子寫入（Docker 實測 init→seed 重跑成功）。
    - 內容個資偵測把 `L100000001` 這類編號誤判為身分證 → 加身分證檢查碼與英數邊界。
    - 欄位數錯誤的列未計入「排除列數」。
    - 管理員重新驗證後導回 POST 專用網址（405）。
    - Roll-rate API 對已抑制（n<30）的列仍回傳合計 → 改為 null。
    - 稽核摘要匯出未要求重新驗證與理由 → 補上，理由寫入稽核。
    - 證據路徑檢查改用 `is_relative_to`。
    - 備份腳本寫死 postgres uid → 改查 `pwd`。
    - 「<30」標籤改讀 `MIN_GROUP_SIZE`。
    - 外部 AI（Codex）交叉審查：**NOT RUN**（OpenAI 帳戶額度用盡，API 回 `insufficient_quota`）。
16. 視覺改版：圖表改用經色盲模擬驗證的 8 色類別色盤（相鄰 CVD ΔE ≥ 11.8）、2px 線、白環資料點、≤4 條直接標示終點值、重點批次加粗、整齊刻度、放大的滑鼠提示熱區；DPD 分布改單一色相深淺；全站卡片、表格、導覽列重新設計（仍無 JS、無 CDN、CSP 不變）。

17. 三組獨立審查（2026-11-29；分析、資安、美編各自唯讀審查原始碼與畫面，所有發現逐項對照程式碼驗證後才修）：
    - **分析（數字正確性）**
      - Vintage／首期逾期：已確認的 30+ 事件在之後缺月時被移出分子分母，使累計率低估。改為事件即吸收狀態，指標版本升為 `m-2026.11-v2`。示範數字 2025-Q4 M10 由 +7.75 pp 更正為 +12.84 pp。
      - 首期逾期：首期到期日只取 as_of 前資料（避免前視）。
      - 小樣本抑制可由合計反推，已全部改為不含被抑制格：Roll Rate 的 Cure 與惡化 KPI、首期逾期合計、壓力測試收入區間（加互補抑制，且原始計數不再輸出）、客群跨產品視角（任一產品視角隱藏的群組，在所有產品視角都隱藏）、Vintage 季別曲線、組合總覽與產品別 DPD（小於 30 戶抑制＋互補）。
      - 預警 `rules-2026.11-v4`：A1 嚴重度補上倍數；A2 基準改合併比率，且每個基準月 n≥30。
      - 外部檔案匯入：
        - 「0.5%」在小數模式被當成 50% → 帶 % 一律除以 100。
        - 千分位格式錯誤（如 1,2,3）改為拒絕。
        - 信用卡使用率只計同時有額度與餘額的卡。
      - 「近 6 月最高逾期」分群：缺月不再視為無逾期（新增「前期資料不完整」）。
    - **資安**（無重大／高風險、無跨工作區越權）
      - 無標題列檔案的第一列若是手機號碼，會成為「欄位名稱」被顯示並存進資料集備註 → 標題列含個資樣式即整份拒絕。
      - 變更密碼可無限次猜舊密碼 → 套用與登入相同的節流並稽核。
      - 匯出速率限制的拒絕被交易回滾、未留稽核 → 改為保留。
      - 切換工作區時清除重新驗證狀態。
      - 匯入批次加列鎖。
      - 上傳、發布、轉換加速率限制。
    - **美編**
      - 圖表終點標籤被截斷 → 依中英文字寬計算留白。
      - X 軸標籤重疊 → 依像素間距、以最新月份為錨點。
      - 15 條線的客群走勢 → 只強調最高群組，其餘灰色並合併圖例。
      - DPD 嚴重度改用一致的橙→紅→深紅。
      - 產品固定配色；產品代碼一律顯示中文。
      - 壓力測試頁新增「基準 → 情境」KPI 與變動 pp，並把表格分成兩張。
      - 預警頁空白狀態說明「尚未評估」或最近評估時間。
      - 每張圖加標題與一句結論（含「信賴區間是否包含基準」）。
      - 對比度不足的文字、熱度格與焦點框修正至 WCAG AA。
      - 資料版本區塊可收合。
      - 研究頁限制改為中文、數字統一 4 位小數。
    - **新增回歸測試**：`tests/integration/test_suppression_leaks.py`、`test_mapping_conversions.py`、`test_financial_fixtures.py`（事件後缺月、歷史分群）、`tests/security/test_review_fixes.py`、`test_sec09_13_data.py`（匯出速率限制稽核）。
    - **未處理（設計選擇，記錄於此）**：稽核員可看到無工作區的全域事件（登入、帳號異動），以便偵測帳號攻擊；稽核員不能看業務資料。

18. 給非專業讀者與統計可信度（2026-11-29）：
    - **主管摘要頁** `/summary`：數字換成「每 100 戶有幾戶」、四個問答卡、重點清單（現在／跟什麼比／白話意思）、「這份摘要不是什麼」。
    - **各分析頁**：新增「白話解讀」（依同一份查詢結果產生）、每張圖的「怎麼看」、表格欄位說明、名詞解釋。
    - **統計檢定**（`apps/analytics/stats.py`，純 Python，以論文／教科書參考值驗證，`tests/unit/test_stats.py`）：
      - 兩比例 z 檢定＋Newcombe 差異 95% CI
      - 卡方齊一性檢定＋Cramér's V
      - Benjamini-Hochberg 多重比較校正
      - Mann-Kendall 趨勢檢定＋Sen 斜率
      - p 管制圖（±3σ、連續 8 點、連續 6 點上升）
      - 套用在主管摘要、組合總覽（管制圖）、客群（每組 q 值、整體卡方）、Vintage（異常批次正式檢定）、Roll Rate（Cure 與惡化比例的 Wilson CI）。
    - **用詞跟隨檢定結果**：不顯著的變化不會寫成「明顯變差」。（當時版本的示範資料：上月→本月 +0.30 pp，p = 0.144；趨勢 p = 0.003。第 19 項改用配對檢定與新資料後的數字見 `docs/DEMO.md`。）
    - **方法說明頁** `/methodology`：指標公式、分子分母、缺漏處理、統計方法公式與解讀、驗證方式、限制。驗證數字直接讀取測試輸出檔。
    - **匯入強化**：
      - 自動判斷編碼、日期格式、千分位、利率單位與月底對齊（附判斷依據）。
      - 「先檢查（不匯入）」試轉報告。
      - 每個錯誤碼附白話意思與修正方式；可下載逐列錯誤清單（不含原始值）。
      - 對應範本（只存欄位名稱與選項；FORCE RLS；`mapping_template`）。
      - 匯入後顯示白話摘要。
    - **繁體中文**：
      - OpenCC 台灣標準檢查所有模板、程式字串與文件，無簡體字。剩餘差異皆為台灣通用寫法（台／臺、占／佔、布／佈）或轉換器誤判（下表→下錶、游標→遊標）。
      - 介面英文改為中文（狀態、決策、角色、帳戶狀態、導覽列、資安證據說明、匯出檔欄位中文名稱）；業界通用縮寫（DPD、DBR、Vintage、MOB、LTV、SQL）保留並附中文說明。
    - **排版自動檢查**（`scripts/layout_audit.mjs`）：19 個頁面 × 1024／1280／1366／1536 寬，檢查容器裁切、儲存格溢出、圖表文字超出邊界、標籤重疊、整頁橫向捲動與導覽列換行。
      - 修正：圖表最後一個月份標籤被截斷；13 個導覽項目在 1280px 換行。
      - 結果：1280px 以上 0 項；1024px 僅資安中心兩張表在卡片內橫向捲動（內容未被遮擋）。

19. 第三輪審查（兩組找碴團隊＋面試官視角，2026-11-29）：
    - **統計方法**：
      - 月對月比較改用 **McNemar 精確檢定**（同一批帳戶前後配對；舊版當成兩個獨立樣本）。示範資料：進入逾期 74、離開 55，p = 0.113。
      - 預期次數 <5 時自動改用 **Fisher 精確檢定**（以 Fisher 品茶例 0.4857 驗證）。
      - 趨勢檢定改用 **Hamed-Rao 自我相關校正**的 Mann-Kendall：p = 0.005。
      - p 管制圖改為 **Phase-I 基準**（前 12 個月，不含本月），避免本月拉高自己的界限。
      - 熱點群組只和**已熟成（帳齡 ≥6）的同產品其他批次**比較，並對全部比較一起做 BH 校正（39 組中只有個人信貸 2025-Q4 顯著）。
    - **指標定義**：`m-2026.11-v3`——首期逾期只計算觀察窗已完整（W2 ≤ as_of）的貸款，避免未成熟貸款壓低比率。
    - **預警規則**：`rules-2026.11-v4`——A2 不比較帳齡 <6 個月的批次（舊版會把新批次的自然熟成誤報為異常）；A2 基準為合併比率且每月 n ≥ 30；A1 嚴重度看倍數。
    - **抑制（差分攻擊）**：全產品檢視中，只要任一單一產品該格為 1–29 筆就隱藏，套用到 Roll Rate、Vintage、首期逾期、季別曲線、預警分群；單一產品檢視不受影響。
    - **合成資料真實度**：視窗前已撥款的貸款有暖身期、每月都有撥款、DSR 與風險相關、房貸金額 40–110 倍月收入、逾期天數依日曆天推進、撥款首月一定有資料。
    - **白話層**：主管摘要依配對檢定結果撰寫；「每 100 個帳戶約有 N 個」；資料缺漏 >1% 時不比較餘額月變動；名詞解釋新增「同一個批次，為什麼各頁數字不同？」（示範資料 8.27%／19.03%／17.87% 的分母與定義差異見 `docs/DEMO.md`）。
    - **資安**：所有被拒絕的請求（AppError）在交易回滾後仍寫入稽核 `request.rejected`；切換工作區時清除重新驗證時間與匯入暫存；改密碼加節流；匯入步驟加 `select_for_update` 與速率限制。
    - **匯入**：上傳時快取自動判斷結果；錯誤說明補齊（BAD_TOKEN、UNKNOWN_COLUMN、HEADER_MISMATCH、MISSING_FILE）；範本儲存時驗證欄位存在於表頭並掃描個資欄名。
    - **安裝**：`首次安裝.bat` 先執行 `docker compose down -v` 清除舊資料，確保雜湊一致。
    - **文件**：`docs/DEMO.md` 重寫（展示前檢查清單、植入訊號揭露、難題問答）；`docs/LEARNING_GUIDE.md`、`docs/SQL_GUIDE.md` 全部數字以全新 Docker 安裝實測更新（資料集雜湊 `d2b00fcf0bc3`）。
    - **排版檢查（全新 Docker 安裝，19 頁 × 4 種寬度）**：1280px 以上 0 項；1024px 有 3 張寬表（Vintage 熱度表 ×2、資料品質熱度表）在卡片內橫向捲動，內容未被遮擋。
    - **外部 AI 意見（Codex）**：`NOT_RUN`——OpenAI API 回應 429 `credit_balance_exhausted`（帳戶額度不足），未取得意見。

20. 資料量擴充與大檔匯入（2026-11-29，見 `docs/SCALE_GUIDE.md`、ADR-016）：
    - **實測**：
      - 10 萬名客戶：5,377 項逐格比對，**0 不一致**；匯入與發布 311 秒；Vintage 查詢 p95 4.3 秒（5 秒上限內）。
      - 100 萬名客戶：10 萬名資料於資料庫內複製 10 份（2,515 萬列），只測查詢成本；10 項分析中 **6 項 `QUERY_TIMEOUT`**，正確性比對 `NOT_RUN`（參考實作記憶體不足）。
    - **發現**：網頁上傳上限（25 MiB／25 萬列）約等於 1.3 萬名客戶 × 18 個月；5 萬名客戶檔（100 MiB、60 萬列）網頁無法匯入。
    - **新增大檔匯入**（`manage.py import_large`、compose `bigimport`、`大檔匯入.bat`）：
      - 與網頁對應匯入相同驗證流程；限額只在該行程放寬、結束即還原。
      - 5 萬名客戶在 Docker：檢查 91 秒、匯入 4 分 15 秒；資料雜湊 `402975aaf638`，與開發機相同。
      - 10 萬名客戶檢查 149 秒、記憶體高峰 5.8 GB。
      - 測試 `tests/integration/test_import_large.py`（10 項）。
    - **5 萬名客戶頁面時間（Docker）**：組合總覽約 7.5 秒最慢，其餘 0.5–4 秒，全部 200。
    - **網頁提示**：超過上限時，錯誤訊息直接指向「大檔匯入.bat」。
    - **大檔匯入容器實測**：uid 10001、根目錄唯讀、CapEff 0、`/import` 唯讀、無外網（Network is unreachable）；`make container-check` 16/16 PASS。

## 剩餘缺口
| 嚴重度 | 項目 | 責任人 | 原因 | 建議處理 |
|---|---|---|---|---|
| 高（正式環境） | SEC23/SEC24 正式門檻 | 銀行資安/IT/法遵 | 本機 PoC 不具條件 | 正式導入時建置 TLS/KMS/IdP/DLP/SIEM/WORM 與獨立滲透測試 |
| 中 | Debian 上游未修補 CVE（1 CRITICAL、34 HIGH） | 專案擁有者 | 尚無上游修補 | 追蹤修補；評估 distroless 或最小化基底 |
| 中 | 備份未加密、非排程 | 專案擁有者 | 本機無 KMS | 正式環境加密 + 異地不可變備份 |
| 低 | A2 對年輕批次的熟成效應 | 風險分析 | **已處理**（`rules-2026.11-v4`：帳齡 <6 個月的批次不與老批次比較） | 正式導入時以 MOB 對齊基準再評估 |
| 低 | 趨勢檢定只有 12 個點 | 風險分析 | 樣本長度限制 | 已採 Hamed-Rao 自我相關校正；結論保守解讀 |
| 低 | UCI 模型低分段校準不佳 | 研究 | 實測發現 | 再校準後於驗證集評估（P2） |
| 中 | 100 萬名客戶規模：6/10 分析逾時 | 專案擁有者 | 單機逐列計算架構 | 匯入時預先彙總、依月份分區、正式資料庫主機；重做全部正確性比對 |
| 低 | 組合總覽頁在 5 萬名客戶時約 7.5 秒 | 專案擁有者 | 一頁約 15 個查詢、無跨請求快取 | 以資料集雜湊為鍵的唯讀結果快取（需安全審查） |
| — | P2 項目（LightGBM、PSI、PDF、SIEM/SSO、ECL、生成式 AI） | — | 不在本次範圍 | — |

## 啟動方式
見 [README](../README.md)「在你自己的電腦上啟動」（Docker 5 個指令）。開發環境：`make setup && make seed && make run`。

No production claims; no fabricated metrics.
