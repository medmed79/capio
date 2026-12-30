# Build both Capio executables into dist\ as onedir apps (real .exe files
# with embedded icons, beside their _internal\ support folder).
#
#   powershell -ExecutionPolicy Bypass -File tools\build_exes.ps1
#
# Uses the project's own virtual environment, regenerates the icons from
# tools\make_icons.py, then runs one PyInstaller pass per entry point:
#   main.py    -> dist\CapioReader\CapioReader.exe
#   main_02.py -> dist\CapioFloat\CapioFloat.exe
#
# Onedir, not one-file: a one-file build re-extracts ~94 MB into %TEMP% on
# every launch (~6 s to the first window, measured). Keep each folder
# together; shortcuts and the taskbar pin point at the .exe inside it.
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

& $python -m PyInstaller "tools\capio_reader_onedir.spec" --noconfirm --clean
if ($LASTEXITCODE -ne 0) { throw "Reader build failed" }

& $python -m PyInstaller "tools\capio_float_onedir.spec" --noconfirm --clean
if ($LASTEXITCODE -ne 0) { throw "Floating translator build failed" }

Write-Host ""
Get-ChildItem (Join-Path $root "dist") -Recurse -Filter *.exe |
    Select-Object FullName, @{ n = "SizeMB"; e = { [math]::Round($_.Length / 1MB, 1) } } |
    Format-Table -AutoSize
