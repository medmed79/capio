param(
    [ValidateSet("reader", "float")]
    [string]$Mode = "reader",
    [switch]$SetupOnly
)

$ErrorActionPreference = "Stop"
$setup = Split-Path -Parent $MyInvocation.MyCommand.Path
$root = Split-Path -Parent $setup
$venv = Join-Path $root ".venv"
$venvPython = Join-Path $venv "Scripts\python.exe"
$venvPythonw = Join-Path $venv "Scripts\pythonw.exe"
$requirements = @(
    (Join-Path $setup "requirements.txt"),
    (Join-Path $setup "requirements-speech.txt")
)
$entryPoint = if ($Mode -eq "float") { "main_02.py" } else { "main.py" }
$script = Join-Path $root $entryPoint

function Start-Capio {
    # Launch through the generated shortcut when there is one, so the
    # shell associates this window with Capio (icon + taskbar identity)
    # instead of a bare pythonw.exe invocation.
    $lnkName = if ($Mode -eq "float") { "CapioFloat.lnk" } else { "CapioReader.lnk" }
    $lnk = Join-Path $root $lnkName
    if (Test-Path -LiteralPath $lnk) {
        Start-Process -FilePath $lnk
    }
    else {
        Start-Process -FilePath $venvPythonw -ArgumentList @("`"$script`"") -WorkingDirectory $root
    }
}

function New-CapioShortcuts {
    # (Re)create the project shortcuts for THIS copy of the app. The .lnk
    # files carry absolute paths, so copies shipped inside a downloaded
    # archive always point at the wrong machine (and show a blank icon
    # when their target .exe is absent). Generating them here, after the
    # environment exists, makes the icons and targets correct anywhere:
    # a built .exe when there is one, otherwise the venv launcher with
    # the bundled .ico assets.
    try {
        $shell = New-Object -ComObject WScript.Shell
        $targets = @(
            @{ Name = "CapioReader"; StartName = "Capio Reader.lnk"; Exe = (Join-Path $root "dist\CapioReader\CapioReader.exe"); Script = (Join-Path $root "main.py"); Icon = (Join-Path $root "assets\capio-reader.ico") },
            @{ Name = "CapioFloat"; StartName = "Capio Float.lnk"; Exe = (Join-Path $root "dist\CapioFloat\CapioFloat.exe"); Script = (Join-Path $root "main_02.py"); Icon = (Join-Path $root "assets\capio-float.ico") }
        )
        # Start-menu registration: the app sets its explicit AppUserModelID
        # only when its Start-menu shortcut exists (config/app_icon.py),
        # which is what makes the taskbar button show the Capio icon
        # instead of pythonw's for venv launches.
        $startDir = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Capio"
        New-Item -ItemType Directory -Force -Path $startDir | Out-Null
        foreach ($t in $targets) {
            foreach ($lnkPath in @(
                (Join-Path $root "$($t.Name).lnk"),
                (Join-Path $startDir $t.StartName)
            )) {
                $sc = $shell.CreateShortcut($lnkPath)
                if (Test-Path -LiteralPath $t.Exe) {
                    $sc.TargetPath = $t.Exe
                    $sc.Arguments = ""
                    $sc.WorkingDirectory = Split-Path -Parent $t.Exe
                    $sc.IconLocation = "$($t.Exe),0"
                }
                elseif (Test-Path -LiteralPath $venvPythonw) {
                    $sc.TargetPath = $venvPythonw
                    $sc.Arguments = '"' + $t.Script + '"'
                    $sc.WorkingDirectory = $root
                    $sc.IconLocation = "$($t.Icon),0"
                }
                else {
                    continue
                }
                $sc.Description = "Capio $($t.Name)"
                $sc.Save()
            }
        }
        Write-Host "Shortcuts ready: CapioReader.lnk and CapioFloat.lnk in this folder (also in Start menu under Capio)."
    }
    catch {
        Write-Host "Could not create shortcuts (run.bat still works): $($_.Exception.Message)" -ForegroundColor Yellow
    }
}

function Build-CapioExes {
    # Build the real .exe apps once, during first-time setup. A venv
    # pythonw launch can never show anything but Python's icon in the
    # taskbar (the shell groups by process image), while the built
    # executables carry Capio's own icon and pin correctly. The onedir
    # layout starts as fast as the script launch (no per-launch unpack).
    # Any failure here is non-fatal: shortcuts then fall back to the
    # venv launcher and the app still runs.
    $readerExe = Join-Path $root "dist\CapioReader\CapioReader.exe"
    $floatExe = Join-Path $root "dist\CapioFloat\CapioFloat.exe"
    if ((Test-Path -LiteralPath $readerExe) -and (Test-Path -LiteralPath $floatExe)) {
        return
    }
    Write-Host "[build] Building Capio executables (one time; a few minutes)..." -ForegroundColor Yellow
    & $venvPython -m pip install --disable-pip-version-check --timeout 60 --retries 3 "PyInstaller>=6"
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[build] Could not install PyInstaller; continuing with the script launchers." -ForegroundColor Yellow
        return
    }
    & $venvPython (Join-Path $root "tools\make_icons.py")
    if ($LASTEXITCODE -ne 0) {
        Write-Host "[build] Icon generation failed; continuing with the script launchers." -ForegroundColor Yellow
        return
    }
    foreach ($spec in @("tools\capio_reader_onedir.spec", "tools\capio_float_onedir.spec")) {
        & $venvPython -m PyInstaller (Join-Path $root $spec) --noconfirm
        if ($LASTEXITCODE -ne 0) {
            Write-Host "[build] $spec failed; continuing with whatever was built." -ForegroundColor Yellow
            return
        }
    }
    Write-Host "[build] Executables built in dist\CapioReader and dist\CapioFloat."
}

try { $Host.UI.RawUI.WindowTitle = "Capio Setup" } catch { }

# A configured installation can start directly from its own environment.
# Avoid probing the system Python and importing the full dependency stack
# in a separate process on every launch. SetupOnly retains the full check.
$requirementsHash = (
    Get-FileHash -Algorithm SHA256 -LiteralPath $requirements |
        ForEach-Object { $_.Hash }
) -join ":"
$marker = Join-Path $venv ".harmony-requirements.sha256"
$installedHash = ""
if (Test-Path -LiteralPath $marker) {
    $installedHash = (Get-Content -LiteralPath $marker -Raw).Trim()
}
$dependencyFiles = @(
    "PySide6\__init__.py", "pymupdf\__init__.py", "requests\__init__.py",
    "PIL\__init__.py", "mammoth\__init__.py", "mss\__init__.py",
    "langdetect\__init__.py", "edge_tts\__init__.py"
)
$missingDependency = $dependencyFiles | Where-Object {
    -not (Test-Path -LiteralPath (Join-Path $venv "Lib\site-packages\$_"))
}
if (-not $SetupOnly -and $installedHash -eq $requirementsHash `
        -and (Test-Path -LiteralPath $venvPython) `
        -and (Test-Path -LiteralPath $venvPythonw) `
        -and -not $missingDependency) {
    New-CapioShortcuts
    Start-Capio
    exit 0
}

function Stop-WithGuidance([string]$message, [string]$url = "") {
    Write-Host ""
    Write-Host $message -ForegroundColor Red
    if ($url) {
        Write-Host $url -ForegroundColor Cyan
        try {
            Start-Process $url
        }
        catch {
            Write-Host "Open the link above in your browser."
        }
    }
    Write-Host ""
    Read-Host "Press Enter to close"
    exit 1
}

function Test-PythonVersion($command, [string[]]$prefix) {
    $versionText = & $command @prefix -c "import sys; print('%s.%s' % sys.version_info[:2])" 2>$null
    if ($LASTEXITCODE -ne 0) {
        return $null
    }
    try {
        return [version]($versionText | Select-Object -Last 1)
    }
    catch {
        return $null
    }
}

$pythonCommand = $null
$pythonPrefix = @()
$launcher = Get-Command "py.exe" -ErrorAction SilentlyContinue
if ($launcher) {
    $candidateVersion = Test-PythonVersion $launcher.Source @("-3")
    if ($candidateVersion) {
        $pythonCommand = $launcher.Source
        $pythonPrefix = @("-3")
    }
}

if (-not $pythonCommand) {
    $python = Get-Command "python.exe" -ErrorAction SilentlyContinue
    if ($python) {
        $candidateVersion = Test-PythonVersion $python.Source @()
        if ($candidateVersion) {
            $pythonCommand = $python.Source
        }
    }
}

if (-not $pythonCommand) {
    # Fall back to direct install locations. PATH may only carry the
    # Microsoft Store execution-alias stub, which is unreliable here.
    $pythonDirs = @(
        (Join-Path $env:LOCALAPPDATA "Programs\Python"),
        "C:\Program Files"
    )
    foreach ($dir in $pythonDirs) {
        if (-not (Test-Path -LiteralPath $dir)) { continue }
        $found = Get-ChildItem -LiteralPath $dir -Directory -Filter "Python3*" -ErrorAction SilentlyContinue |
            Sort-Object Name -Descending
        foreach ($candidateDir in $found) {
            $candidate = Join-Path $candidateDir.FullName "python.exe"
            if (-not (Test-Path -LiteralPath $candidate)) { continue }
            $candidateVersion = Test-PythonVersion $candidate @()
            if ($candidateVersion) {
                $pythonCommand = $candidate
                break
            }
        }
        if ($pythonCommand) { break }
    }
}

if (-not $pythonCommand) {
    Stop-WithGuidance `
        "Python 3.10 or newer is required. Install Python for Windows, enable the Python Launcher, then run this file again." `
        "https://www.python.org/downloads/windows/"
}
if ($candidateVersion -lt [version]"3.10") {
    Stop-WithGuidance `
        "Python 3.10 or newer is required. The detected version is $candidateVersion. Install a newer Python, then run this file again." `
        "https://www.python.org/downloads/windows/"
}

Write-Host ""
Write-Host "Capio setup" -ForegroundColor Cyan
Write-Host "[1/4] Using Python $candidateVersion ($pythonCommand)"

$venvBroken = $false
if (Test-Path -LiteralPath $venvPython) {
    & $venvPython -c "import sys" 2>$null | Out-Null
    $venvBroken = ($LASTEXITCODE -ne 0)
}
if ($venvBroken) {
    # A half-created environment from an interrupted first run: move it
    # aside (nothing is deleted) and create a clean one.
    $broken = Join-Path $root (".venv-broken-" + (Get-Date -Format "yyyyMMddHHmmss"))
    Write-Host "The existing environment is damaged; moving it to $broken and recreating it..."
    Move-Item -LiteralPath $venv -Destination $broken
}

if (-not (Test-Path -LiteralPath $venvPython)) {
    Write-Host "[2/4] Creating the private project environment (one time only)..."
    & $pythonCommand @pythonPrefix -m venv $venv
    if ($LASTEXITCODE -ne 0) {
        Stop-WithGuidance "Could not create the project Python environment."
    }
}

$dependenciesWork = $false
if ($installedHash -eq $requirementsHash) {
    & $venvPython -c "import PySide6, pymupdf, requests, PIL, mammoth, mss, langdetect, edge_tts" 2>$null
    $dependenciesWork = ($LASTEXITCODE -eq 0)
}

if (-not $dependenciesWork) {
    Write-Host "[3/4] Downloading and installing required libraries. This can take several minutes; progress is shown below..." -ForegroundColor Yellow
    $pipOk = $false
    foreach ($pipAttempt in 1..2) {
        & $venvPython -m pip install --disable-pip-version-check --timeout 60 --retries 3 -r $requirements[0] -r $requirements[1]
        if ($LASTEXITCODE -eq 0) {
            $pipOk = $true
            break
        }
        if ($pipAttempt -eq 1) {
            Write-Host "Installation hit a network problem; retrying once..." -ForegroundColor Yellow
        }
    }
    if (-not $pipOk) {
        Stop-WithGuidance "Library installation failed. Check your internet connection and try again."
    }
    Set-Content -LiteralPath $marker -Value $requirementsHash -Encoding ASCII
    Build-CapioExes
}
else {
    Write-Host "[3/4] Required libraries are already installed."
}

if ($SetupOnly) {
    Write-Host "Setup check completed successfully." -ForegroundColor Green
    exit 0
}

Write-Host "[4/4] Creating desktop shortcuts for this copy..."
New-CapioShortcuts
Write-Host "Starting $entryPoint... (this setup window will close; Capio opens in its own window)" -ForegroundColor Green
Start-Capio
