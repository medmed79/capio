# Create CapioReader.lnk / CapioFloat.lnk in the project root, plus
# Capio Reader / Capio Float entries under Start Menu\Programs\Capio.
#
# Preferred targets are the built executables (tools\build_exes.ps1):
#   dist\CapioReader\CapioReader.exe
#   dist\CapioFloat\CapioFloat.exe
# Those are real .exe files with embedded icons: they appear by name and
# icon in "Open with", and once running they can be pinned to the taskbar
# with the right icon (a pythonw.exe shortcut pins as Python instead).
#
# When no build exists yet, fall back to launching the entry points with
# this copy's private environment (.venv\Scripts\pythonw.exe, created by
# run.bat / run_float.bat). setup\bootstrap.ps1 creates the same
# shortcuts during install; the Start-menu entries are also the marker
# config/app_icon.py checks before setting the Capio AppUserModelID, which
# is what makes a venv launch show the Capio icon in the taskbar instead
# of Python's.
#
#   powershell -ExecutionPolicy Bypass -File tools\make_shortcuts.ps1
$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$shell = New-Object -ComObject WScript.Shell
$startDir = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Capio"
New-Item -ItemType Directory -Force -Path $startDir | Out-Null

function New-CapioShortcut([string]$Name, [string]$StartName, [string]$ExeRelPath, [string]$ScriptName, [string]$IconName) {
    $exe = Join-Path $root $ExeRelPath
    foreach ($lnkPath in @(
        (Join-Path $root "$Name.lnk"),
        (Join-Path $startDir $StartName)
    )) {
        $shortcut = $shell.CreateShortcut($lnkPath)
        if (Test-Path -LiteralPath $exe) {
            $shortcut.TargetPath = $exe
            $shortcut.Arguments = ""
            $shortcut.WorkingDirectory = Split-Path -Parent $exe
            $shortcut.IconLocation = "$exe,0"
            $shortcut.Description = "Capio ($Name built executable)"
        } else {
            $pythonw = Join-Path $root ".venv\Scripts\pythonw.exe"
            if (-not (Test-Path -LiteralPath $pythonw)) {
                Write-Host "No build and no .venv for $Name. Run tools\build_exes.ps1"
                Write-Host "(or run.bat once), then run this script again."
                exit 1
            }
            $shortcut.TargetPath = $pythonw
            $shortcut.Arguments = '"' + (Join-Path $root $ScriptName) + '"'
            $shortcut.WorkingDirectory = $root
            $shortcut.IconLocation = (Join-Path $root $IconName) + ",0"
            $shortcut.Description = "Capio shortcut -> $ScriptName (local .venv)"
        }
        $shortcut.Save()
    }
    Write-Host "Created $Name.lnk (+ Start menu entry)"
}

New-CapioShortcut "CapioReader" "Capio Reader.lnk" "dist\CapioReader\CapioReader.exe" "main.py" "assets\capio-reader.ico"
New-CapioShortcut "CapioFloat" "Capio Float.lnk" "dist\CapioFloat\CapioFloat.exe" "main_02.py" "assets\capio-float.ico"
