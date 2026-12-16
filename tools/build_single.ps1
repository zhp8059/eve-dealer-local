$ErrorActionPreference="Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)
python -m pip install -r requirements.txt "pyinstaller>=6.12,<7"
if($LASTEXITCODE){throw "Install failed"}
python -m PyInstaller --onefile --windowed --clean --name EVE-Dealer --icon app.ico --add-data "app.ico:." --add-data "icons.pack:." --collect-submodules desktop.dealer_ui --collect-submodules app.dealer desktop/main.py
if($LASTEXITCODE){throw "Build failed"}
