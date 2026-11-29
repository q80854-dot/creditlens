@echo off
chcp 65001 >nul
cd /d "%~dp0"
title CreditLens 首次安裝
echo ================================================
echo  CreditLens 首次安裝（只需執行一次，約 5-10 分鐘）
echo ================================================
docker info >nul 2>&1
if errorlevel 1 (
  echo [錯誤] Docker 尚未啟動。請先開啟 Docker Desktop，等左下角出現 Engine running 後再執行。
  pause
  exit /b 1
)
echo [0/4] 清除舊的展示資料與金鑰（重建乾淨的示範環境；帳號密碼與 MFA 金鑰會重新產生）...
docker compose down -v
echo [1/4] 建置應用程式映像...
docker compose build
if errorlevel 1 goto fail
echo [2/4] 產生隨機金鑰（不會顯示）...
docker compose run --rm init
if errorlevel 1 goto fail
echo [3/4] 啟動資料庫與網站...
docker compose up -d
if errorlevel 1 goto fail
echo [4/4] 匯入合成示範資料（約 1-3 分鐘）...
docker compose run --rm seed
if errorlevel 1 goto fail
echo.
echo 安裝完成！之後每次展示請雙擊「啟動展示.bat」。
echo.
docker compose run --rm creds
start "" http://127.0.0.1:8000/login
pause
exit /b 0
:fail
echo.
echo [錯誤] 上一個步驟失敗。請把這個視窗截圖給開發者。
pause
exit /b 1
