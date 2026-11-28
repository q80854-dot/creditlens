# API（同源、session 認證；`/api/v1`）

所有端點：需登入（含 MFA 完成）、HTTP 方法先檢查、工作區成員資格與角色每次驗證、RLS context、每使用者讀取 60 次/分（429 + Retry-After）、`Cache-Control: no-store`。錯誤格式 `{code, message, request_id}`，不含 stack trace／SQL／路徑。跨工作區物件一律 404。未提供 OpenAPI 公開頁。

| 方法 | 路徑 | 角色 | 參數（固定清單） | 回傳 |
|---|---|---|---|---|
| GET | `/api/v1/portfolio` | Analyst, Reviewer | product, as_of | 月度 M01–M03 |
| GET | `/api/v1/segments` | Analyst, Reviewer | dimension, product, as_of | M12（已抑制） |
| GET | `/api/v1/vintage` | Analyst, Reviewer | product, as_of | M08（抑制格計數為 null） |
| GET | `/api/v1/roll-rate` | Analyst, Reviewer | product, obs_month | M09/M10 |
| GET | `/api/v1/stress` | Analyst, Reviewer | income_shock∈{0,10,20,30}, rate_shock∈{0,100,200}, as_of | M04/M05/F06 |
| GET | `/api/v1/sql/templates` | Analyst, Reviewer | — | 核准模板清單 |
| GET | `/api/v1/imports` | Analyst, Reviewer | — | 匯入批次狀態（無原始值） |
| GET | `/api/v1/alerts` | Analyst, Reviewer | — | 群組預警（聚合證據） |
| GET | `/api/v1/reports` | Analyst, Reviewer | — | 報表中繼資料（不含內容） |
| GET | `/api/v1/security/evidence` | Security Auditor, System Admin | — | 控制證據 |

狀態變更（匯入、預警評估/覆核、報表建立/核准/下載、帳號管理）僅透過 CSRF 保護之 POST 表單；下載需重新驗證、理由、限額 5 次/時。
