Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$scriptPath = Join-Path $PSScriptRoot 'devin_gui.py'

function Show-LaunchError {
    param([string]$Message)

    Add-Type -AssemblyName PresentationFramework
    [System.Windows.MessageBox]::Show($Message, 'Devin GUI') | Out-Null
}

function Resolve-PythonLaunch {
    $pyw = Get-Command pyw.exe -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($pyw) {
        return @{ FilePath = $pyw.Source; ArgumentList = @('-3', $scriptPath) }
    }

    $pythonw = Get-Command pythonw.exe -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($pythonw) {
        return @{ FilePath = $pythonw.Source; ArgumentList = @($scriptPath) }
    }

    $python = Get-Command python.exe -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($python) {
        return @{ FilePath = $python.Source; ArgumentList = @($scriptPath) }
    }

    return $null
}

if (-not (Test-Path $scriptPath)) {
    Show-LaunchError ("GUI file was not found: " + $scriptPath)
    exit 1
}

$launch = Resolve-PythonLaunch
if ($null -eq $launch) {
    Show-LaunchError 'Python was not found. Install Python or check PATH, then run START_DEVIN_GUI.bat again.'
    exit 1
}

Start-Process -FilePath $launch.FilePath -ArgumentList $launch.ArgumentList -WorkingDirectory $PSScriptRoot

