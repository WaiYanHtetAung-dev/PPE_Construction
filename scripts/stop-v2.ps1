<#
.SYNOPSIS
  Stop the local V2 stack started by start-v2.ps1.

.DESCRIPTION
  Stops whatever is listening on the four stack ports (8001 ingest, 8445 media
  gateway, 8000 API, 8443 dashboard). Stopping the API also stops the detection
  workers it supervises. Ports are used instead of process names, so partially
  started or orphaned runs are cleaned up too.

.PARAMETER Quiet
  Suppress the summary lines.

.EXAMPLE
  .\scripts\stop-v2.ps1
#>
[CmdletBinding()]
param([switch]$Quiet)

$ports = 8000, 8001, 8443, 8445
$stopped = @()

$listeners = & "$env:SystemRoot\System32\netstat.exe" -ano -p TCP 2>$null |
  Where-Object { $_ -match 'LISTENING' }

foreach ($port in $ports) {
  $owners = $listeners |
    Where-Object { $_ -match (":{0}\s" -f $port) } |
    ForEach-Object { ($_ -split '\s+')[-1] } |
    Sort-Object -Unique
  foreach ($owner in $owners) {
    if (-not $owner -or $owner -eq '0') { continue }
    & "$env:SystemRoot\System32\taskkill.exe" /PID $owner /F 2>&1 | Out-Null
    $stopped += "port $port pid $owner"
  }
}

if (-not $Quiet) {
  if ($stopped.Count) {
    Write-Output 'Stopped:'
    $stopped | ForEach-Object { Write-Output "  $_" }
  } else {
    Write-Output 'Nothing was running on ports 8000, 8001, 8443, 8445.'
  }
}