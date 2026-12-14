# Install the session-handoff skill on Windows as a self-contained personal
# skill so it is available in EVERY project for this user. No repo dependency.
#
# From a local checkout:   .\install.ps1 [-Force]
# One-liner (Windows PowerShell 5.1+):
#   irm https://raw.githubusercontent.com/Gordon-Gan-Jiang/codex-session-handoff/main/install.ps1 | iex
[CmdletBinding()]
param(
    [ValidateSet("codex", "agents")]
    [string]$Scope = "codex",
    [switch]$NoTests,
    [switch]$Uninstall,
    [switch]$Force,
    [Alias("h")]
    [switch]$Help
)

$ErrorActionPreference = "Stop"

# `irm ... | iex` runs in the user's shell: never call `exit` there, or the
# console window would close. Only file invocations return real exit codes.
$RunningFromFile = [bool]$PSCommandPath

try { [Console]::OutputEncoding = New-Object -TypeName System.Text.UTF8Encoding -ArgumentList $false } catch { }

$RepoSlug = if ($env:SESSION_HANDOFF_REPO) { $env:SESSION_HANDOFF_REPO } else { "Gordon-Gan-Jiang/codex-session-handoff" }
$Ref = if ($env:SESSION_HANDOFF_REF) { $env:SESSION_HANDOFF_REF } else { "main" }

$Repo = $PSScriptRoot
if (-not $Repo -and $MyInvocation.MyCommand.Path) {
    $Repo = Split-Path -Parent $MyInvocation.MyCommand.Path
}

function Show-Usage {
    @'
Usage: .\install.ps1 [options]
       irm https://raw.githubusercontent.com/Gordon-Gan-Jiang/codex-session-handoff/main/install.ps1 | iex
       & ([scriptblock]::Create((irm .../install.ps1))) -Force

  -Scope codex|agents   where to install (default: codex -> %USERPROFILE%\.codex\skills)
  -NoTests              skip copying tests/ (smaller bundle)
  -Uninstall            remove the installed skill
  -Force                overwrite an existing install
  -Help                 show this help

Env:
  CODEX_HOME            codex home (default: %USERPROFILE%\.codex)
  PYTHON                path to python.exe (optional)
  SESSION_HANDOFF_REPO  GitHub owner/repo (default: Gordon-Gan-Jiang/codex-session-handoff)
  SESSION_HANDOFF_REF   branch, tag or commit (default: main)

If PowerShell blocks scripts, run:
  powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1

After install, open a NEW Codex session (or restart the app) so the skill index
reloads, then type:  $session-handoff
'@ | Write-Host
}

function Fail {
    param(
        [string]$Message,
        [int]$Code = 1
    )
    [Console]::Error.WriteLine($Message)
    if ($RunningFromFile) { exit $Code }
    throw $Message
}

function Find-Python {
    $candidates = @()
    if ($env:PYTHON) {
        $candidates += @{ Exe = $env:PYTHON; Args = @() }
    }
    $candidates += @{ Exe = "py"; Args = @("-3") }
    $candidates += @{ Exe = "python"; Args = @() }
    $candidates += @{ Exe = "python3"; Args = @() }
    $probe = "import sys; raise SystemExit(0 if sys.version_info >= (3, 8) else 1)"
    foreach ($cand in $candidates) {
        $cmd = Get-Command $cand.Exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if (-not $cmd) { continue }
        try {
            $cmdArgs = @($cand.Args) + @("-c", $probe)
            & $cmd.Path @cmdArgs *> $null
            if ($LASTEXITCODE -eq 0) {
                return @{ Exe = $cmd.Path; Args = @($cand.Args) }
            }
        } catch { }
    }
    return $null
}

if ($Help) {
    Show-Usage
    if ($RunningFromFile) { exit 0 }
    return
}

$UserHome = $HOME
if (-not $UserHome) { $UserHome = $env:USERPROFILE }
if (-not $UserHome) { Fail "error: cannot determine user home directory" 1 }

if ($env:CODEX_HOME) {
    $CodexHome = $env:CODEX_HOME
} else {
    $CodexHome = Join-Path $UserHome ".codex"
}

if ($Scope -eq "agents") {
    $Root = Join-Path (Join-Path $UserHome ".agents") "skills"
} else {
    $Root = Join-Path $CodexHome "skills"
}
$Dest = Join-Path $Root "session-handoff"

