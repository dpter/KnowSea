# 启动知海 KnowSea 后端（PowerShell 原生，后台运行 + 自动探活）
# 用法：在 PowerShell 中执行  .\scripts\start.ps1
$ErrorActionPreference = 'Stop'

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Python = Join-Path $Root 'knowsea\Scripts\python.exe'
$PidFile = Join-Path $Root 'data\uvicorn.pid'
$LogFile = Join-Path $Root 'logs\uvicorn.log'
$ErrLog = Join-Path $Root 'logs\uvicorn.err.log'
$Port = 8000

if (-not (Test-Path $Python)) {
    Write-Host '找不到虚拟环境 Python，请先执行：uv venv knowsea --python 3.12' -ForegroundColor Red
    exit 1
}

New-Item -ItemType Directory -Force -Path (Split-Path $PidFile), (Split-Path $LogFile) | Out-Null

if (Test-Path $PidFile) {
    $oldPid = [int](Get-Content $PidFile)
    $oldProc = Get-Process -Id $oldPid -ErrorAction SilentlyContinue
    if ($oldProc -and $oldProc.ProcessName -like 'python*') {
        Write-Host "后端已在运行（PID $oldPid）。如需重启请先执行 .\scripts\stop.ps1"
        exit 0
    }
}

$listener = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($listener) {
    Write-Host "端口 $Port 已被占用，请先执行 .\scripts\stop.ps1" -ForegroundColor Red
    exit 1
}

# The launcher must check the same interpreter it will use for Uvicorn.
& $Python -c 'from langgraph.graph import StateGraph' 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host '当前 KnowSea 虚拟环境无法导入 LangGraph，请先同步后端依赖：' -ForegroundColor Red
    Write-Host '  uv pip install --python .\knowsea\Scripts\python.exe -r requirements.txt'
    exit 1
}

# stdout/stderr 不能重定向到同一文件，分开写
$proc = Start-Process -FilePath $Python `
    -ArgumentList '-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', "$Port", '--reload' `
    -WorkingDirectory $Root -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput $LogFile -RedirectStandardError $ErrLog
$proc.Id | Set-Content $PidFile

Write-Host "正在启动后端（PID $($proc.Id)）..."
$ok = $false
for ($i = 0; $i -lt 30; $i++) {
    Start-Sleep -Seconds 1
    try {
        $r = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/health/live" -TimeoutSec 2 -UseBasicParsing
        if ($r.StatusCode -eq 200) { $ok = $true; break }
    } catch { }
}

if ($ok) {
    Write-Host '启动成功：' -ForegroundColor Green
    Write-Host "  接口文档  http://127.0.0.1:$Port/docs"
    Write-Host "  健康检查  http://127.0.0.1:$Port/health/live"
    Write-Host "  运行日志  $LogFile"
} else {
    Write-Host "启动超时，请查看日志：$LogFile" -ForegroundColor Red
    exit 1
}
