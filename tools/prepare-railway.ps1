<#
.SYNOPSIS
    Builds the Railway upload directory: a copy of the repo plus the plain state
    archive exported from the Actions cache, unpacked into seed/.

.DESCRIPTION
    The staging copy is disposable. It exists because the first Railway deploy has
    to carry sessions, subs.json and the ledger inside the build context; every
    deploy after that boots from the volume and ignores seed/.

.EXAMPLE
    gh run download -n state-plain -D migrate
    powershell -File tools\prepare-railway.ps1
#>
[CmdletBinding()]
param(
    [string]$StateArchive = "migrate\state.tar.gz",
    [string]$Staging = "staging",
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
$archive = if ([IO.Path]::IsPathRooted($StateArchive)) { $StateArchive } else { Join-Path $repo $StateArchive }
$stage = if ([IO.Path]::IsPathRooted($Staging)) { $Staging } else { Join-Path $repo $Staging }

if (-not (Test-Path -LiteralPath $archive)) {
    throw "state archive not found: $archive (run: gh run download <run-id> -n state-plain -D migrate)"
}
if (Test-Path -LiteralPath $stage) {
    if (-not $Force) { throw "staging already exists: $stage (use -Force to rebuild)" }
    Remove-Item -LiteralPath $stage -Recurse -Force
}

robocopy $repo $stage /E /XD .git __pycache__ seed logs sessions .venv staging /XF .env *.pyc state.enc state.tar.gz sessions_export.tar.gz /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { throw "robocopy failed with $LASTEXITCODE" }

foreach ($required in @("Dockerfile", "docker-entrypoint.sh", "railway.json", ".railwayignore")) {
    if (-not (Test-Path -LiteralPath (Join-Path $stage $required))) {
        throw "staging is missing $required - check .gitignore and robocopy filters"
    }
}

$seed = Join-Path $stage "seed"
New-Item -ItemType Directory -Path $seed -Force | Out-Null
tar -xzf $archive -C $seed
if ($LASTEXITCODE -ne 0) { throw "tar failed with $LASTEXITCODE" }

# .gitignore is for git; the Railway build context has to carry the seed
$ignore = Join-Path $stage ".gitignore"
$lines = Get-Content -LiteralPath $ignore | Where-Object { $_ -ne "seed/" -and $_ -ne "staging/" }
Set-Content -LiteralPath $ignore -Value $lines -Encoding ASCII

$sessionFiles = @(Get-ChildItem -LiteralPath (Join-Path $seed "sessions") -Filter *.session -ErrorAction SilentlyContinue)
$bytes = (Get-ChildItem -LiteralPath $seed -Recurse -File | Measure-Object -Property Length -Sum).Sum
$sizeMb = if ($bytes) { $bytes / 1MB } else { 0 }

"staging : $stage"
"seed    : {0} sessions, {1:N2} MB" -f $sessionFiles.Count, $sizeMb
"next    : cd '$stage'"
"          railway init -n arch-v3"
"          railway add -s arch-v3"
"          railway up -s arch-v3"
