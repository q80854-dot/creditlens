# CreditLens — 消費金融授信資料分析與資安治理平台（研究 PoC）

> **獨立金融科技作品集／銀行情境研究 PoC。** 僅使用程式產生的**合成資料**；非任何銀行委託或正式系統、非自動授信工具，不做個人授信決策或評分。未使用任何銀行之商標、內部資料或系統。
> 狀態與證據：[`docs/STATUS.md`](docs/STATUS.md)　·　展示腳本：[`docs/DEMO.md`](docs/DEMO.md)　·　規格：[`docs/SPEC.md`](docs/SPEC.md)

給非資料專業讀者：**主管摘要**一頁看懂（每個數字換成「每 100 戶有幾戶」、附比較基準與白話意思）、每張圖附「怎麼看」、名詞解釋；結論經**統計檢定**把關（兩比例 z 檢定與 Newcombe 區間、卡方與 Cramér's V、Benjamini-Hochberg 多重比較校正、Mann-Kendall 趨勢、p 管制圖），公式與驗證方式見系統內「方法說明」頁。

主要內容：可重現的授信組合分析（Vintage、Roll Rate、DPD、Cure、首期逾期 proxy、DBR／償債比壓力測試、群組事件率與 Wilson 信賴區間、資料品質），加上可驗證的資料安全（MFA、RBAC、PostgreSQL FORCE RLS、核准 SQL 模板、append-only 稽核 hash chain、受控聚合匯出、資安證據中心）。

---

## 在你自己的電腦上啟動（建議：Docker，費用 0）

網站只會在**你的電腦本機**運作，網址 `http://127.0.0.1:8000`；其他人或網際網路都連不到，這是刻意的安全設計。

### 事前準備（只需做一次）

1. **安裝 Docker Desktop**
   - 下載：<https://www.docker.com/products/docker-desktop/>（macOS 請依晶片選 Apple Silicon 或 Intel；Windows 依安裝程式指示啟用 WSL 2）。
   - 安裝後**開啟 Docker Desktop**，等左下角顯示 *Engine running*。
   - 建議在 Docker Desktop → Settings → Resources 給至少 **4 GB 記憶體**。
   - 授權：個人或小型組織使用免費；大型企業商業使用需付費授權（以 Docker 官網條款為準）。
2. **取得程式碼**（擇一）
   - **不想裝 Git**：登入 GitHub → 開啟本 repo → 左上分支選 `claude/creditlens-p0` → 綠色 **Code** → **Download ZIP** → 解壓縮。
   - **使用 Git**：`git clone -b claude/creditlens-p0 https://github.com/q80854-dot/creditlens.git`
3. 開啟終端機：macOS 用「終端機（Terminal）」；Windows 用「PowerShell」。用 `cd` 進入解壓縮或 clone 後的 `creditlens` 資料夾（裡面有 `compose.yaml`）。

### 啟動（第一次約 5–10 分鐘，之後約 30 秒）

依序執行以下 5 個指令，每個等它完成再下一個：

```bash
docker compose build
```

```bash
docker compose run --rm init
```

```bash
docker compose up -d
```

```bash
docker compose run --rm seed
```

```bash
docker compose run --rm creds
```

各步驟用途：
1. `build`：建立應用程式映像；依賴套件以雜湊驗證。
2. `init`：在 Docker volume 內產生**隨機**金鑰與資料庫密碼；不會顯示，也不會存到你的資料夾。
3. `up -d`：啟動資料庫、執行資料庫遷移、啟動網站。
4. `seed`：匯入合成示範資料（1 萬名虛構客戶、seed=42），建立示範帳號，並載入開發環境的驗證證據摘要。
5. `creds`：在**你的終端機**顯示示範帳號密碼，以及 MFA 帳號目前的 6 位數驗證碼。

接著用瀏覽器開啟 **<http://127.0.0.1:8000/login>**。

### Windows：雙擊就能用（建議）

