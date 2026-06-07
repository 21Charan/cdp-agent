# push_to_github.ps1
# Run this once from the cdp_agent folder to initialise git and push to GitHub.
# Right-click -> "Run with PowerShell", or run from terminal:
#   cd "C:\02_Claude\BEP Docutments\cdp_agent"
#   powershell -ExecutionPolicy Bypass -File push_to_github.ps1

$ErrorActionPreference = "Stop"

Write-Host ""
Write-Host "=== CDP Agent - GitHub Setup ===" -ForegroundColor Cyan
Write-Host ""

# ── Step 1: Make sure we're in the right folder ───────────────────────────────
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $scriptDir
Write-Host "Working in: $scriptDir" -ForegroundColor Gray

# ── Step 2: Initialise git ────────────────────────────────────────────────────
if (Test-Path ".git") {
    Write-Host "Git repo already initialised." -ForegroundColor Yellow
} else {
    git init
    git branch -M main
    Write-Host "Git repo initialised." -ForegroundColor Green
}

# ── Step 3: Set identity ──────────────────────────────────────────────────────
git config user.name  "21Charan"
git config user.email "charaninti21@gmail.com"

# ── Step 4: Stage and commit ──────────────────────────────────────────────────
git add .

$status = git status --porcelain
if ($status) {
    git commit -m "Initial CDP agent build"
    Write-Host "Committed." -ForegroundColor Green
} else {
    Write-Host "Nothing new to commit." -ForegroundColor Yellow
}

# ── Step 5: Add remote (skip if already added) ───────────────────────────────
$remotes = git remote
if ($remotes -notcontains "origin") {
    git remote add origin https://github.com/21Charan/cdp-agent.git
    Write-Host "Remote 'origin' added." -ForegroundColor Green
} else {
    Write-Host "Remote 'origin' already set." -ForegroundColor Yellow
}

# ── Step 6: Push ──────────────────────────────────────────────────────────────
Write-Host ""
Write-Host "Pushing to GitHub..." -ForegroundColor Cyan
Write-Host "(A browser window may open to authenticate with GitHub)" -ForegroundColor Gray
Write-Host ""

git push -u origin main

Write-Host ""
Write-Host "Done! Your code is on GitHub:" -ForegroundColor Green
Write-Host "  https://github.com/21Charan/cdp-agent" -ForegroundColor Cyan
Write-Host ""
Write-Host "NEXT: On your office laptop, clone with:" -ForegroundColor White
Write-Host "  git clone https://github.com/21Charan/cdp-agent.git" -ForegroundColor Gray
Write-Host ""
