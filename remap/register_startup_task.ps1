<#
.SYNOPSIS
    Opt-in helper to register (or remove) an at-logon, highest-privileges
    Windows Scheduled Task for Copilot-to-RCtrl remapping (Kanata or AutoHotkey v2).

.DESCRIPTION
    User-mode keyboard hooks running at Medium integrity cannot intercept or
    inject keystrokes inside Administrator (High integrity) windows due to
    Windows UIPI (User Interface Privilege Isolation).

    Running this script manually as Administrator registers an interactive
    At-Logon Scheduled Task with `RunLevel Highest`, battery-safe laptop power
    flags, and no 72-hour execution timeout so your Copilot -> Right Ctrl remap
    works seamlessly across both standard and elevated applications without a
    UAC prompt at every sign-in.

.PARAMETER Tool
    Remapping engine to register or uninstall: `Kanata` or `AutoHotkey`.

.PARAMETER ExecutablePath
    Path to the Kanata executable (prefer a background GUI build such as
    `kanata_windows_gui_winIOv2_x64.exe` or `kanata_windows_gui_wintercept_x64.exe`)
    or AutoHotkey v2 executable (`AutoHotkey64.exe`). If omitted during install,
    common install locations and PATH are searched automatically.

.PARAMETER ConfigPath
    Optional path to the configuration/script file. Defaults to `kanata.kbd` or
    `copilot_rctrl_v2.ahk` inside this `remap\` directory.

.PARAMETER TaskName
    Optional custom Scheduled Task name. Defaults to `LegionCopilotRemap-Kanata`
    or `LegionCopilotRemap-AutoHotkey`.

.PARAMETER StartNow
    Immediately start the Scheduled Task after registering it (no re-logon needed).

.PARAMETER Uninstall
    Stop (if running) and unregister the Scheduled Task for the selected `-Tool`.

.EXAMPLE
    .\register_startup_task.ps1 -Tool Kanata -ExecutablePath "C:\Tools\kanata\kanata_windows_gui_winIOv2_x64.exe" -WhatIf

.EXAMPLE
    .\register_startup_task.ps1 -Tool Kanata -ExecutablePath "C:\Tools\kanata\kanata_windows_gui_winIOv2_x64.exe" -StartNow

.EXAMPLE
    .\register_startup_task.ps1 -Tool AutoHotkey -StartNow

.EXAMPLE
    .\register_startup_task.ps1 -Tool Kanata -Uninstall
#>
[CmdletBinding(SupportsShouldProcess = $true, ConfirmImpact = 'Medium')]
param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('Kanata', 'AutoHotkey')]
    [string]$Tool,

    [Parameter()]
    [string]$ExecutablePath,

    [Parameter()]
    [string]$ConfigPath,

    [Parameter()]
    [string]$TaskName,

    [Parameter()]
    [switch]$StartNow,

    [Parameter()]
    [switch]$Uninstall
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Test-IsAdministrator {
    $identity  = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = [Security.Principal.WindowsPrincipal]::new($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Resolve-ToolExecutable {
    param(
        [Parameter(Mandatory = $true)][string]$SelectedTool,
        [Parameter()][string]$ExplicitPath,
        [Parameter()][bool]$IsDryRun
    )

    if (-not [string]::IsNullOrWhiteSpace($ExplicitPath)) {
        $expanded = [Environment]::ExpandEnvironmentVariables($ExplicitPath)
        if (Test-Path -LiteralPath $expanded -PathType Leaf) {
            return (Resolve-Path -LiteralPath $expanded).Path
        }
        if ($IsDryRun) {
            Write-Warning "Executable not found on disk yet ('$expanded'); proceeding with dry-run preview."
            return $expanded
        }
        throw "Executable not found at '$expanded'. Verify -ExecutablePath and try again."
    }

    $candidates = [System.Collections.Generic.List[string]]::new()

    if ($SelectedTool -eq 'Kanata') {
        $exeNames = @(
            'kanata_windows_gui_winIOv2_x64.exe',
            'kanata_windows_gui_wintercept_x64.exe',
            'kanata_windows_gui.exe',
            'kanata_winIOv2.exe',
            'kanata_wintercept.exe',
            'kanata.exe'
        )
        $searchDirs = @(
            $PSScriptRoot,
            (Join-Path $env:LOCALAPPDATA 'Programs\kanata'),
            (Join-Path $env:USERPROFILE  'scoop\apps\kanata\current'),
            'C:\Program Files\kanata',
            'C:\Tools\kanata'
        )
        foreach ($dir in $searchDirs) {
            foreach ($name in $exeNames) {
                $candidates.Add((Join-Path $dir $name))
            }
        }
        foreach ($name in $exeNames) {
            $cmd = Get-Command -Name $name -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($null -ne $cmd -and $cmd.Source) {
                $candidates.Add($cmd.Source)
            }
        }
    } else {
        $candidates.Add('C:\Program Files\AutoHotkey\v2\AutoHotkey64.exe')
        $candidates.Add('C:\Program Files\AutoHotkey\AutoHotkey64.exe')
        $candidates.Add((Join-Path $env:LOCALAPPDATA 'Programs\AutoHotkey\v2\AutoHotkey64.exe'))
        foreach ($name in @('AutoHotkey64.exe', 'AutoHotkey.exe')) {
            $cmd = Get-Command -Name $name -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($null -ne $cmd -and $cmd.Source) {
                $candidates.Add($cmd.Source)
            }
        }
    }

    foreach ($candidate in $candidates) {
        if (-not [string]::IsNullOrWhiteSpace($candidate) -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
            return (Resolve-Path -LiteralPath $candidate).Path
        }
    }

    if ($IsDryRun) {
        $placeholder = if ($SelectedTool -eq 'Kanata') {
            'C:\Tools\kanata\kanata_windows_gui_winIOv2_x64.exe'
        } else {
            'C:\Program Files\AutoHotkey\v2\AutoHotkey64.exe'
        }
        Write-Warning "Could not auto-detect $SelectedTool executable; using placeholder '$placeholder' for -WhatIf preview."
        return $placeholder
    }

    throw (
        "Could not auto-detect an executable for '$SelectedTool'. " +
        "Pass -ExecutablePath explicitly, e.g.:`n" +
        "  .\register_startup_task.ps1 -Tool $SelectedTool -ExecutablePath `"C:\Path\To\Executable.exe`""
    )
}

if ([string]::IsNullOrWhiteSpace($TaskName)) {
    $TaskName = "LegionCopilotRemap-$Tool"
}

$isAdmin  = Test-IsAdministrator
$isDryRun = [bool]$WhatIfPreference

if (-not $isAdmin) {
    if ($isDryRun) {
        Write-Warning 'Current shell is not elevated. Previewing with -WhatIf; re-run as Administrator to apply changes.'
    } else {
        throw 'Administrator privileges are required to manage highest-privilege Scheduled Tasks. Open PowerShell as Administrator and re-run.'
    }
}

# ------------------------------------------------------------------------------
# Uninstall flow
# ------------------------------------------------------------------------------
if ($Uninstall) {
    if ($PSCmdlet.ShouldProcess($TaskName, 'Stop and unregister Scheduled Task')) {
        $existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        if ($null -eq $existing) {
            Write-Host "[INFO] Scheduled Task '$TaskName' is not currently registered. Nothing to remove."
            return
        }

        try {
            Stop-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        } catch {
            # Ignore if task is not currently running
        }

        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "[OK] Unregistered Scheduled Task '$TaskName'."
    }
    return
}

# ------------------------------------------------------------------------------
# Install / Update flow
# ------------------------------------------------------------------------------
$defaultConfig = if ($Tool -eq 'Kanata') {
    Join-Path $PSScriptRoot 'kanata.kbd'
} else {
    Join-Path $PSScriptRoot 'copilot_rctrl_v2.ahk'
}

$targetConfig = if ([string]::IsNullOrWhiteSpace($ConfigPath)) {
    $defaultConfig
} else {
    [Environment]::ExpandEnvironmentVariables($ConfigPath)
}

if (-not (Test-Path -LiteralPath $targetConfig -PathType Leaf)) {
    throw "Configuration file not found at '$targetConfig'."
}
$resolvedConfig = (Resolve-Path -LiteralPath $targetConfig).Path
$resolvedExe    = Resolve-ToolExecutable -SelectedTool $Tool -ExplicitPath $ExecutablePath -IsDryRun $isDryRun
$workingDir     = Split-Path -Parent $resolvedConfig

if ($Tool -eq 'Kanata' -and (Split-Path -Leaf $resolvedExe) -match 'tty') {
    Write-Warning (
        "Selected Kanata binary ('$(Split-Path -Leaf $resolvedExe)') is a console (TTY) build and will " +
        "open a visible terminal window at logon. For silent background operation, prefer a '*_gui_*' binary."
    )
}

$arguments = if ($Tool -eq 'Kanata') {
    "--cfg `"$resolvedConfig`""
} else {
    "`"$resolvedConfig`""
}

$currentUser = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$otherTool   = if ($Tool -eq 'Kanata') { 'AutoHotkey' } else { 'Kanata' }
$otherTask   = "LegionCopilotRemap-$otherTool"

try {
    $conflictingTask = Get-ScheduledTask -TaskName $otherTask -ErrorAction SilentlyContinue
    if ($null -ne $conflictingTask) {
        Write-Warning (
            "Conflicting task '$otherTask' is also registered. Remove or disable one so Kanata and " +
            "AutoHotkey do not run simultaneously (.\register_startup_task.ps1 -Tool $otherTool -Uninstall)."
        )
    }
} catch {
    # Non-elevated -WhatIf session may not have visibility into elevated tasks; safe to ignore.
}

Write-Host "Planned Scheduled Task Summary:"
Write-Host "  Task Name   : $TaskName"
Write-Host "  Tool        : $Tool"
Write-Host "  User        : $currentUser (Interactive, RunLevel = Highest)"
Write-Host "  Trigger     : At log on of $currentUser"
Write-Host "  Executable  : $resolvedExe"
Write-Host "  Arguments   : $arguments"
Write-Host "  Working Dir : $workingDir"
Write-Host "  Power Flags : AllowStartIfOnBatteries, DontStopIfGoingOnBatteries, ExecutionTimeLimit = Unlimited"

$targetDescription = "$TaskName -> `"$resolvedExe`" $arguments"
if ($PSCmdlet.ShouldProcess($targetDescription, 'Register At-Logon Highest-Privilege Scheduled Task')) {
    $action    = New-ScheduledTaskAction -Execute $resolvedExe -Argument $arguments -WorkingDirectory $workingDir
    $trigger   = New-ScheduledTaskTrigger -AtLogOn -User $currentUser
    $principal = New-ScheduledTaskPrincipal -UserId $currentUser -LogonType Interactive -RunLevel Highest
    $settings  = New-ScheduledTaskSettingsSet `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -MultipleInstances IgnoreNew `
        -StartWhenAvailable `
        -RestartCount 3 `
        -RestartInterval (New-TimeSpan -Minutes 1)

    $description = "Remaps Lenovo Legion Copilot key (Win+Shift+F23) to Right Ctrl via $Tool with Administrator UIPI access."

    Register-ScheduledTask `
        -TaskName $TaskName `
        -Action $action `
        -Trigger $trigger `
        -Principal $principal `
        -Settings $settings `
        -Description $description `
        -Force | Out-Null

    Write-Host "[OK] Registered Scheduled Task '$TaskName'."

    if ($StartNow) {
        if ($PSCmdlet.ShouldProcess($TaskName, 'Start Scheduled Task immediately')) {
            Start-ScheduledTask -TaskName $TaskName
            Write-Host "[OK] Started Scheduled Task '$TaskName'."
        }
    } else {
        Write-Host "[TIP] Sign out/in or run: Start-ScheduledTask -TaskName '$TaskName' (or pass -StartNow) to activate now."
    }
}
