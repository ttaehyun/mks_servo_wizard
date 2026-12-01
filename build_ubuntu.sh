#!/usr/bin/env bash
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "============================================================"
echo " [1/4] Ubuntu 필수 시스템 라이브러리 확인 및 설치 (PyQt6 & CAN)"
echo "============================================================"
sudo apt-get update
sudo apt-get install -y \
    python3-venv python3-pip \
    can-utils libusb-1.0-0 \
    libxcb-cursor0 libxkbcommon-x11-0 libxcb-icccm4 libxcb-image0 \
    libxcb-keysyms1 libxcb-randr0 libxcb-render-util0 libxcb-shape0 \
    fonts-noto-cjk

echo ""
echo "============================================================"
echo " [2/4] Python 가상환경 생성 및 패키지 설치"
echo "============================================================"
python3 -m venv .venv_ubuntu
source .venv_ubuntu/bin/activate
pip install --upgrade pip
pip install -r requirements_ubuntu.txt

echo ""
echo "============================================================"
echo " [3/4] 단일 실행 파일 (Linux Standalone Binary) 빌드 중..."
echo "============================================================"
pyinstaller --noconfirm --clean --onefile --windowed \
    --name "MKS_Servo_Wizard" \
    --hidden-import=can.interfaces.socketcan \
    --hidden-import=can.interfaces.gs_usb \
    --hidden-import=can.interfaces.slcan \
    --hidden-import=gs_usb \
    --hidden-import=usb \
    main_wizard.py

chmod +x "$SCRIPT_DIR/dist/MKS_Servo_Wizard"

# 기존 설정 파일(기어 감속비, 커스텀 매크로)이 있으면 실행 파일 옆으로 자동 복사
if [ -f "$SCRIPT_DIR/wizard_config.json" ]; then
    cp -f "$SCRIPT_DIR/wizard_config.json" "$SCRIPT_DIR/dist/wizard_config.json"
fi

echo ""
echo "============================================================"
echo " [4/4] Ubuntu 바탕화면 / 앱 메뉴 바로가기 아이콘 생성"
echo "============================================================"
APP_EXEC="$SCRIPT_DIR/dist/MKS_Servo_Wizard"
DESKTOP_ENTRY="[Desktop Entry]
Type=Application
Name=MKS Servo Wizard
Comment=MKS SERVO42D/57D CAN Debugger & Motion Tester
Exec=\"$APP_EXEC\"
Path=$SCRIPT_DIR/dist
Terminal=false
Categories=Development;Utility;Robotics;
StartupNotify=true
"

mkdir -p "$HOME/.local/share/applications"
echo "$DESKTOP_ENTRY" > "$HOME/.local/share/applications/mks_servo_wizard.desktop"
chmod +x "$HOME/.local/share/applications/mks_servo_wizard.desktop"

for DDIR in "$HOME/Desktop" "$HOME/바탕화면"; do
    if [ -d "$DDIR" ]; then
        echo "$DESKTOP_ENTRY" > "$DDIR/MKS_Servo_Wizard.desktop"
        chmod +x "$DDIR/MKS_Servo_Wizard.desktop"
        gio set "$DDIR/MKS_Servo_Wizard.desktop" metadata::trusted true 2>/dev/null || true
    fi
done

echo ""
echo "✅ 빌드 완료!"
echo "   • 실행 파일 위치 : $SCRIPT_DIR/dist/MKS_Servo_Wizard"
echo "   • 바로 실행하기  : ./dist/MKS_Servo_Wizard"
echo "   • CAN 어댑터 활성화 (최초 연결 시): ./setup_can0.sh"
