@echo off
chcp 65001 >nul
cd /d "%~dp0"
title CreditLens 啟動展示
docker info >nul 2>&1
if errorlevel 1 (
  echo [錯誤] Docker 尚未啟動。請先開啟 Docker Desktop，等左下角出現 Engine running 後再執行。
  pause
  exit /b 1
)
echo 啟動資料庫與網站...
docker compose up -d
if errorlevel 1 goto fail
echo 等待網站就緒（最多約 2 分鐘）...
set /a N=0
:wait
set CODE=000
for /f %%c in ('curl.exe -s -o nul -w "%%{http_code}" http://127.0.0.1:8000/login 2^>nul') do set CODE=%%c
if "%CODE%"=="200" goto ready
set /a N+=1
if %N% GEQ 60 goto fail
timeout /t 2 /nobreak >nul
goto wait
:ready
echo 網站已就緒：http://127.0.0.1:8000/login
start "" http://127.0.0.1:8000/login
echo.
docker compose run --rm creds
echo.
echo 提示：MFA 驗證碼每 30 秒更新；需要新的驗證碼時再雙擊一次本檔即可（不影響已登入的畫面）。
pause
exit /b 0
:fail
echo.
echo [錯誤] 網站沒有正常啟動。請執行 docker compose ps -a 並把畫面截圖給開發者。
pause
exit /b 1
