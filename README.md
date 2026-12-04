# 남돌비 2연석 모니터 — 공개 조회 전용판 (v0.21-public)

메가박스 남양주현대아울렛 스페이스원 돌비시네마의 듄: 파트 3와 어벤져스: 둠스데이 상영 회차 및 G·H·I열 중앙 2연석의 판매 가능 여부를 확인하고 PC와 휴대폰으로 알려주는 Python/Playwright 프로그램입니다.

## 제작 및 공개 취지

메가박스로부터 자동 조회에 대한 허가를 받은 사용자의 잔여 좌석 확인을 돕기 위해 제작했습니다. 법률 및 서비스 이용약관상 발생할 수 있는 문제를 예방하기 위해 공개판에서는 좌석 선점을 위한 자동 인원 선택, 좌석 선택, 결제 화면 진입 등 예매 관련 기능을 전부 제거했습니다. 조회 및 알림만 제공하며, 실제 예매와 결제는 사용자가 공식 웹사이트에서 직접 진행해야 합니다.

이 저장소는 메가박스의 공식 프로그램이 아니며, 공개 배포나 사용에 대한 메가박스의 승인을 의미하지 않습니다. 이용 전 [메가박스 이용약관](https://www.megabox.co.kr/support/terms)을 확인하고 명시적인 자동 조회 허가를 받으세요. 허용된 요청 빈도와 범위를 준수해야 합니다. 허가가 없거나 철회된 경우 사용하지 마세요. 대량 예매, 재판매, 접근 제한 및 CAPTCHA 우회 목적으로 사용하지 마세요. `permission_confirmed`는 실제 허가를 받은 경우에만 true로 설정합니다.

## 동작 방식

- 직접 로그인 후 오늘과 설정된 시작일 중 늦은 날짜부터 두 영화의 돌비시네마 회차를 확인합니다.
- 잔여석 2석 이상인 회차의 좌석 화면을 읽고, G·H·I열 7~18번 중앙 블록에서 통로를 제외한 33개 인접 2연석 조합을 확인합니다. 좌석을 클릭하거나 점유하지 않습니다.
- 빈자리를 발견하면 PC 및 설정된 ntfy 주제로 알림을 발송합니다. 같은 회차·좌석 조합은 알림 기록이 남아 있는 동안 중복 알림하지 않습니다.
- 최초 안내창은 직접 확인하며, 동일한 안내에 한해 재확인합니다. 알 수 없는 화면, 보안 인증, CAPTCHA, 접근 제한 및 HTTP 403/429를 감지하면 중단하며 자동 재시도하지 않습니다.
- 전체 순회 후 기본 15분 대기한 뒤 다시 조회합니다. 마지막 표시 날짜가 비활성인 경우 해당 순회를 종료하므로 이후 페이지에 별도 활성 날짜가 있으면 탐색하지 못할 수 있습니다.

## 설치 (Windows)

Python 3.11 이상과 Git이 필요합니다. PowerShell에서 다음 명령을 실행합니다.

```powershell
git clone https://github.com/naraspc/namdolby-monitor.git
cd namdolby-monitor
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium
Copy-Item config.example.json config.json
```

`config.json`을 편집하세요. 서비스 제공자의 명시적인 허가를 받은 경우에만 `permission_confirmed`를 true로 변경합니다. 조회 간격은 허가 조건에 맞춰 늘려 설정하세요. 기본 동작 간격은 1~2초이나 실제 허용 빈도를 보장하는 값이 아닙니다. 전체 순회 후 최소 900초 대기합니다.

휴대폰에 ntfy 앱을 설치하고 추측하기 어려운 임의의 주제를 구독한 뒤 `ntfy_topic`에 동일한 값을 넣으면 알림을 받을 수 있습니다. 공개 주제는 타인이 읽을 수 있으므로 개인정보를 포함하지 마세요. 필요하면 환경 변수 `NTFY_TOKEN`으로 인증 토큰을 지정합니다. `config.json`, 토큰, 로그인 정보와 로그는 Git에 올리지 마세요.

## 실행

```powershell
# 알림 테스트 (메가박스 접속 없음)
.\.venv\Scripts\python.exe monitor.py notify-test
# 한 번 조회
.\.venv\Scripts\python.exe monitor.py scan
# 반복 조회
.\.venv\Scripts\python.exe monitor.py monitor
```

브라우저에서 직접 로그인 후 남돌비 시간표로 돌아와 PowerShell에서 Enter를 누릅니다. 종료하려면 Ctrl+C를 누릅니다. 알림은 조회 당시의 상태를 의미하며 예매 가능성이나 좌석 확보를 보장하지 않습니다. CAPTCHA나 제한 경고가 나타나면 프로그램을 종료하고 서비스 제공자에게 문의하세요.

## 테스트

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

`browser.py`는 화면 조회 및 검증, `domain.py`는 2연석 판별, `access_guard.py`는 접근 제한 확인, `monitor.py`는 순회와 알림을 담당합니다. 공개용 테스트 fixture는 실제 관측 배치를 참고해 만든 합성 데이터입니다. 메가박스의 화면 구조가 변경되면 정상적으로 작동하지 않을 수 있으며, 제한 감지가 모든 형태의 경고를 보장하지 않습니다.
