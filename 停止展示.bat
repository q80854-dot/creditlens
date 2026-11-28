@echo off
chcp 65001 >nul
cd /d "%~dp0"
title CreditLens 停止展示
docker compose down
echo 已停止（資料保留，下次雙擊「啟動展示.bat」即可）。
pause