if ($Uninstall) {
    if (Test-Path -LiteralPath $Dest) {
        Remove-Item -LiteralPath $Dest -Recurse -Force
        Write-Host "removed: $Dest"
    } else {
        Write-Host "not installed: $Dest"
    }
    if ($RunningFromFile) { exit 0 }
    return
}

# Local checkout when the script sits next to the repo; otherwise bootstrap
# from a GitHub archive zip (branch, tag or commit). Running a one-liner through
# `irm ... | iex` leaves $PSScriptRoot empty, so it always takes this path.
$BootstrapDir = $null
$SkillFile = $null
if ($Repo) {
    $candidate = Join-Path $Repo "skills\session-handoff\SKILL.md"
    if (Test-Path -LiteralPath $candidate -PathType Leaf) { $SkillFile = $candidate }
}
if (-not $SkillFile) {
    try { [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12 } catch { }
    $BootstrapDir = Join-Path ([System.IO.Path]::GetTempPath()) ("session-handoff-" + [guid]::NewGuid().ToString("N"))
    [System.IO.Directory]::CreateDirectory($BootstrapDir) | Out-Null
    $zipUrl = "https://github.com/$RepoSlug/archive/$Ref.zip"
    $zipPath = Join-Path $BootstrapDir "repo.zip"
    Write-Host "downloading: $zipUrl"
    $oldProgress = $ProgressPreference
    try {
        $ProgressPreference = "SilentlyContinue"
        Invoke-WebRequest -Uri $zipUrl -OutFile $zipPath -UseBasicParsing
    } catch {
        $ProgressPreference = $oldProgress
        Remove-Item -LiteralPath $BootstrapDir -Recurse -Force -ErrorAction SilentlyContinue
        Fail ("error: failed to download {0} ({1})" -f $zipUrl, $_.Exception.Message) 1
    }
    $ProgressPreference = $oldProgress
    try {
        Expand-Archive -LiteralPath $zipPath -DestinationPath $BootstrapDir -Force
    } catch {
        Remove-Item -LiteralPath $BootstrapDir -Recurse -Force -ErrorAction SilentlyContinue
        Fail ("error: failed to extract {0} ({1})" -f $zipPath, $_.Exception.Message) 1
    }
    $extracted = Get-ChildItem -LiteralPath $BootstrapDir -Directory | Select-Object -First 1
    if (-not $extracted) {
        Remove-Item -LiteralPath $BootstrapDir -Recurse -Force -ErrorAction SilentlyContinue
        Fail "error: unexpected archive layout from $zipUrl" 1
    }
    $Repo = $extracted.FullName
    $SkillFile = Join-Path $Repo "skills\session-handoff\SKILL.md"
}
if (-not (Test-Path -LiteralPath $SkillFile -PathType Leaf)) {
    Fail "error: skills\session-handoff\SKILL.md not found (run from the repo or use the one-liner)" 1
}

# Resolve Python before touching an existing install, so a missing interpreter
# does not destroy a working copy.
$Python = Find-Python
if ($null -eq $Python) {
    Fail "error: Python 3.8+ not found; install Python 3 or set PYTHON to python.exe" 1
}

if (Test-Path -LiteralPath $Dest) {
    if (-not $Force) {
        Fail "already exists: $Dest (use -Force to overwrite)" 1
    }
    Remove-Item -LiteralPath $Dest -Recurse -Force
}

$ScriptsDst = Join-Path $Dest "scripts"
$LibDst = Join-Path $Dest "lib\session_handoff"
foreach ($dir in @($Dest, $ScriptsDst, $LibDst)) {
    [System.IO.Directory]::CreateDirectory($dir) | Out-Null
}

Copy-Item -LiteralPath $SkillFile -Destination (Join-Path $Dest "SKILL.md") -Force
Copy-Item -LiteralPath (Join-Path $Repo "README.md") -Destination (Join-Path $Dest "README.md") -Force
Copy-Item -Path (Join-Path $Repo "src\session_handoff\*") -Destination $LibDst -Recurse -Force

# Strip caches so the installed bundle is clean.
Get-ChildItem -LiteralPath $LibDst -Recurse -Directory -Filter "__pycache__" -ErrorAction SilentlyContinue |
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
Get-ChildItem -LiteralPath $LibDst -Recurse -File -Filter "*.pyc" -ErrorAction SilentlyContinue |
    Remove-Item -Force -ErrorAction SilentlyContinue

foreach ($name in @("collect_handoff.py", "handoff.py", "eval_quality.py")) {
    Copy-Item -LiteralPath (Join-Path $Repo "scripts\$name") -Destination (Join-Path $ScriptsDst $name) -Force
}

if (-not $NoTests) {
    $TestsDst = Join-Path $Dest "tests"
    [System.IO.Directory]::CreateDirectory($TestsDst) | Out-Null
    Copy-Item -Path (Join-Path $Repo "tests\*.py") -Destination $TestsDst -Force
}

if ($BootstrapDir) {
    Remove-Item -LiteralPath $BootstrapDir -Recurse -Force -ErrorAction SilentlyContinue
    $BootstrapDir = $null
}

Write-Host "installed: $Dest"

$oldPythonPath = $env:PYTHONPATH
$oldPythonUtf8 = $env:PYTHONUTF8
$oldPythonIoEncoding = $env:PYTHONIOENCODING
$oldEap = $ErrorActionPreference
$failed = $false
$tempFiles = @()

try {
    $env:PYTHONPATH = "lib"
    $env:PYTHONUTF8 = "1"
    $env:PYTHONIOENCODING = "utf-8"
    Push-Location -LiteralPath $Dest
    try {
        # Native tools write progress to stderr; do not let that become a
        # terminating error while capturing their output.
        $ErrorActionPreference = "Continue"

        if (-not $NoTests) {
            $log = Join-Path ([System.IO.Path]::GetTempPath()) ("sh_install_test_" + [guid]::NewGuid().ToString("N") + ".log")
            $tempFiles += $log
            $cmdArgs = @($Python.Args) + @("-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py")
            & $Python.Exe @cmdArgs *> $log
            $code = $LASTEXITCODE
            $text = ""
            if (Test-Path -LiteralPath $log) {
                $text = [string](Get-Content -LiteralPath $log -Raw -Encoding UTF8 -ErrorAction SilentlyContinue)
            }
            if ($code -eq 0) {
                $m = [regex]::Match($text, "Ran (\d+) tests")
                $count = if ($m.Success) { $m.Groups[1].Value } else { "?" }
                Write-Host "self-check tests: OK ($count tests)"
            } else {
                Write-Host "self-check tests: FAIL"
                ($text -split "\r?\n" | Select-Object -Last 20) | ForEach-Object { Write-Host $_ }
                $failed = $true
            }
        }

        if (-not $failed) {
            $log = Join-Path ([System.IO.Path]::GetTempPath()) ("sh_install_quality_" + [guid]::NewGuid().ToString("N") + ".log")
            $tempFiles += $log
            $cmdArgs = @($Python.Args) + @("scripts\eval_quality.py")
            & $Python.Exe @cmdArgs *> $log
            $code = $LASTEXITCODE
            $text = ""
            if (Test-Path -LiteralPath $log) {
                $text = [string](Get-Content -LiteralPath $log -Raw -Encoding UTF8 -ErrorAction SilentlyContinue)
            }
            if ($code -eq 0) {
                Write-Host "self-check quality: OK"
            } else {
                Write-Host "self-check quality: FAIL"
                ($text -split "\r?\n" | Select-Object -Last 20) | ForEach-Object { Write-Host $_ }
                $failed = $true
            }
        }
    } finally {
        Pop-Location
        $ErrorActionPreference = $oldEap
    }
} finally {
    foreach ($f in $tempFiles) {
        Remove-Item -LiteralPath $f -Force -ErrorAction SilentlyContinue
    }
    if ($null -eq $oldPythonPath) {
        Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue
    } else {
        $env:PYTHONPATH = $oldPythonPath
    }
    if ($null -eq $oldPythonUtf8) {
        Remove-Item Env:PYTHONUTF8 -ErrorAction SilentlyContinue
    } else {
        $env:PYTHONUTF8 = $oldPythonUtf8
    }
    if ($null -eq $oldPythonIoEncoding) {
        Remove-Item Env:PYTHONIOENCODING -ErrorAction SilentlyContinue
    } else {
        $env:PYTHONIOENCODING = $oldPythonIoEncoding
    }
}

if ($failed) {
    if ($RunningFromFile) { exit 1 }
    return
}

Write-Host ""
Write-Host "done. Open a NEW Codex session (or restart), then type: `$session-handoff"
if ($RunningFromFile) { exit 0 }
