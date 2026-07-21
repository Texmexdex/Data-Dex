# Sets up a private, self-contained Python in .\python so the app can run
# on a computer that has no Python installed. Needs internet only once.
$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

$pyVersion = "3.11.9"
$embedUrl  = "https://www.python.org/ftp/python/$pyVersion/python-$pyVersion-embed-amd64.zip"
$getPipUrl = "https://bootstrap.pypa.io/get-pip.py"
$cache     = Join-Path $PSScriptRoot ".cache"
$pyDir     = Join-Path $PSScriptRoot "python"
$zipPath   = Join-Path $cache "python-embed.zip"
$getPip    = Join-Path $cache "get-pip.py"

New-Item -ItemType Directory -Force -Path $cache | Out-Null

Write-Host "[bootstrap] Downloading private Python $pyVersion ..."
if (-not (Test-Path $zipPath)) {
    Invoke-WebRequest -Uri $embedUrl -OutFile $zipPath
}

Write-Host "[bootstrap] Extracting Python ..."
if (Test-Path $pyDir) { Remove-Item -Recurse -Force $pyDir }
Expand-Archive -Path $zipPath -DestinationPath $pyDir -Force

# Enable site-packages and make app modules importable.
$pth = Get-ChildItem -Path $pyDir -Filter "*._pth" | Select-Object -First 1
if ($pth) {
    $lines = Get-Content $pth.FullName
    $lines = $lines | ForEach-Object { $_ -replace '^#\s*import site', 'import site' }
    if ($lines -notcontains "Lib\site-packages") { $lines += "Lib\site-packages" }
    if ($lines -notcontains "..") { $lines += ".." }
    Set-Content -Path $pth.FullName -Value $lines
}

Write-Host "[bootstrap] Installing pip ..."
if (-not (Test-Path $getPip)) {
    Invoke-WebRequest -Uri $getPipUrl -OutFile $getPip
}
& "$pyDir\python.exe" $getPip --no-warn-script-location
if ($LASTEXITCODE -ne 0) { throw "pip bootstrap failed" }

Write-Host "[bootstrap] Installing dependencies (a few minutes) ..."
& "$pyDir\python.exe" -m pip install --no-warn-script-location -r (Join-Path $PSScriptRoot "requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "dependency install failed" }

Write-Host "[bootstrap] Private Python is ready."