資料夾內有三個檔案，在檔案總管**雙擊**即可（需先開好 Docker Desktop）：

| 檔案 | 用途 |
|---|---|
| `首次安裝.bat` | 第一次使用：自動完成 build → init → up → seed，最後打開登入頁並顯示帳號 |
| `啟動展示.bat` | 每次展示：啟動網站、等就緒、**自動打開瀏覽器**、顯示帳號密碼與目前的 MFA 驗證碼（約 30 秒） |
| `停止展示.bat` | 展示結束：停止網站（資料保留） |
| `SQL練習.bat` | 開啟**唯讀** SQL 練習視窗（搭配 [docs/SQL_GUIDE.md](docs/SQL_GUIDE.md)） |
| `大檔匯入.bat` | 匯入超過網頁上限的大檔（約 1.3 萬～10 萬名客戶）：把 CSV 放進 `large_import` 資料夾後雙擊；先檢查、確認後才匯入（說明見 [docs/SCALE_GUIDE.md](docs/SCALE_GUIDE.md)） |

若 Windows 跳出「Windows 已保護您的電腦」，按「其他資訊」→「仍要執行」（這是本機下載檔案的一般提示）。

### 示範帳號

| 帳號 | 角色 | 可以做什麼 |
|---|---|---|
| `analyst_a` | Analyst | 組合分析、匯入合成資料、SQL 工作台、建立報表草稿 |
| `reviewer_a` | Risk Reviewer | 檢視分析、覆核預警、核准並匯出聚合報表（需重新驗證） |
| `auditor_a` | Security Auditor（需 MFA） | 資安中心、稽核事件、hash chain 驗證；**看不到**業務資料 |
| `admin` | System Admin（需 MFA） | 帳號與權限管理；**看不到**業務資料 |
| `analyst_b` | Analyst（另一個工作區） | 用來示範跨工作區隔離 |

MFA 帳號登入時，執行 `docker compose run --rm creds` 取得**當下**的 6 位數驗證碼（每 30 秒更新）；或把顯示的 MFA 金鑰加入手機驗證器 App（如 Google Authenticator）。

### 日常操作

| 目的 | 指令 |
|---|---|
| 停止（保留資料） | `docker compose down` |
| 再次啟動 | `docker compose up -d` |
| 查看帳號／驗證碼 | `docker compose run --rm creds` |
| **完全清除**（資料庫、金鑰都刪除，回到初始狀態） | `docker compose down -v`，然後重做上面 2–5 步 |

### Windows 特別注意（實際安裝時遇到的問題）

- **「Virtual Machine Platform is not enabled」/ 安裝失敗**：安裝檔需「以系統管理員身分執行」並選 **All-users installation**；或在**系統管理員** PowerShell 執行 `Enable-WindowsOptionalFeature -Online -FeatureName VirtualMachinePlatform` 後重新開機。
- **錯誤 14098「元件存放區已損毀」**：先以系統管理員執行 `DISM /Online /Cleanup-Image /RestoreHealth`（執行期間勿點擊視窗，否則會被「選取」模式暫停）；仍不行則用「設定 → 系統 → 復原 → 使用 Windows Update 修正問題」。
- **找不到資料夾**：桌面可能被 OneDrive 或其他磁碟（例如 `D:\...\Desktop`）接管。最簡單的方法：在檔案總管開啟含有 `compose.yaml` 的資料夾，於網址列輸入 `powershell` 按 Enter。
- **指令要一個一個執行**：等前一個出現新的 `PS ...>` 提示再輸入下一個；在前一個還在跑時預先輸入的指令可能被吃掉。
- **瀏覽器顯示 `ERR_CONNECTION_REFUSED`**：用 `docker compose ps -a` 檢查；清單為空代表還沒執行 `docker compose up -d`。
- 實測（前一版產生器）：Windows 11 + Docker Desktop 4.100.1 產生的資料集雜湊與 Linux 開發環境完全相同（seed=42 可跨平台重現）。目前版本在 Linux 的雜湊為 `d2b00fcf0bc3…`；Windows 上請自行比對「資料集」頁的雜湊（本版尚未在 Windows 重測）。

