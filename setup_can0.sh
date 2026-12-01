#!/usr/bin/env bash
set -e

IFACE="${1:-can0}"
BITRATE="${2:-500000}"

if [ "$1" = "--auto" ]; then
    echo "============================================================"
    echo " USB 연결 시 can0 (500Kbps) 자동 활성화 udev 규칙 등록 중..."
    echo "============================================================"
    RULE_FILE="/etc/udev/rules.d/99-mks-canable.rules"
    sudo tee "$RULE_FILE" > /dev/null << 'EOF'
SUBSYSTEM=="net", ACTION=="add", ATTRS{idVendor}=="1d50", ATTRS{idProduct}=="606f", NAME="can0", RUN+="/sbin/ip link set can0 up type can bitrate 500000 restart-ms 100 txqueuelen 1000"
EOF
    sudo udevadm control --reload-rules
    sudo udevadm trigger
    echo "✅ 등록 완료! 이제 MKS CANable V2.0 USB를 꽂기만 하면 자동으로 can0(500Kbps)가 켜집니다."
    exit 0
fi

echo "🔌 $IFACE 인터페이스를 ${BITRATE}bps로 활성화합니다..."
sudo ip link set "$IFACE" down 2>/dev/null || true
sudo ip link set "$IFACE" type can bitrate "$BITRATE" restart-ms 100
sudo ip link set "$IFACE" txqueuelen 1000
sudo ip link set "$IFACE" up
ip -details link show "$IFACE"
echo ""
echo "✅ $IFACE 활성화 완료! 이제 MKS_Servo_Wizard에서 [SocketCAN (Ubuntu can0)]로 Connect 하세요."
