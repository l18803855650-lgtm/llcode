# LLCode 一键安装脚本（Windows PowerShell）
# 用法：
#   irm https://raw.githubusercontent.com/l18803855650-lgtm/llcode/main/install.ps1 | iex
#
# 或本地：
#   pwsh ./install.ps1
#
# 安装目标：
#   - 仓库克隆到 $env:USERPROFILE\.llcode\repo
#   - 独立 venv 在 $env:USERPROFILE\.llcode\venv
#   - llcode.cmd shim 写到 $env:USERPROFILE\.local\bin\llcode.cmd
#
# 卸载：Remove-Item -Recurse $env:USERPROFILE\.llcode; Remove-Item $env:USERPROFILE\.local\bin\llcode.cmd

$ErrorActionPreference = 'Stop'

$REPO_URL  = if ($env:LLCODE_REPO_URL) { $env:LLCODE_REPO_URL } else { 'https://github.com/l18803855650-lgtm/llcode.git' }
$BRANCH    = if ($env:LLCODE_BRANCH)   { $env:LLCODE_BRANCH }   else { 'main' }
$INSTALL_ROOT = if ($env:LLCODE_HOME)  { $env:LLCODE_HOME }     else { Join-Path $env:USERPROFILE '.llcode' }
$REPO_DIR  = Join-Path $INSTALL_ROOT 'repo'
$VENV_DIR  = Join-Path $INSTALL_ROOT 'venv'
$BIN_DIR   = if ($env:LLCODE_BIN_DIR)  { $env:LLCODE_BIN_DIR }  else { Join-Path $env:USERPROFILE '.local\bin' }
$SHIM_PATH = Join-Path $BIN_DIR 'llcode.cmd'

function Step($msg) { Write-Host ""; Write-Host ("==> " + $msg) -ForegroundColor Cyan }
function Ok($msg)   { Write-Host ("OK  " + $msg) -ForegroundColor Green }
function Warn($msg) { Write-Host ("--  " + $msg) -ForegroundColor Yellow }
function Dim($msg)  { Write-Host $msg -ForegroundColor DarkGray }
function Abort($msg) { Write-Host ("XX  " + $msg) -ForegroundColor Red; exit 1 }

# ---------- 1. Python ----------
Step 'Check Python (>= 3.11)'
$PY = $null
foreach ($cand in @('python', 'python3', 'py')) {
  $exe = Get-Command $cand -ErrorAction SilentlyContinue
  if ($exe) {
    try {
      $ver = & $exe.Source -c "import sys; print('{0}.{1}'.format(sys.version_info[0], sys.version_info[1]))" 2>$null
      if ($LASTEXITCODE -eq 0 -and $ver) {
        $parts = $ver.Trim().Split('.')
        $major = [int]$parts[0]
        $minor = [int]$parts[1]
        if ($major -ge 3 -and $minor -ge 11) {
          $PY = $exe.Source
          Ok ("Found $cand (Python $ver) at $PY")
          break
        }
      }
    } catch { }
  }
}
if (-not $PY) {
  Abort "Python >= 3.11 not found. Download: https://www.python.org/downloads/"
}

# ---------- 2. git ----------
Step 'Check git'
if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
  Abort 'git not found. Install: winget install Git.Git'
}
Ok ("git " + ((git --version) -split ' ')[2])

# ---------- 3. Directories ----------
Step ("Prepare directory: " + $INSTALL_ROOT)
New-Item -ItemType Directory -Force -Path $INSTALL_ROOT | Out-Null
New-Item -ItemType Directory -Force -Path $BIN_DIR | Out-Null

# ---------- 4. Clone / pull ----------
if (Test-Path (Join-Path $REPO_DIR '.git')) {
  Step 'Update repo (git pull)'
  git -C $REPO_DIR fetch origin $BRANCH --quiet
  git -C $REPO_DIR reset --hard "origin/$BRANCH" --quiet
  Ok ("Synced to latest " + $BRANCH)
} else {
  Step ("Clone repo " + $REPO_URL)
  try {
    git clone --branch $BRANCH --depth 1 $REPO_URL $REPO_DIR --quiet
  } catch {
    git clone $REPO_URL $REPO_DIR --quiet
  }
  Ok 'Clone done'
}

# ---------- 5. venv ----------
$VENV_PY = Join-Path $VENV_DIR 'Scripts\python.exe'
if (-not (Test-Path $VENV_PY)) {
  Step ("Create venv: " + $VENV_DIR)
  & $PY -m venv $VENV_DIR
  Ok 'venv created'
} else {
  Dim 'Reuse existing venv'
}
$VENV_BIN = Join-Path $VENV_DIR 'Scripts\llcode.exe'

# ---------- 6. Dependencies ----------
Step 'Install deps (pip install -e .[all])'
& $VENV_PY -m pip install --upgrade pip --quiet
& $VENV_PY -m pip install -e "$REPO_DIR[all]" --quiet
Ok 'Deps installed'

# ---------- 7. Shim ----------
Step ("Create shim: " + $SHIM_PATH)
$shimContent = @"
@echo off
"$VENV_BIN" %*
"@
Set-Content -Path $SHIM_PATH -Value $shimContent -Encoding ASCII
Ok ("llcode shim ready at " + $SHIM_PATH)

# PATH check
$pathParts = $env:PATH -split ';'
if (-not ($pathParts -contains $BIN_DIR)) {
  Warn ($BIN_DIR + ' is not in your PATH yet.')
  Write-Host ''
  Write-Host '   Add it to PATH (current user, persistent):' -ForegroundColor Yellow
  Write-Host ('   [Environment]::SetEnvironmentVariable("Path", "' + $BIN_DIR + ';" + [Environment]::GetEnvironmentVariable("Path","User"), "User")') -ForegroundColor Yellow
  Write-Host ''
  Write-Host '   Or just for this session:' -ForegroundColor Yellow
  Write-Host ('   $env:PATH = "' + $BIN_DIR + ';" + $env:PATH') -ForegroundColor Yellow
  Write-Host ''
}

# ---------- 8. Doctor + init wizard ----------
Step 'First-run doctor'
try { & $SHIM_PATH doctor } catch { }

Step 'First-run init (interactive wizard)'
Dim 'Tip: fill in LLM provider/key, or leave blank and run `llcode models add` later'
try { & $SHIM_PATH init --wizard } catch {
  Warn 'Wizard skipped or failed. You can run `llcode init --wizard` later.'
}

# ---------- 9. Done ----------
Write-Host ''
Write-Host '========================================' -ForegroundColor Green
Write-Host '  OK  LLCode install complete' -ForegroundColor Green
Write-Host '========================================' -ForegroundColor Green
Write-Host ''
Write-Host '  Get started:'
Write-Host '    llcode chat        # terminal chat'
Write-Host '    llcode ui          # start local API server'
Write-Host '    llcode doctor      # health check'
Write-Host '    llcode --help      # all commands'
Write-Host ''
Write-Host '  Upgrade:'
Write-Host '    llcode upgrade     # pull latest and reinstall'
Write-Host ''
Write-Host '  Uninstall:'
Write-Host ('    Remove-Item -Recurse ' + $INSTALL_ROOT + '; Remove-Item ' + $SHIM_PATH)
Write-Host ''
