# Build both Capio executables into dist\ as two standalone .exe files.
#
#   powershell -ExecutionPolicy Bypass -File tools\build_exes.ps1
#
# Uses the project's own virtual environment, regenerates the icons from
# tools\make_icons.py, then runs one PyInstaller pass per entry point:
#   main.py    -> dist\CapioReader.exe
#   main_02.py -> dist\CapioFloat.exe
$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    throw "Missing virtual environment: $python"
}

& $python "tools\make_icons.py"
if ($LASTEXITCODE -ne 0) { throw "Icon generation failed" }

# A running one-file build keeps a lock on dist\<name>.exe; PyInstaller then
# fails with a bare PermissionError.
$running = Get-Process CapioReader, CapioFloat -ErrorAction SilentlyContinue
if ($running) {
    throw ("Close the running Capio apps first: " +
        (($running | Select-Object -ExpandProperty ProcessName -Unique) -join ", "))
}

& $python -m PyInstaller "tools\capio_reader.spec" --noconfirm --clean
if ($LASTEXITCODE -ne 0) { throw "Reader build failed" }

& $python -m PyInstaller "tools\capio_float.spec" --noconfirm --clean
if ($LASTEXITCODE -ne 0) { throw "Floating translator build failed" }

Write-Host ""
Get-ChildItem (Join-Path $root "dist") -Filter *.exe |
    Select-Object Name, @{ n = "SizeMB"; e = { [math]::Round($_.Length / 1MB, 1) } } |
    Format-Table -AutoSize
