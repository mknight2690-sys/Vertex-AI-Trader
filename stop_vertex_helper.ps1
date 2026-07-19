$ErrorActionPreference = 'Continue'
$pidFile = Join-Path $env:TEMP 'vertex-ai-trader.pid'
if (Test-Path $pidFile) {
  $procId = (Get-Content $pidFile -Raw).Trim()
  if ($procId -match '^\d+$') {
    try {
      Stop-Process -Id ([int]$procId) -Force -ErrorAction Stop
      Remove-Item $pidFile -Force -ErrorAction Ignore
      Write-Output "Killed PID $procId from pid file."
    } catch {
      Remove-Item $pidFile -Force -ErrorAction Ignore
      Write-Output "PID file stale; cleaned."
    }
  } else {
    Remove-Item $pidFile -Force -ErrorAction Ignore
  }
}
$procs = Get-CimInstance Win32_Process -Filter "name='python.exe'" | Where-Object { $_.CommandLine -like '*run_agent.py*' }
$killed = 0
foreach ($p in $procs) {
  try {
    Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop
    Write-Output "Killed VERTEX process $($p.ProcessId)"
    $killed++
  } catch {
    Write-Output "Failed to kill VERTEX process $($p.ProcessId): $_"
  }
}
if ($killed -eq 0) {
  Write-Output 'No VERTEX process found.'
}
