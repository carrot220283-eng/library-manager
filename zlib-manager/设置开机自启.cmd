@echo off
chcp 65001 >nul
cd /d "%~dp0"

rem 让 zlib-manager 在登录 Windows 后自动在后台启动（不开浏览器）
schtasks /Create /TN "zlib-manager" /SC ONLOGON /RL LIMITED /F ^
  /TR "cmd /c cd /d \"%~dp0\" && python zlibui.py --no-browser" >nul

if %errorlevel%==0 (
  echo 已设置开机自启：登录后自动在后台启动，界面仍访问 http://127.0.0.1:8765/
) else (
  echo 设置失败，请右键本文件「以管理员身份运行」再试。
)
echo.
pause
