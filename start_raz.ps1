$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location "$Root\backend"

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "已生成默认配置文件 backend\.env，如需接入腾讯云/阿里云百炼密钥请编辑该文件。" -ForegroundColor Yellow
}

& ".\.venv\Scripts\python.exe" "run_https.py"
