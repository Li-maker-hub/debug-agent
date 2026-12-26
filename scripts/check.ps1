param(
    [string]$Python = ""
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

if (-not $Python -and $env:PYTHON) {
    $Python = $env:PYTHON
}

if (-not $Python) {
    $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        $candidate = & py -3.12 -c "import sys; print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $candidate) {
            $Python = ($candidate | Select-Object -First 1).Trim()
        }
    }
}

if (-not $Python) {
    $Python = "python"
}

Write-Host "[check] python: $Python"

$dshFiles = @(Get-ChildItem -Path (Join-Path $root "dsh") -Filter "*.py" -File | ForEach-Object { $_.FullName })
& $Python -m py_compile (Join-Path $root "agent.py") @dshFiles
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Host "[check] py_compile: ok"

& $Python -m unittest discover -s tests
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Host "[check] unittest: ok"

& $Python (Join-Path $root "scripts/skill_lint.py")
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Host "[check] skill_lint: ok"

function Assert-NoGrepMatches {
    param(
        [string]$Label,
        [string]$Pattern,
        [string[]]$Paths
    )
    $output = & git grep -nE $Pattern -- @Paths 2>$null
    $code = $LASTEXITCODE
    if ($code -eq 0 -and $output) {
        $output | ForEach-Object { Write-Host $_ }
        Write-Error "$Label gate failed: forbidden pattern found"
        exit 1
    }
    if ($code -gt 1) {
        Write-Error "git grep failed with exit code $code"
        exit $code
    }
    Write-Host "[check] ${Label}: clean"
}

Assert-NoGrepMatches "forbidden symbols" "choose_playbooks|_apply_web_route_budget|chosen_playbooks|route_result|require_tool_round" @(".", ":!CHANGELOG.md", ":!scripts/check.ps1")
Assert-NoGrepMatches "SYSTEM_PROMPT entity names" "Johnson|SPFA|Bellman|parsed_count|BeautifulSoup|index\.json|cmd\.exe|downloads/" @("dsh/prompts.py")
Assert-NoGrepMatches "README stale terms" "JevDecisionLayer|semantic_choice|select_playbooks|reroute_playbooks|research/|probe/|78 项|53/53" @("README.md")

& $Python -m ruff --version *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Host "[check] ruff is not installed. Install it with: & `"$Python`" -m pip install ruff"
    exit 1
}
& $Python -m ruff check dsh agent.py tests scripts evals
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Host "[check] ruff: ok"
Write-Host "[check] all passed"