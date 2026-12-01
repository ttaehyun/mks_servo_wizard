# MKS_Servo_Wizard — Ubuntu (Linux) 포팅 및 실행파일 빌드 가이드

> **핵심 안내**: Windows용 `.exe` 파일은 리눅스(Ubuntu)에서 직접 실행되지 않으므로, **동봉된 `MKS_Servo_Wizard_Ubuntu_Kit.zip` 압축 파일 하나만 Ubuntu PC로 옮겨서 `./build_ubuntu.sh`를 1회 실행**하시면 Windows의 `.exe`와 완전히 똑같은 **리눅스 단일 실행 프로그램(`dist/MKS_Servo_Wizard`)과 바탕화면 아이콘**이 자동으로 만들어집니다!

---

## 1. Ubuntu로 가져갈 파일
현재 폴더에 준비된 **`MKS_Servo_Wizard_Ubuntu_Kit.zip`** 파일 하나만 USB 메모리, 구글 드라이브, 또는 Git으로 Ubuntu PC에 복사한 뒤 압축을 풉니다.
- Windows에서 설정해 두신 기어 감속비(`J2: 30:1` 등)와 커스텀 매크로(`wizard_config.json`)도 그대로 포함되어 있어 Ubuntu에서 똑같이 이어집니다!

---

## 2. Ubuntu에서 단일 실행 파일 빌드하기 (최초 1회, 약 1분 소요)

압축을 푼 폴더에서 터미널을 열고 아래 2줄만 입력합니다:

```bash
chmod +x build_ubuntu.sh setup_can0.sh
./build_ubuntu.sh
```

빌드가 끝나면:
- **`dist/MKS_Servo_Wizard`** 단일 실행 프로그램이 생성됩니다. (이후에는 파이썬 없이 이 파일만 더블클릭하거나 `./dist/MKS_Servo_Wizard`로 실행 가능!)
- Ubuntu **앱 메뉴 및 바탕화면에 `MKS Servo Wizard` 실행 아이콘**도 자동으로 생성됩니다.
  *(Ubuntu 바탕화면 아이콘에 우클릭 → `실행 허용(Allow Launching)`을 한 번 눌러주시면 더블클릭으로 바로 켜집니다.)*

---

## 3. Ubuntu에서 MKS CANable V2.0 (`candleLight`) 연결 방법

Ubuntu 리눅스는 Windows보다 훨씬 간편합니다! Zadig 같은 드라이버 설치가 전혀 필요 없으며, USB를 꽂으면 리눅스 커널이 자동으로 **`can0` (`SocketCAN`)** 네트워크 장치를 잡아줍니다.

### 방법 A: USB 꽂을 때마다 자동으로 켜지게 등록 (최초 1회 — 강력 추천!)
```bash
./setup_can0.sh --auto
```
위 명령을 한 번만 해두면, 앞으로 USB를 꽂기만 해도 자동으로 `can0` (`500Kbps`)가 활성화됩니다!

### 방법 B: 수동으로 `can0` 켜기
```bash
./setup_can0.sh
```

그다음 **`MKS_Servo_Wizard`** 를 실행하면 상단 인터페이스가 자동으로 **`SocketCAN (Ubuntu can0)` / 채널 `can0`** 로 기본 선택되어 있으니 바로 **`[🔌 Connect]`** 만 누르시면 됩니다!
