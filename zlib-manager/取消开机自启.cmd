@echo off
chcp 65001 >nul
cd /d "%~dp0"

schtasks /Delete /TN "zlib-manager" /F >nul 2>nul
if %errorlevel%==0 (
  echo 已取消开机自启。
) else (
  echo 没有找到自启任务（可能本来就没设置）。
)
echo.
pause
