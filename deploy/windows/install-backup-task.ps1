<#
.SYNOPSIS
  Schedule pull-backup.ps1: at logon and every 6 hours, catching up if the laptop was off.

.EXAMPLE
  .\install-backup-task.ps1 -BrainUrl https://ira-brain.your-tailnet.ts.net
#>
param(
    [Parameter(Mandatory = $true)][string]$BrainUrl,
    [string]$Destination = (Join-Path ([Environment]::GetFolderPath("MyDocuments")) "IRA Backups")
)
$ErrorActionPreference = "Stop"
$script = Join-Path $PSScriptRoot "pull-backup.ps1"
$arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$script`" -BrainUrl `"$BrainUrl`" -Destination `"$Destination`""
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $arguments
$atLogon = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$every6h = New-ScheduledTaskTrigger -Once -At (Get-Date).Date -RepetitionInterval (New-TimeSpan -Hours 6) -RepetitionDuration (New-TimeSpan -Days 3650)
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -RunOnlyIfNetworkAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Minutes 10)
Register-ScheduledTask -TaskName "IRA memory backup" -Action $action -Trigger @($atLogon, $every6h) -Settings $settings `
    -Description "Copies the newest IRA brain memory backup to $Destination" -Force | Out-Null
Write-Host "Scheduled 'IRA memory backup'. Copies go to $Destination"
