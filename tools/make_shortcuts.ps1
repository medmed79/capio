# Create CapioReader.lnk / CapioFloat.lnk in the project root.
#
# The shortcuts launch main.py / main_02.py with this copy's private
# environment (.venv\Scripts\pythonw.exe) once `run.bat` / `run_float.bat`
# has created it, instead of the ~90 MB packaged executables. Shortcut
# targets embed this machine's absolute paths, so re-run this script after
# cloning or downloading the project anywhere else.
#
#   powershell -ExecutionPolicy Bypass -File tools\make_shortcuts.ps1
$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$pythonw = Join-Path $root ".venv\Scripts\pythonw.exe"
if (-not (Test-Path -LiteralPath $pythonw)) {
    Write-Host "No .venv in this copy yet. Run run.bat (or run_float.bat) once first,"
    Write-Host "then run this script again."
    exit 1
}

$shell = New-Object -ComObject WScript.Shell
function New-CapioShortcut([string]$Name, [string]$ScriptName, [string]$IconName) {
    $shortcut = $shell.CreateShortcut((Join-Path $root "$Name.lnk"))
    $shortcut.TargetPath = $pythonw
    $shortcut.Arguments = '"' + (Join-Path $root $ScriptName) + '"'
    $shortcut.WorkingDirectory = $root
    $shortcut.IconLocation = (Join-Path $root $IconName) + ",0"
    $shortcut.Description = "Capio shortcut -> $ScriptName (local .venv)"
    $shortcut.Save()
    Write-Host "Created $Name.lnk"
}

New-CapioShortcut "CapioReader" "main.py" "assets\capio-reader.ico"
New-CapioShortcut "CapioFloat" "main_02.py" "assets\capio-float.ico"
