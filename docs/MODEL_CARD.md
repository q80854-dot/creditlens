# Model Card — UCI 違約資料 Logistic Regression（P1 研究 benchmark）

| 項目 | 內容 |
|---|---|
| 用途 | 作品集研究：展示資料探勘/統計建模流程與正確的評估方法。**非授信決策、非評分模型**；不用於 CreditLens 合成組合資料，亦不與其混訓 |
| 資料 | UCI Default of Credit Card Clients（id 350），台灣 2005 年、30,000 筆、單一期間橫斷面；CC BY 4.0；出處：Yeh, I-C. (2009), UCI MLR, doi:10.24432/C55S3H |
| 完整性 | zip SHA-256 `56c885f8…a727602`（UCI 未公布官方 checksum，首次下載值固定，不符即拒絕）；zip 僅允許單一 .xls、大小與壓縮比限制、記憶體內讀取 |
| 標籤 | `default payment next month`（資料集既有） |
| 特徵 | 19 項：LIMIT_BAL、PAY_1..PAY_6、BILL_AMT1..6、PAY_AMT1..6 |
| 排除 | ID、SEX、EDUCATION、MARRIAGE、AGE（識別碼與敏感/代理特徵） |
| 方法 | median impute → StandardScaler → LogisticRegression(L2)；stratified 60/20/20、seed=42；前處理只在 train fit；C 只依 validation 選（0.01）；test 只評估一次 |
| 結果（test，實測） | ROC-AUC 0.7067（bootstrap 95% CI 0.6887–0.7248）、PR-AUC 0.4918（基準 0.2212）、Brier 0.1471（基準 0.1723）、log loss 0.4720（基準 0.5284）、KS 0.3693、前 10% lift 3.08× |
| 重現 | `make research`（`.venv-research`、`requirements-research.lock` 雜湊鎖定）；結果 `research/results/uci_logreg.json` 含 commit、版本與時間 |
| 校準（實測發現） | 低分段明顯低估：最低十分位平均預測 4.46%，實際違約率 13.83%；中段亦有偏差。排序能力（AUC 0.707）中等，**機率值不可直接當作違約機率使用**，需再校準（如 isotonic/Platt）並於驗證集評估 |
| 限制 | 2005 年歷史資料，無法代表任何現行銀行組合；無時間切分可驗證跨期外推；係數為關聯非因果；未做公平性評估（需正式授權之治理流程）；不輸出個人分數或 SHAP 個案 |
| 未做（P2） | LightGBM 比較、PSI 漂移監控、群組解釋 |
