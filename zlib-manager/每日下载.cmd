@echo off
chcp 65001 >nul
cd /d "%~dp0"
python zlibbook.py run
echo.
echo ======== 完成，按任意键关闭 ========
pause >nul