### 常見問題

- `Cannot connect to the Docker daemon`：Docker Desktop 尚未啟動。
- `port is already allocated`：8000 埠被占用，先關閉使用 8000 的程式。
- 登入顯示「嘗試次數過多」：登入節流正常運作（5 次失敗／5 分鐘，指數退避）；等候後重試。
- 閒置 15 分鐘或登入超過 8 小時會自動登出（安全設計）。

---

## 開發環境（Linux；本 repo 的測試與證據在此產生）

```bash
make setup && make seed && make run
```

完整測試與證據：`make test`、`make scale`、`make security`、`make backup-test`、`make e2e`、`make evidence`。指令說明見 `Makefile`。

## 架構摘要

- Django 5.2 LTS 單體 + PostgreSQL 16；無 CDN、無前端 JavaScript；圖表為伺服器端 SVG（CSP `script-src 'self'`）。
- DB 角色分離：migration owner／runtime app（無 DDL、無 BYPASSRLS）／analytics 唯讀（只能讀 `analytics.*` 檢視、5 秒 timeout）／backup。
- 業務表 FORCE RLS；缺 workspace context = 看不到任何列；應用層仍逐一驗權。
- 只能執行 `sql/approved/` 的核准模板；參數走固定清單 + 綁定參數。
- 所有指標以獨立 Python 參考實作逐格交叉驗證（多 seed、含 50,000 客戶規模）。

## 文件

| 文件 | 內容 |
|---|---|
| [docs/LEARNING_GUIDE.md](docs/LEARNING_GUIDE.md) | **使用教學（從零開始）**：啟動、各頁怎麼看、統計觀念、自我測驗 |
| [docs/SCALE_GUIDE.md](docs/SCALE_GUIDE.md) | **資料量變大時**：5 萬、10 萬、100 萬名客戶能不能分析（白話說明＋實測數字＋大檔匯入步驟） |
| [docs/STATUS.md](docs/STATUS.md) | 發布狀態、功能、金融驗算、SEC01–SEC25、效能、剩餘缺口 |
| [docs/DEMO.md](docs/DEMO.md) | 5–8 分鐘面試展示腳本 |
| [docs/SQL_GUIDE.md](docs/SQL_GUIDE.md) | SQL 面試準備：用本專案資料學核心語法、陷阱、常見題目（附實際執行結果） |
| [docs/practice/README.md](docs/practice/README.md) | 面試官遞檔案時的現場測試練習 |
| [docs/DATA_DICTIONARY.md](docs/DATA_DICTIONARY.md) | 資料表、CSV 合約、指標定義 M01–M13 |
| [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md) | STRIDE、DFD、信任邊界 |
| [docs/SECURITY_RUNBOOK.md](docs/SECURITY_RUNBOOK.md)、[docs/TABLETOP.md](docs/TABLETOP.md) | 事故應變與桌上演練 |
| [docs/COMPLIANCE_MAP.md](docs/COMPLIANCE_MAP.md) | 法規與資安措施對照（非法律意見） |
| [docs/API.md](docs/API.md) | `/api/v1` 端點 |
| [docs/ADR.md](docs/ADR.md) | 偏離規格之決策紀錄 |
| [docs/MODEL_CARD.md](docs/MODEL_CARD.md) | P1 公開資料研究模型卡 |

## 資料來源與授權

- 合成資料：`apps/datasets/synthetic.py` 產生，固定 seed，**非實證資料**。
- 公開研究資料（P1）：UCI *Default of Credit Card Clients*，CC BY 4.0，Yeh, I-C. (2009), doi:10.24432/C55S3H。原始檔不納入 repo；僅提交聚合結果。
