param(
    [string]$Python = ""
)

# Native commands write progress logs to stderr; Windows PowerShell 5.1 raises
# NativeCommandError when ErrorActionPreference is Stop, so keep it Continue and
# decide pass/fail from $LASTEXITCODE after explicitly converting stderr lines.
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

function Convert-NativeLine {
    param($Line)
    if ($Line -is [System.Management.Automation.ErrorRecord]) {
        $text = $Line.ToString()
        if ($text -eq "System.Management.Automation.RemoteException") {
            $text = [string]$Line.Exception.Message
            if (-not $text) { return }
        }
        $text
    } else {
        "$Line"
    }
}

function Invoke-NativeChecked {
    param(
        [string]$Label,
        [string]$Exe,
        [string[]]$Arguments
    )
    $lines = @(& $Exe @Arguments 2>&1 | ForEach-Object { Convert-NativeLine $_ })
    $code = $LASTEXITCODE
    if ($lines.Count -gt 0) {
        $lines | ForEach-Object { Write-Host $_ }
    }
    if ($code -ne 0) {
        Write-Host "[check] $Label failed (exit $code)"
        exit $code
    }
}

if (-not $Python -and $env:PYTHON) {
    $Python = $env:PYTHON
}

if (-not $Python) {
    $pyLauncher = Get-Command py -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        $candidateLines = @(& py -3.12 -c "import sys; print(sys.executable)" 2>&1 | ForEach-Object { Convert-NativeLine $_ })
        $pyCode = $LASTEXITCODE
        if ($pyCode -eq 0) {
            $candidate = @($candidateLines | Where-Object { $_ -match "python" } | Select-Object -First 1)
            if ($candidate.Count -gt 0) {
                $Python = ([string]$candidate[0]).Trim()
            }
        }
    }
}

if (-not $Python) {
    $Python = "python"
}

Write-Host "[check] python: $Python"

$dshFiles = @(Get-ChildItem -Path (Join-Path $root "dsh") -Filter "*.py" -File | ForEach-Object { $_.FullName })
$pyCompileArgs = @("-m", "py_compile", (Join-Path $root "agent.py")) + $dshFiles
Invoke-NativeChecked -Label "py_compile" -Exe $Python -Arguments $pyCompileArgs
Write-Host "[check] py_compile: ok"

Invoke-NativeChecked -Label "unittest" -Exe $Python -Arguments @("-m", "unittest", "discover", "-s", "tests")
Write-Host "[check] unittest: ok"

Invoke-NativeChecked -Label "skill_lint" -Exe $Python -Arguments @((Join-Path $root "scripts/skill_lint.py"))
Write-Host "[check] skill_lint: ok"

function Assert-NoGrepMatches {
    param(
        [string]$Label,
        [string]$Pattern,
        [string[]]$Paths
    )
    $output = @(& git grep -nE $Pattern -- @Paths 2>&1 | ForEach-Object { Convert-NativeLine $_ })
    $code = $LASTEXITCODE
    if ($code -eq 0 -and $output.Count -gt 0) {
        $output | ForEach-Object { Write-Host $_ }
        Write-Host "$Label gate failed: forbidden pattern found"
        exit 1
    }
    if ($code -gt 1) {
        $output | ForEach-Object { Write-Host $_ }
        Write-Host "git grep failed with exit code $code"
        exit $code
    }
    Write-Host "[check] ${Label}: clean"
}

Assert-NoGrepMatches "forbidden symbols" "choose_playbooks|_apply_web_route_budget|chosen_playbooks|route_result|require_tool_round" @(".", ":!CHANGELOG.md", ":!scripts/check.ps1", ":!scripts/ci.sh")
Assert-NoGrepMatches "SYSTEM_PROMPT entity names" "Johnson|SPFA|Bellman|parsed_count|BeautifulSoup|index\.json|cmd\.exe|downloads/" @("dsh/prompts.py")
Assert-NoGrepMatches "README stale terms" "JevDecisionLayer|semantic_choice|select_playbooks|reroute_playbooks|research/|probe/|78 项|53/53" @("README.md")

$ruffVersion = @(& $Python -m ruff --version 2>&1 | ForEach-Object { Convert-NativeLine $_ })
if ($LASTEXITCODE -ne 0) {
    if ($ruffVersion.Count -gt 0) {
        $ruffVersion | ForEach-Object { Write-Host $_ }
    }
    Write-Host "[check] ruff is not installed. Install it with: & `"$Python`" -m pip install ruff"
    exit 1
}
Invoke-NativeChecked -Label "ruff" -Exe $Python -Arguments @("-m", "ruff", "check", "dsh", "agent.py", "tests", "scripts", "evals")
Write-Host "[check] ruff: ok"
Write-Host "[check] all passed"