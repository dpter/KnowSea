# 查看后端运行状态（PowerShell 原生）
# 用法：在 PowerShell 中执行  .\scripts\status.ps1

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$PidFile = Join-Path $Root 'data\uvicorn.pid'
$LogFile = Join-Path $Root 'logs\uvicorn.log'
$Port = 8000

Write-Host '=== 健康探针 ==='
try {
    $r = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/health/live" -TimeoutSec 3 -UseBasicParsing
    Write-Host $r.Content
    Write-Host '状态：运行中' -ForegroundColor Green
} catch {
    Write-Host '状态：未运行'
}

Write-Host ''
Write-Host '=== PID 文件 ==='
if (Test-Path $PidFile) {
    $pid_ = [int](Get-Content $PidFile)
    Write-Host "记录 PID：$pid_"
    $proc = Get-Process -Id $pid_ -ErrorAction SilentlyContinue
    if ($proc) { Write-Host '进程存活：是' } else { Write-Host '进程存活：否（可能是过期 PID）' }
} else {
    Write-Host '无 PID 文件'
}

Write-Host ''
Write-Host '=== 日志尾部 ==='
if (Test-Path $LogFile) { Get-Content $LogFile -Tail 8 } else { Write-Host '无日志文件' }
