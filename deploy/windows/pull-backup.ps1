<#
.SYNOPSIS
  Copy the newest IRA memory backup from the brain server to this laptop.

.DESCRIPTION
  Downloads /v1/backup/latest over Tailscale HTTPS with the admin token, checks it is a
  SQLite database, skips it if it matches the newest local copy, and keeps the newest -Keep files.
  Run once with -SaveToken to store the admin token, encrypted for your Windows account only.

.EXAMPLE
  .\pull-backup.ps1 -BrainUrl https://ira-brain.your-tailnet.ts.net -SaveToken
#>
param(
    [Parameter(Mandatory = $true)][string]$BrainUrl,
    [string]$Destination = (Join-Path ([Environment]::GetFolderPath("MyDocuments")) "IRA Backups"),
    [int]$Keep = 30,
    [switch]$SaveToken
)
$ErrorActionPreference = "Stop"
$tokenFile = Join-Path $env:APPDATA "IRA\brain-admin-token.xml"
$logFile = Join-Path $Destination "pull-backup.log"

if ($SaveToken) {
    New-Item -ItemType Directory -Force (Split-Path $tokenFile) | Out-Null
    $secure = Read-Host "Paste the IRA admin token (IRA_TOKEN from the server's .env)" -AsSecureString
    $secure | Export-Clixml -Path $tokenFile   # DPAPI: only this Windows user on this PC can read it
    Write-Host "Token saved."
}
if (-not (Test-Path $tokenFile)) { throw "No saved token. Run once with -SaveToken." }
$token = [System.Net.NetworkCredential]::new("", (Import-Clixml $tokenFile)).Password

New-Item -ItemType Directory -Force $Destination | Out-Null
function Write-Log([string]$message) {
    "$(Get-Date -Format s)  $message" | Add-Content -Path $logFile -Encoding utf8
    Write-Host $message
}

$url = $BrainUrl.TrimEnd("/") + "/v1/backup/latest"
$temp = Join-Path $Destination "download.partial"
try {
    $response = Invoke-WebRequest -Uri $url -Headers @{ Authorization = "Bearer $token" } -OutFile $temp -PassThru -UseBasicParsing -TimeoutSec 120
} catch {
    Write-Log "Could not reach the brain ($($_.Exception.Message)). Will try again next time."
    Remove-Item $temp -ErrorAction SilentlyContinue
    exit 0
}

$header = [System.Text.Encoding]::ASCII.GetString([System.IO.File]::ReadAllBytes($temp), 0, 15)
if ($header -ne "SQLite format 3") {
    Remove-Item $temp
    Write-Log "Download was not a SQLite database; ignored."
    exit 1
}

$name = "ira_memory-" + (Get-Date -Format "yyyyMMddTHHmmss") + ".db"
$disposition = $response.Headers["Content-Disposition"]
if ($disposition -match 'filename="?([A-Za-z0-9._-]+\.db)"?') { $name = $Matches[1] }

$newest = Get-ChildItem $Destination -Filter "ira_memory-*.db" | Sort-Object Name | Select-Object -Last 1
if ($newest -and (Get-FileHash $newest.FullName).Hash -eq (Get-FileHash $temp).Hash) {
    Remove-Item $temp
    Write-Log "Newest backup already saved ($($newest.Name))."
} else {
    Move-Item $temp (Join-Path $Destination $name) -Force
    Write-Log "Saved $name"
}

Get-ChildItem $Destination -Filter "ira_memory-*.db" | Sort-Object Name -Descending |
    Select-Object -Skip $Keep | Remove-Item
