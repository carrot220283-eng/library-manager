@echo off
chcp 65001 >nul
cd /d "%~dp0"

rem 已经在跑就只开浏览器
netstat -ano | findstr /R /C:":8765 .*LISTENING" >nul
if %errorlevel%==0 (
  echo 服务已在运行：http://127.0.0.1:8765/
  start "" http://127.0.0.1:8765/
  timeout /t 2 >nul
  exit /b
)

rem 2 秒后再开浏览器，等 Python 把端口起来
start "" /b cmd /c "timeout /t 2 >nul & start "" http://127.0.0.1:8765/"
python zlibui.py --no-browser
echo.
echo 服务已停止。按任意键关闭窗口。
pause >nul
