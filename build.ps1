$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
dotnet publish drive -c Release -r win-x64 --self-contained true -o build/host
if ($LASTEXITCODE) { throw 'Host build failed' }
.venv\Scripts\pyinstaller.exe --noconfirm --windowed --name SaboDrive --collect-submodules telethon --hidden-import win32timezone --add-data "build/host;host" main.py
if ($LASTEXITCODE) { throw 'Packaging failed' }
& "$HOME\AppData\Local\Programs\Inno Setup 6\ISCC.exe" /Qp setup.iss
if ($LASTEXITCODE) { throw 'Installer build failed' }
