# Start Antigravity Chrome Bridge silently in the background (Windows PowerShell)
param(
    [switch]$Foreground
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$ServerScript = Join-Path $Root "bridge\bridge_server.py"
$LogFile = Join-Path $Root "bridge_server.log"

$PythonExe = Join-Path $env:USERPROFILE ".gemini\agent_env\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) {
        $PythonExe = $cmd.Source
    } else {
        throw "Python executable not found."
    }
}

if ($Foreground) {
    & $PythonExe $ServerScript
    exit $LASTEXITCODE
}

& $PythonExe -c @"
import subprocess
log = open(r'$LogFile', 'a', encoding='utf-8')
err = open(r'$(Join-Path $Root "bridge_server.err.log")', 'a', encoding='utf-8')
p = subprocess.Popen(
    [r'$PythonExe', r'$ServerScript'],
    cwd=r'$Root',
    stdin=subprocess.DEVNULL,
    stdout=log,
    stderr=err,
    creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP,
    close_fds=True,
)
print(f'[agy-chrome-bridge] Started in background (PID={p.pid}). Log: $LogFile')
"@
