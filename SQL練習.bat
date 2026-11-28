@echo off
chcp 65001 >nul
cd /d "%~dp0"
title CreditLens SQL 練習（唯讀）
echo ======================================================================
echo  CreditLens SQL 練習視窗（本機合成資料、唯讀模式：無法修改或刪除資料）
echo  - 每個查詢以分號 ; 結尾，按 Enter 執行
echo  - 結果太長時按 q 離開分頁；輸入 \q 離開本視窗
echo  - 題目與答案：docs\SQL_GUIDE.md、docs\sql_practice.sql
echo  注意：這是本機學習用的管理者唯讀連線；系統裡的分析人員只能用「核准模板」。
echo ======================================================================
docker compose exec -u postgres -e PGOPTIONS="-c default_transaction_read_only=on" -e PGCLIENTENCODING=UTF8 db psql -d creditlens
pause
