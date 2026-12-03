@echo off
chcp 65001 >nul
cd /d "%~dp0backend"
if not exist ".env" (
    copy ".env.example" ".env" >nul
)
echo 正在启动 RAZ 绘本听读乐园 HTTPS 服务，请保持此窗口开启...
".venv\Scripts\python.exe" "run_https.py"
pause
