<#
.SYNOPSIS
  Start the local V2 stack: incident ingest, media gateway, API and dashboard.

.DESCRIPTION
  Runs four local processes and waits until each one is listening:

    ingest   http://127.0.0.1:8001   app.incident_ingestion
    gateway  http://127.0.0.1:8445   media_gateway.preview_service
    api      http://127.0.0.1:8000   app.main
    web      http://127.0.0.1:8443   vite dev server (proxies /api to the API)

  State (SQLite database, gateway token, camera bindings, detector artifacts and
  evidence) lives under -StateRoot and is never committed to git.

.PARAMETER StateRoot
  Folder with demo.sqlite, ingest.token, bindings.json and (optionally) models/.
  Defaults to backend-v2\.local.

.PARAMETER PythonExe
  Interpreter that has backend-v2 requirements installed. Defaults to
  backend-v2\.venv\Scripts\python.exe, then "python".

.PARAMETER DefaultModel
  Approved detector artifact used when no model is selected in the dashboard.
  Defaults to <StateRoot>\finalboss-raw.onnx.

.EXAMPLE
  .\scripts\start-v2.ps1 -StateRoot D:\ppe-state

.NOTES
  Use .\scripts\stop-v2.ps1 to stop the four services.
#>
[CmdletBinding()]
param(
  [string]$StateRoot = '',
  [string]$PythonExe = '',
  [string]$DefaultModel = ''
)

$ErrorActionPreference = 'Stop'

$repo = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $repo 'backend-v2'
$frontend = Join-Path $repo 'frontend-v2'
if (-not $StateRoot) { $StateRoot = Join-Path $backend '.local' }

if (-not $PythonExe) {
  $venv = Join-Path $backend '.venv\Scripts\python.exe'
  $PythonExe = if (Test-Path $venv) { $venv } else { 'python' }
}
if (-not $DefaultModel) { $DefaultModel = Join-Path $StateRoot 'finalboss-raw.onnx' }

& $PythonExe -c "import fastapi, uvicorn, sqlalchemy" 2>$null
if ($LASTEXITCODE -ne 0) {
  throw "Interpreter '$PythonExe' is missing backend dependencies. Create backend-v2\.venv, install the requirements and/or pass -PythonExe."
}
Write-Output "preflight ok: $PythonExe"

$db = Join-Path $StateRoot 'demo.sqlite'
$tokenFile = Join-Path $StateRoot 'ingest.token'
$bindings = Join-Path $StateRoot 'bindings.json'
$evidence = Join-Path $StateRoot 'evidence'
$modelDir = Join-Path $StateRoot 'models'
$logDir = Join-Path $StateRoot 'logs'

foreach ($path in @($db, $tokenFile, $bindings)) {
  if (-not (Test-Path $path)) {
    throw "Missing required state file: $path`nSee docs/V2_LOCAL_STACK.md for how to create the local state folder."
  }
}
New-Item -ItemType Directory -Force -Path $evidence, $modelDir, $logDir | Out-Null

Write-Output "state root ok: $StateRoot"
& (Join-Path $PSScriptRoot 'stop-v2.ps1') -Quiet
Write-Output 'previous services cleared'

