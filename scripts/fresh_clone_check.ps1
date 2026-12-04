<#
.SYNOPSIS
  Copy the working tree to a temp folder, install, build and test there (SPEC 10.3, NFR-1).

.DESCRIPTION
  Skeleton. Stops at the first failing step. Requires `python` on PATH and the `relate` CLI
  (default install folder is added to PATH below). Does not use git, so uncommitted work is
  checked too; once the repo is committed, replace the copy step with `git clone`.

  TODO: also run `check` and start/probe the server once those exist (SPEC 10.3).
#>
$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("shipset-fresh-" + [guid]::NewGuid().ToString('N'))

$relateDir = Join-Path $env:LOCALAPPDATA 'Programs\relate'
if (Test-Path $relateDir) { $env:PATH = "$relateDir;$env:PATH" }

function Invoke-Step {
    param([string]$Name, [scriptblock]$Command)
    Write-Host "==> $Name"
    & $Command
    if ($LASTEXITCODE -ne 0) {
        throw "Step failed ($Name), exit code $LASTEXITCODE"
    }
}

try {
    Write-Host "Copying $repo to $tmp (excluding .venv, .git, caches)"
    New-Item -ItemType Directory -Path $tmp | Out-Null
    & robocopy $repo $tmp /E /NFL /NDL /NJH /NJS /NP /XD .venv .git __pycache__ .pytest_cache .ruff_cache | Out-Null
    # robocopy exit codes 0-7 mean success
    if ($LASTEXITCODE -ge 8) { throw "robocopy failed with exit code $LASTEXITCODE" }
    $global:LASTEXITCODE = 0

    Push-Location $tmp
    Invoke-Step 'create venv' { python -m venv .venv }
    $py = Join-Path $tmp '.venv\Scripts\python.exe'
    Invoke-Step 'install dependencies' { & $py -m pip install -q -r requirements-dev.txt }
    Invoke-Step 'python -m shipset build' { & $py -m shipset build }
    Invoke-Step 'pytest -q' { & $py -m pytest -q }
    Invoke-Step 'relate read-only query on data/store' {
        relate -d data/store --read-only --json -c "MATCH (n) RETURN count(n) AS n"
    }
    Write-Host 'Fresh clone check passed.'
}
finally {
    Pop-Location -ErrorAction SilentlyContinue
    if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue }
}
