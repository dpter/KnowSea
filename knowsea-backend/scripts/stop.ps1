# 停止知海 KnowSea 后端（杀掉 --reload 的整条进程链）
# 用法：在 PowerShell 中执行  .\scripts\stop.ps1
$ErrorActionPreference = 'SilentlyContinue'

$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$PidFile = Join-Path $Root 'data\uvicorn.pid'
$Port = 8000

$pids = @()
if (Test-Path $PidFile) { $pids += [int](Get-Content $PidFile) }
$listeners = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
foreach ($l in $listeners) { $pids += $l.OwningProcess }
$pids = $pids | Where-Object { $_ -gt 0 } | Select-Object -Unique

if (-not $pids) {
    Write-Host '没有发现正在运行的后端进程。'
    Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
    exit 0
}

foreach ($p in $pids) {
    $proc = Get-Process -Id $p -ErrorAction SilentlyContinue
    if ($proc) {
        Write-Host "结束进程 $p ($($proc.ProcessName)) ..."
        # /T 连同子进程一起杀，正是 --reload 进程链需要的
        & taskkill /PID $p /T /F 2>$null | Out-Null
    }
}

Remove-Item $PidFile -Force -ErrorAction SilentlyContinue

$ok = $false
for ($i = 0; $i -lt 10; $i++) {
    Start-Sleep -Seconds 1
    $s = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    if (-not $s) { $ok = $true; break }
}

if ($ok) {
    Write-Host "后端已停止，端口 $Port 已释放。" -ForegroundColor Green
} else {
    Write-Host "警告：端口 $Port 仍有进程监听，请手动检查。" -ForegroundColor Red
    exit 1
}
