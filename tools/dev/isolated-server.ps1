<#
.SYNOPSIS
    Start or stop a throwaway DecaPrint server for manual UI checks.

.DESCRIPTION
    Copies .github/ci/e2econfig into an isolated basedir and runs
    "python -m octoprint -b <basedir> serve --host 127.0.0.1 --port <port>".
    The instance has the virtual printer enabled, CSRF and the rate limiter
    disabled, and the admin/test account from the e2e fixtures.

    State is recorded in <basedir>/.server.json; -Stop reads it and terminates
    exactly that process. The script refuses to reuse a listening port or to
    delete a directory it did not create.

.EXAMPLE
    .\tools\dev\isolated-server.ps1 -Port 5101
    # http://127.0.0.1:5101/  admin / test

.EXAMPLE
    .\tools\dev\isolated-server.ps1 -Port 5101 -Stop
#>
param(
    [int]$Port = 5101,
    [string]$Basedir,
    [string]$Python = "python",
    [switch]$Stop,
    [switch]$Keep
)

$ErrorActionPreference = "Stop"
$repo = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path

if (-not $Basedir) {
    $Basedir = Join-Path (Join-Path $env:TEMP "decaprint-isolated") "port-$Port"
}
$Basedir = [IO.Path]::GetFullPath($Basedir)
$stateFile = Join-Path $Basedir ".server.json"

function Test-PortInUse {
    param([int]$Port)
    try {
        $client = [System.Net.Sockets.TcpClient]::new()
        $client.Connect("127.0.0.1", $Port)
        $client.Close()
        return $true
    } catch {
        return $false
    }
}

if ($Stop) {
    if (-not (Test-Path $stateFile)) {
        throw "No server state at $stateFile; nothing to stop."
    }
    $state = Get-Content $stateFile -Raw | ConvertFrom-Json
    $process = Get-Process -Id $state.pid -ErrorAction SilentlyContinue
    if ($process) {
        Stop-Process -Id $state.pid -Force
        Start-Sleep -Seconds 1
    }
    if (-not $Keep) {
        Remove-Item -Recurse -Force $Basedir
    }
    "stopped pid=$($state.pid) port=$($state.port)"
    exit 0
}

if (Test-PortInUse $Port) {
    throw "Port $Port is already in use; choose another port or stop that process."
}
if (Test-Path $stateFile) {
    $state = Get-Content $stateFile -Raw | ConvertFrom-Json
    if (Get-Process -Id $state.pid -ErrorAction SilentlyContinue) {
        throw "A server is already running for this basedir (pid $($state.pid)). Use -Stop first."
    }
    Remove-Item $stateFile -Force
}
if ((Test-Path $Basedir) -and -not (Test-Path $stateFile)) {
    if ((Get-ChildItem $Basedir -Force | Measure-Object).Count -gt 0) {
        throw "$Basedir is not empty and was not created by this script; refusing to touch it."
    }
}

New-Item -ItemType Directory -Force -Path $Basedir | Out-Null
Copy-Item -Recurse -Force (Join-Path $repo ".github\ci\e2econfig\*") $Basedir

$env:PYTHONPATH = Join-Path $repo "src"
$outLog = Join-Path $Basedir "server.out.log"
$errLog = Join-Path $Basedir "server.err.log"
$process = Start-Process -FilePath $Python `
    -ArgumentList @("-m", "octoprint", "-b", $Basedir, "serve", "--host", "127.0.0.1", "--port", "$Port") `
    -PassThru -RedirectStandardOutput $outLog -RedirectStandardError $errLog

$url = "http://127.0.0.1:$Port"
$ready = $false
for ($i = 0; $i -lt 60; $i++) {
    Start-Sleep -Seconds 1
    if ($process.HasExited) { break }
    try {
        $response = Invoke-WebRequest -UseBasicParsing "$url/online.txt" -TimeoutSec 2
        if ($response.StatusCode -eq 200) { $ready = $true; break }
    } catch {
        try {
            $response = Invoke-WebRequest -UseBasicParsing "$url/" -TimeoutSec 2
            if ($response.StatusCode -eq 200) { $ready = $true; break }
        } catch { }
    }
}

if (-not $ready) {
    if (-not $process.HasExited) { Stop-Process -Id $process.Id -Force }
    Get-Content $errLog -Tail 20 -ErrorAction SilentlyContinue
    throw "Server did not become ready; see $outLog and $errLog"
}

@{
    pid      = $process.Id
    port     = $Port
    basedir  = $Basedir
    url      = $url
    username = "admin"
    password = "test"
    started  = (Get-Date).ToString("o")
} | ConvertTo-Json | Set-Content -Encoding utf8 $stateFile

"serving $url  (admin / test)  basedir=$Basedir  pid=$($process.Id)"
