param(
    [string]$Source = 'https://github.com/thphuc06/neo4j_hackathon',
    [string]$Python = 'python'
)
$ErrorActionPreference = 'Stop'
$tmpRoot = [IO.Path]::GetFullPath([IO.Path]::GetTempPath())
$tmp = Join-Path $tmpRoot ("shipset-fresh-" + [guid]::NewGuid().ToString('N'))
$clone = Join-Path $tmp 'repo'
$server = $null
$originalPath = $env:PATH
$originalTemp = $env:TEMP
$originalTmp = $env:TMP
$pushed = $false
if ($env:LOCALAPPDATA) {
    $relateDir = Join-Path $env:LOCALAPPDATA 'Programs\relate'
    if (Test-Path $relateDir) { $env:PATH = "$relateDir;$env:PATH" }
}
function Step([string]$Name, [scriptblock]$Command) {
    Write-Host "==> $Name"
    & $Command
    if ($LASTEXITCODE -ne 0) { throw "$Name failed with exit code $LASTEXITCODE" }
}
try {
    New-Item -ItemType Directory -Path $tmp | Out-Null
    $scratch = Join-Path $tmp "scratch"
    New-Item -ItemType Directory -Path $scratch | Out-Null
    $env:TEMP = $scratch
    $env:TMP = $scratch
    Step 'clone' { git clone --quiet -- $Source $clone }
    Push-Location $clone; $pushed = $true
    Step 'revision' { git log -1 --format='%H %s' }
    Step 'create venv' { & $Python -m venv .venv }
    $py = Join-Path $clone '.venv\Scripts\python.exe'
    Step 'install runtime dependencies' { & $py -m pip install -r requirements.txt }
    Write-Host '==> query committed store before build'
    $query = & relate -d data/store --read-only --json -c 'MATCH (s:Shipment) RETURN count(s) AS n'
    if ($LASTEXITCODE -ne 0) { throw 'Relate query failed' }
    $rows = ($query | Out-String | ConvertFrom-Json).data
    if ($rows.Count -ne 1 -or $rows[0].n -ne 6) { throw "Expected six shipments: $query" }
    Write-Host '==> serve committed store before build'
    $port = & $py -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1]); s.close()'
    if ($LASTEXITCODE -ne 0) { throw 'Could not select a port' }
    $server = Start-Process -FilePath $py -ArgumentList '-m','shipset','serve','--no-browser','--port',$port -WorkingDirectory $clone -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $tmp 'server.out') -RedirectStandardError (Join-Path $tmp 'server.err')
    $url = "http://127.0.0.1:$port"
    $ready = $false
    for ($i = 0; $i -lt 100; $i++) {
        if ($server.HasExited) { throw "Server exited early: $(Get-Content (Join-Path $tmp 'server.err') -Raw)" }
        try { $health = Invoke-RestMethod "$url/api/health" -TimeoutSec 1; $ready = $true; break } catch { Start-Sleep -Milliseconds 200 }
    }
    if (-not $ready) { throw 'Server did not become ready' }
    if ($health.status -ne "ok" -or $health.engine_version -ne "1.5.0") { throw "Unexpected health response: $($health | ConvertTo-Json -Compress)" }
    $page = Invoke-WebRequest "$url/" -TimeoutSec 5 -UseBasicParsing
    if ($page.StatusCode -ne 200 -or $page.Content -notmatch '<html') { throw 'Page probe failed' }
    $shipments = Invoke-RestMethod "$url/api/shipments" -TimeoutSec 5
    if (@($shipments).Count -ne 6) { throw "Expected six shipments, got $($shipments.Count)" }
    Stop-Process -Id $server.Id -Force; $server.WaitForExit(); $server = $null
    Step 'install development dependencies' { & $py -m pip install -r requirements-dev.txt }
    Step 'build first time' { & $py -m shipset build }
    $hash = (Get-FileHash data/store/graph.json -Algorithm SHA256).Hash
    Step 'build second time' { & $py -m shipset build }
    if ((Get-FileHash data/store/graph.json -Algorithm SHA256).Hash -ne $hash) { throw 'Rebuild is not deterministic' }
    Write-Host '==> check planted findings (exit 1 expected)'
    $findings = & $py -m shipset check --json | Out-String
    if ($LASTEXITCODE -ne 1) { throw "Expected check exit 1, got $LASTEXITCODE" }
    $parsed = $findings | ConvertFrom-Json
    if (@($parsed).Count -ne 4) { throw "Expected four findings: $findings" }
    Step 'evaluate' { & $py -m shipset evaluate }
    Step 'pytest' { & $py -m pytest -q }
    Step 'ruff' { & $py -m ruff check . }
    $status = git status --porcelain
    if ($LASTEXITCODE -ne 0 -or $status) { throw "Clone is not clean after rebuild: $status" }
    Write-Host 'Fresh clone check passed.'
}
finally {
    if ($server -and -not $server.HasExited) { Stop-Process -Id $server.Id -Force; $server.WaitForExit() }
    if ($pushed) { Pop-Location }
    $env:PATH = $originalPath
    $env:TEMP = $originalTemp
    $env:TMP = $originalTmp
    $resolved = [IO.Path]::GetFullPath($tmp)
    $prefix = [IO.Path]::GetFullPath($tmpRoot).TrimEnd('\', '/') + [IO.Path]::DirectorySeparatorChar
    if (-not $resolved.StartsWith($prefix, [StringComparison]::OrdinalIgnoreCase) -or [IO.Path]::GetFileName($resolved) -notmatch '^shipset-fresh-[0-9a-f]{32}$') { throw "Unsafe cleanup path: $resolved" }
    if (Test-Path -LiteralPath $resolved) { Remove-Item -LiteralPath $resolved -Recurse -Force }
}
