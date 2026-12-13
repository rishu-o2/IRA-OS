<#
.SYNOPSIS
  Run this laptop's IRA-OS as the standby brain: start at logon, stay in sync with the main brain.

.DESCRIPTION
  Writes %APPDATA%\IRA\standby-brain.env (admin token, Gemini key, main brain address), then
  registers a scheduled task that starts the brain at logon and restarts it if it stops.
  The brain listens on all addresses, so this script also needs to add a Windows Firewall rule
  that allows port 8765 only from Tailscale addresses (100.64.0.0/10). Run it from an
  Administrator PowerShell, or it prints the firewall command for you to run.

.EXAMPLE
  .\install-standby-brain.ps1 -MainBrainUrl http://old-phone.your-tailnet.ts.net:8765
#>
param(
    [Parameter(Mandatory = $true)][string]$MainBrainUrl,
    [string]$RepoPath = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path,
    [int]$Port = 8765
)
$ErrorActionPreference = "Stop"
$python = Join-Path $RepoPath ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { throw "No virtual environment at $python. Create it and install requirements.txt first." }
$MainBrainUrl = $MainBrainUrl.TrimEnd("/") -replace "^ws", "http" -replace "/v1/device$", ""

$envDir = Join-Path $env:APPDATA "IRA"
$envFile = Join-Path $envDir "standby-brain.env"
New-Item -ItemType Directory -Force $envDir | Out-Null
if (-not (Test-Path $envFile)) {
    $token = [System.Net.NetworkCredential]::new("", (Read-Host "Admin token (the same IRA_TOKEN as the main brain)" -AsSecureString)).Password
    $gemini = [System.Net.NetworkCredential]::new("", (Read-Host "Gemini API key" -AsSecureString)).Password
    if ($token.Length -lt 16) { throw "The admin token must be at least 16 characters." }
    @(
        "IRA_TOKEN=$token"
        "GEMINI_API_KEY=$gemini"
        "IRA_DB=$(Join-Path $RepoPath 'ira_memory.db')"
        "IRA_HOST=0.0.0.0"
        "IRA_PORT=$Port"
        "IRA_SYNC_PEER=$MainBrainUrl"
        "IRA_SYNC_INTERVAL=60"
    ) | Set-Content -Path $envFile -Encoding utf8
    Write-Host "Saved settings to $envFile (only your Windows account can read your AppData folder)."
} else {
    (Get-Content $envFile) -replace "^IRA_SYNC_PEER=.*", "IRA_SYNC_PEER=$MainBrainUrl" | Set-Content -Path $envFile -Encoding utf8
    Write-Host "Updated the main brain address in $envFile"
}

$command = "`$env:IRA_ENV_FILE = '$envFile'; & '$python' -m ira_os"
$action = New-ScheduledTaskAction -Execute "powershell.exe" -WorkingDirectory $RepoPath `
    -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command `"$command`""
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero)
Register-ScheduledTask -TaskName "IRA standby brain" -Action $action -Trigger $trigger -Settings $settings `
    -Description "IRA-OS standby brain, kept in sync with $MainBrainUrl" -Force | Out-Null
Start-ScheduledTask -TaskName "IRA standby brain"
Write-Host "Scheduled and started 'IRA standby brain'."

$rule = "IRA brain (Tailscale only)"
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if ($isAdmin) {
    if (-not (Get-NetFirewallRule -DisplayName $rule -ErrorAction SilentlyContinue)) {
        New-NetFirewallRule -DisplayName $rule -Direction Inbound -Protocol TCP -LocalPort $Port -RemoteAddress 100.64.0.0/10 -Action Allow | Out-Null
    }
    Write-Host "Firewall: port $Port allowed only from Tailscale addresses."
} else {
    Write-Host "To let your other devices reach this standby brain, run once in an Administrator PowerShell:"
    Write-Host "  New-NetFirewallRule -DisplayName '$rule' -Direction Inbound -Protocol TCP -LocalPort $Port -RemoteAddress 100.64.0.0/10 -Action Allow"
}
