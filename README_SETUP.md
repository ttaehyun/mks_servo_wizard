# MKS_Servo_Wizard — Windows 10/11 환경 구축 및 사용 가이드

**Makerbase MKS SERVO42D / 57D (CAN V1.0.9)** 폐루프 스텝모터(1축 단독 ~ 6축 J1~J6 다축)를 **MKS CANable V2.0 (`candleLight` 펌웨어, 500Kbps)** 어댑터로 테스트·디버깅하기 위한 전용 GUI 유틸리티입니다.

---

## 1. 하드웨어 및 Windows `candleLight (gs_usb)` 드라이버 준비

### 1-1. MKS CANable V2.0 펌웨어 확인 (`candleLight`)
`python-can`의 네이티브 `gs_usb` 백엔드로 통신하려면 어댑터에 **`candleLight` 펌웨어**가 올라가 있어야 합니다. (`slcan` 가상 COM 포트 펌웨어가 아닌지 확인하세요.)

1. **장치 관리자 확인**:
   - USB 연결 시 장치 관리자의 **범용 직렬 버스 장치(Universal Serial Bus devices)** 아래에 `candleLight USB to CAN adapter` 또는 `gs_usb` 장치가 표시되면 정상입니다.
   - 만약 **포트(COM & LPT)** 아래에 `USB 직렬 장치 (COMx)`로만 잡힌다면 현재 `slcan` 펌웨어 상태이므로 아래 웹 업데이터로 펌웨어를 변경하세요.
2. **`candleLight` 펌웨어 플래싱 방법 (필요한 경우에만 수행)**:
   - MKS CANable V2.0 보드의 **`BOOT` 두 핀을 점퍼캡으로 단락**시킨 상태에서 PC USB에 연결합니다.
   - Chrome/Edge 브라우저에서 `https://canable.io/updater/canable2.html` 에 접속합니다.
   - 드롭다운에서 **`candlelight`** 를 선택하고 **`Connect and Update`** 를 클릭한 뒤 `DFU in FS Mode` 장치를 선택해 업로드합니다.
   - 업로드 완료 후 USB를 분리하고 **`BOOT` 점퍼캡을 반드시 제거**한 뒤 다시 연결합니다.

### 1-2. Windows 10/11 `WinUSB` 드라이버 매핑 (Zadig)
Windows 10/11에서는 `candleLight` 연결 시 자동으로 `WinUSB` 드라이버가 설치됩니다. 만약 연결 시 장치를 찾지 못하거나 느낌표가 뜨면 **Zadig**으로 1회 매핑해 주세요.

1. [Zadig 공식 사이트](https://zadig.akeo.ie/)에서 실행 파일을 내려받아 실행합니다.
2. 상단 메뉴 **`Options` -> `List All Devices`** 를 체크합니다.
3. 드롭다운에서 **`candleLight USB to CAN adapter (Interface 0)`** 를 선택합니다.
4. 화살표 우측 대상 드라이버를 **`WinUSB`** 로 맞춘 뒤 **`Replace Driver` (또는 `Install Driver`)** 를 클릭합니다.
5. 본 프로그램은 `libusb-package`를 통해 `libusb-1.0.dll`을 자동으로 내장 로드하므로 별도의 DLL 파일 복사 작업이 필요하지 않습니다.

### 1-3. 모터 전원 및 CAN 배선 체크리스트 (매뉴얼 V1.0.9 기준)
- **전원**: MKS SERVO42D / 57D에 **DC 12V ~ 24V** 전원을 인가합니다. (전원 인가 상태에서 커넥터를 핫플러그하지 마세요.)
- **모터 기본 통신 설정 확인 (OLED 메뉴)**:
  - `Mode` : **`SR_vFOC` (`05`)** 권장 (`CR_vFOC` 등 펄스 모드 상태여도 본 프로그램의 Control Table에서 `05: SR_vFOC`로 원클릭 전환 가능)
  - `CanRate` : **`500K`** (기본값)
  - `CanID` :
    - **1개 단독 연결 시**: 기본값 `01` 그대로 스캔 가능 (새 모터 여러 개를 `ID 1~6`으로 나눌 때는 1개씩 연결하여 Control Table의 `Slave CAN ID (0x8B)`로 각각 변경하세요.)
    - **여러 개(2~6축) 연결 시**: 각 모터 ID가 겹치지 않도록 `1, 2, 3, 4, 5, 6` 등으로 설정
- **120Ω 종단 저항**:
  - **1개 단독 연결**: 종단 저항 점퍼 불필요.
  - **다축 데이지체인 연결**: 버스 양 끝단(CANable V2.0의 `120R` 점퍼 ON + 마지막 축 모터의 `120Ω` 스위치/점퍼 ON)에만 활성화하고, 어댑터와 모터 간 `GND`를 공통 연결하세요.

---

## 2. Python 가상환경 설치 및 실행 방법

PowerShell 기준 프로젝트 폴더(`motor-test-program`)에서 아래 명령어를 실행합니다.

```powershell
# 1. 가상환경 생성 (최초 1회)
python -m venv .venv

# 2. 필수 패키지 설치 (최초 1회)
.\.venv\Scripts\pip install -r requirements.txt

# 3. MKS_Servo_Wizard GUI 실행
.\.venv\Scripts\python main_wizard.py
```

> **💡 하드웨어 없이 미리보기 테스트하기**
> 상단 툴바의 인터페이스 선택창에서 **`Mock (가상 모터 시뮬레이터)`** 를 선택하고 **`[Connect]` -> `[Scan Motors]`** 를 누르면, 실물 장비 없이도 가상 6축(J1~J6: SERVO57D/42D) 환경에서 원형 다이얼·기어 감속비·Control Table·자동 왕복 매크로를 모두 테스트할 수 있습니다.

---

## 3. PyInstaller 단일 실행 파일(`.exe`) 빌드 방법

UI 및 기능 점검이 끝난 뒤 단일 Windows 실행 파일(`dist\MKS_Servo_Wizard.exe`)로 패키징할 때 실행합니다.

### 배치 스크립트 실행
```powershell
.\build_exe.bat
```

### 또는 직접 명령어 실행
```powershell
.\.venv\Scripts\pyinstaller --noconfirm --clean --onefile --windowed ^
  --name "MKS_Servo_Wizard" ^
  --hidden-import=can.interfaces.gs_usb ^
  --hidden-import=gs_usb ^
  --hidden-import=usb ^
  --collect-binaries libusb_package ^
  main_wizard.py
```
빌드가 완료되면 `dist\MKS_Servo_Wizard.exe` 파일 하나만 다른 Windows 10/11 PC로 복사해 바로 실행할 수 있습니다.
