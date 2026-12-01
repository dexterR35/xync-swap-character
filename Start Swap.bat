@echo off
setlocal
cd /d "%~dp0"
if not defined XYNC_SWAP_COMFY_DIR set "XYNC_SWAP_COMFY_DIR=%~dp0..\ComfyUI_windows_portable_nvidia\ComfyUI_windows_portable"
if not defined XYNC_SWAP_PORT set "XYNC_SWAP_PORT=8014"
set "XYNC_SWAP_PYTHON=%XYNC_SWAP_COMFY_DIR%\python_embeded\python.exe"
if not exist "%XYNC_SWAP_PYTHON%" (
  echo Run Install.bat or set XYNC_SWAP_COMFY_DIR to your ComfyUI Portable folder.
  pause
  exit /b 1
)
echo Xync-swap-character is at http://127.0.0.1:%XYNC_SWAP_PORT%/
"%XYNC_SWAP_PYTHON%" -s "%~dp0server.py"
if errorlevel 1 pause

