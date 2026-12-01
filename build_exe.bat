@echo off
chcp 65001 >nul
echo ============================================================
echo  Building MKS_Servo_Wizard single-file executable (.exe)...
echo ============================================================

if exist ".venv\Scripts\pyinstaller.exe" (
    set PYINSTALLER_CMD=.venv\Scripts\pyinstaller.exe
) else (
    set PYINSTALLER_CMD=pyinstaller
)

%PYINSTALLER_CMD% --noconfirm --clean --onefile --windowed ^
  --name "MKS_Servo_Wizard" ^
  --hidden-import=can.interfaces.gs_usb ^
  --hidden-import=can.interfaces.socketcan ^
  --hidden-import=can.interfaces.slcan ^
  --hidden-import=gs_usb ^
  --hidden-import=usb ^
  --collect-binaries libusb_package ^
  main_wizard.py

if %ERRORLEVEL% EQU 0 (
    echo.
    echo [OK] Build complete: dist\MKS_Servo_Wizard.exe
) else (
    echo.
    echo [ERROR] Build failed with exit code %ERRORLEVEL%.
)
pause
