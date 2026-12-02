<#
Removes everything the Code Search beta installed, so nothing is left on this computer:
  1. the Docker containers, the downloaded embedding model (a Docker volume) and the two Docker images
  2. optionally Docker's build cache
  3. the "code-search" entry in Claude Desktop's config (a backup is kept)
  4. optionally this whole folder, including the copied company source code in repos\

It asks before each step. Close Claude Desktop first.

  .\cleanup.cmd              ask before each step
  .\cleanup.cmd -Yes         do every step without asking
  .\cleanup.cmd -DryRun      only show what would be done
  -NoDocker / -NoClaudeConfig / -NoFolder   skip that step
#>
param([switch]$Yes, [switch]$DryRun, [switch]$NoDocker, [switch]$NoClaudeConfig, [switch]$NoFolder)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$compose = Join-Path $here "docker-compose.yml"

function Ask($question) {
    if ($Yes) { return $true }
    return ((Read-Host "$question [y/N]") -match '^(y|yes)$')
}
function Step($text) { Write-Host ""; Write-Host "== $text" -ForegroundColor Cyan }
function Do-It($what, [scriptblock]$action) {
    if ($DryRun) { Write-Host "   (dry run) would: $what" } else { Write-Host "   $what"; & $action }
}

if ($DryRun) { Write-Host "DRY RUN: nothing will be changed." -ForegroundColor Yellow }

# 1 + 2. Docker
if (-not $NoDocker) {
    Step "Docker containers, model volume and images"
    $dockerOk = $false
    if (Get-Command docker -ErrorAction SilentlyContinue) {
        docker info *> $null
        $dockerOk = ($LASTEXITCODE -eq 0)
    }
    if (-not $dockerOk) {
        Write-Host "   Docker is not running (or not installed), so there is nothing to remove from it." -ForegroundColor Yellow
        Write-Host "   If you want the Docker pieces gone: start Docker Desktop and run this again."
    } elseif (Ask "Remove the containers, the model volume and the codesearch-beta and ollama images?") {
        # --rmi all also removes the ollama image; Docker skips an image another container still uses.
        Do-It "docker compose down --volumes --rmi all --remove-orphans" {
            docker compose -f $compose -p codesearch-beta down --volumes --rmi all --remove-orphans
        }
        Step "Docker build cache"
        Write-Host "   This clears ALL unused build cache on this computer, not only this project's."
        if (Ask "Clear Docker's unused build cache?") {
            Do-It "docker builder prune --force" { docker builder prune --force }
        }
    }
}

# 3. Claude Desktop config
if (-not $NoClaudeConfig) {
    Step "Claude Desktop config"
    $cfg = Join-Path $env:APPDATA "Claude\claude_desktop_config.json"
    if (-not (Test-Path $cfg)) {
        Write-Host "   No config file found at $cfg."
    } else {
        $json = Get-Content $cfg -Raw | ConvertFrom-Json
        $entry = $null
        if ($json.mcpServers) { $entry = $json.mcpServers.PSObject.Properties["code-search"] }
        $norm = { param($s) $s.Replace([string][char]92, "/").ToLower() }
        $mine = $false
        if ($entry) {
            $argText = (& $norm (($entry.Value.args) -join " "))
            $mine = $argText.Contains((& $norm $compose))
        }
        if (-not $entry) {
            Write-Host "   No 'code-search' entry in the config. Nothing to do."
        } elseif (-not $mine) {
            Write-Host "   A 'code-search' entry exists but does not point at this folder, so it was left alone." -ForegroundColor Yellow
        } elseif (Ask "Remove the 'code-search' entry from Claude Desktop's config? (Quit Claude Desktop first.)") {
            Do-It "back up to claude_desktop_config.json.bak and remove the entry" {
                Copy-Item $cfg "$cfg.bak" -Force
                $json.mcpServers.PSObject.Properties.Remove("code-search")
                [IO.File]::WriteAllText($cfg, ($json | ConvertTo-Json -Depth 20), (New-Object Text.UTF8Encoding($false)))
            }
        }
    }
}

# 4. This folder
if (-not $NoFolder) {
    Step "This folder"
    Write-Host "   $here"
    Write-Host "   (the search index and the copied source code in repos\ are in it)"
    if (Ask "Delete this whole folder?") {
        Do-It "delete the folder in a few seconds, after this script exits" {
            Set-Location (Split-Path -Parent $here)      # a folder cannot be deleted while it is the current directory
            Start-Process cmd.exe -WindowStyle Hidden -ArgumentList "/c timeout /t 3 /nobreak >nul & rmdir /s /q `"$here`""
        }
        if (-not $DryRun) { Write-Host "   If the folder is still there afterwards, close any terminal or editor open in it and delete it by hand." }
    }
}

Write-Host ""
Write-Host "Done." -ForegroundColor Green
