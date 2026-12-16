# MiralDesk installer for Windows (PowerShell)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path ".venv")) { py -m venv .venv }
& ".venv\Scripts\python.exe" -m pip install --upgrade pip
& ".venv\Scripts\python.exe" -m pip install -r requirements.txt
& ".venv\Scripts\python.exe" -m miral_agent doctor
Write-Host "MiralDesk ready. Try: .venv\Scripts\python.exe -m miral_agent run `"demo goal`" --mock"
