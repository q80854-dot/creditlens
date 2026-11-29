@echo off
chcp 65001 >nul
cd /d "%~dp0"
title CreditLens 大檔匯入
echo ======================================================================
echo  CreditLens 大檔匯入（超過網頁上限 25 MiB／25 萬列的檔案）
echo  - 先把 CSV 放進 large_import 資料夾（只放合成或公開資料）
echo  - 會先「檢查」：顯示欄位對應、可匯入列數、錯誤原因；確認後才匯入
echo  - 與網頁匯入相同的驗證：個資欄位自動移除、整份驗證、稽核紀錄
echo  - 5 萬名客戶約需 4 分鐘、3 GB 記憶體
echo ======================================================================
docker info >nul 2>&1
if errorlevel 1 (
  echo [錯誤] Docker 尚未啟動。請先開啟 Docker Desktop。
  pause
  exit /b 1
)
if not exist large_import mkdir large_import
echo.
echo large_import 資料夾中的 CSV 檔案：
dir /b large_import\*.csv 2>nul
if errorlevel 1 (
  echo   （沒有 CSV 檔。請把檔案放進 large_import 資料夾後再執行。）
  pause
  exit /b 1
)
echo.
set "FILE="
set /p FILE=請輸入檔名（例如 data.csv）： 
if "%FILE%"=="" exit /b 1
set "ACCOUNT=analyst_a"
set /p ACCOUNT=分析師帳號（直接按 Enter = analyst_a）： 
echo.
echo [1/2] 檢查中（不會匯入任何資料）...
docker compose run --rm -T bigimport check "%FILE%" --user %ACCOUNT%
if errorlevel 1 (
  echo.
  echo 檢查未通過，沒有匯入。請依上方「怎麼修」處理後再試。
  echo 若只有少數列有錯，可在命令列加上 --exclude-invalid-rows 排除錯誤列（資料集會標註為部分匯入）。
  pause
  exit /b 1
)
echo.
choice /C YN /M "確定要匯入嗎"
if errorlevel 2 exit /b 0
set "NAME="
set /p NAME=資料集名稱（英數、空白、- 或 _，例如 interview 50k）： 
echo.
echo [2/2] 匯入中，請勿關閉視窗...
docker compose run --rm -T bigimport import "%FILE%" --user %ACCOUNT% --name "%NAME%"
if errorlevel 1 (
  echo 匯入失敗，請看上方訊息。
  pause
  exit /b 1
)
echo.
echo 完成。請到網站「資料集」頁按「選用」這個資料集，再看「主管摘要」。
pause
