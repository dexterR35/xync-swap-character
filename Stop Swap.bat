@echo off
setlocal
if not defined XYNC_SWAP_PORT set "XYNC_SWAP_PORT=8014"
powershell.exe -NoProfile -Command "$url = 'http://127.0.0.1:' + $env:XYNC_SWAP_PORT; try { if ((Invoke-RestMethod ($url + '/status') -TimeoutSec 5).product -ne 'xync-swap-character') { throw 'This port belongs to another application.' }; Invoke-RestMethod ($url + '/stop') -Method Post -TimeoutSec 5 | Out-Null } catch { Write-Error $_.Exception.Message; exit 1 }"
if errorlevel 1 pause