$settingsFile = Join-Path $backend 'detector-settings.json'
$common = @{
  DATABASE_URL = 'sqlite+pysqlite:///' + $db.Replace('\', '/')
  APP_ENV = 'development'
  PYTHONPATH = $backend
  CORS_ORIGINS = '["http://127.0.0.1:8443","http://localhost:8443"]'
  ENABLE_API_DOCS = 'true'
  MEDIA_BINDINGS_FILE = $bindings
  MEDIA_GATEWAY_TOKEN_FILE = $tokenFile
  MEDIA_GATEWAY_ORIGIN = 'http://127.0.0.1:8445'
  PPE_RTSP_TRANSPORT = 'tcp'
  DETECTION_ENABLED = 'true'
  DETECTION_SOURCE = 'gateway'
  DETECTION_GATEWAY_ORIGIN = 'http://127.0.0.1:8445'
  DETECTION_GATEWAY_TOKEN_FILE = $tokenFile
  DETECTION_MODEL_PATH = $DefaultModel
  DETECTION_MODEL_DIR = $modelDir
  MODEL_ARTIFACT_NAMESPACE = 'local'
  DETECTION_INGEST_URL = 'http://127.0.0.1:8001'
  DETECTION_INGEST_TOKEN_FILE = $tokenFile
  DETECTION_EVIDENCE_DIR = $evidence
  DETECTION_PYTHON = $PythonExe
  DETECTION_LOG_FILE = (Join-Path $logDir 'detection.log')
  DETECTOR_SETTINGS_FILE = $settingsFile
  INCIDENT_INGESTION_TOKEN_FILE = $tokenFile
}

function Start-ServiceProcess {
  param([string[]]$Arguments, [string]$Name, [int]$Port)

  $saved = @{}
  foreach ($item in $common.GetEnumerator()) {
    $saved[$item.Key] = [Environment]::GetEnvironmentVariable($item.Key)
    [Environment]::SetEnvironmentVariable($item.Key, $item.Value, 'Process')
  }
  try {
    $process = Start-Process -FilePath $PythonExe -ArgumentList $Arguments -WorkingDirectory $backend `
      -RedirectStandardOutput (Join-Path $logDir "$Name.out") `
      -RedirectStandardError (Join-Path $logDir "$Name.err") -PassThru -WindowStyle Hidden
  } finally {
    foreach ($key in $common.Keys) { [Environment]::SetEnvironmentVariable($key, $saved[$key], 'Process') }
  }

  for ($i = 1; $i -le 40; $i++) {
    Start-Sleep -Milliseconds 500
    if (Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction SilentlyContinue) {
      Write-Output ("  {0,-8} pid={1}  http://127.0.0.1:{2}" -f $Name, $process.Id, $Port)
      return
    }
  }
  throw "$Name did not listen on port $Port. Check $logDir\$Name.err"
}

Write-Output "Starting V2 stack (state: $StateRoot)"
Start-ServiceProcess -Name 'ingest' -Port 8001 `
  -Arguments @('-m', 'uvicorn', 'app.incident_ingestion:from_environment', '--factory', '--host', '127.0.0.1', '--port', '8001')
Start-ServiceProcess -Name 'gateway' -Port 8445 `
  -Arguments @('-m', 'uvicorn', 'media_gateway.preview_service:from_environment', '--factory', '--host', '127.0.0.1', '--port', '8445')
Start-ServiceProcess -Name 'api' -Port 8000 `
  -Arguments @('-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8000')

$vite = Join-Path $frontend 'node_modules\.bin\vite.CMD'
if (-not (Test-Path $vite)) { throw "Missing Vite: $vite (run 'npm install' in frontend-v2)" }
$env:PORT = '8443'
$env:PPE_DEV_SERVER_HOST = '127.0.0.1'
$web = Start-Process -FilePath $vite -ArgumentList '--host', '127.0.0.1', '--port', '8443', '--strictPort' `
  -WorkingDirectory $frontend -RedirectStandardOutput (Join-Path $logDir 'web.out') `
  -RedirectStandardError (Join-Path $logDir 'web.err') -PassThru -WindowStyle Hidden
for ($i = 1; $i -le 40; $i++) {
  Start-Sleep -Milliseconds 500
  if (Get-NetTCPConnection -State Listen -LocalPort 8443 -ErrorAction SilentlyContinue) { break }
  if ($i -eq 40) { throw "Vite did not listen on 8443. Check $logDir\web.err" }
}
Write-Output ("  {0,-8} pid={1}  http://127.0.0.1:8443" -f 'web', $web.Id)

Write-Output ''
Write-Output 'Dashboard : http://127.0.0.1:8443/#live'
Write-Output 'API docs  : http://127.0.0.1:8000/docs'
Write-Output "Logs      : $logDir"
Write-Output 'Stop      : .\scripts\stop-v2.ps1'