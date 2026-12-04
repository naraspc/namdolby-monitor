import argparse
from datetime import date, datetime, timedelta, timezone
import json
import logging
import math
import os
from pathlib import Path
import re
import time
from urllib.request import Request, urlopen
from urllib.error import URLError

from playwright.sync_api import sync_playwright, Error as PlaywrightError
from browser import MegaboxBrowser, VerificationError, AccessRestricted, DateUnverified, DatePageUnchanged, THEATER_URL, wait_for_diagnostic_enter
from domain import find_central_block_pairs

BASE_DIR = Path(__file__).resolve().parent
KST = timezone(timedelta(hours=9))
DEFAULT_SCAN_START_DATE = '2026-12-16'


def validate_request_intervals(config: dict) -> None:
    # 잘못된 설정으로 최소 대기 시간이 무효화되지 않도록 실행 전에 검증한다.
    for name, minimum in (('poll_interval_seconds', 900), ('action_interval_seconds', 1),
                          ('action_jitter_min_seconds', 0), ('action_jitter_max_seconds', 0)):
        value = config.get(name)
        if (type(value) not in (int, float) or not math.isfinite(value) or value < minimum):
            raise ValueError(f'{name}: {minimum} 이상의 유한한 숫자를 입력하세요.')
    if config['action_jitter_min_seconds'] > config['action_jitter_max_seconds']:
        raise ValueError('추가 대기 최솟값은 최댓값보다 클 수 없습니다.')


def migrate_default_action_intervals(config: dict) -> None:
    # 이전 기본값만 변경하여 직접 지정한 조회 간격은 보존한다.
    interval_keys = ('action_interval_seconds', 'action_jitter_min_seconds', 'action_jitter_max_seconds')
    if all(type(config.get(key)) in (int, float) for key in interval_keys):
        if tuple(config[key] for key in interval_keys) == (3, 1, 3):
            config.update(dict(zip(interval_keys, (1, 0, 1))))


def load_config(*, notification_only: bool = False) -> dict:
    config_path = BASE_DIR / 'config.json'
    if not config_path.exists():
        raise ValueError('config.example.json을 config.json으로 복사하고 실제 선택자를 설정하세요.')
    config = json.loads(config_path.read_text(encoding='utf-8'))
    if not notification_only and config.get('permission_confirmed') is not True:
        raise ValueError('메가박스의 자동 조회 허용 여부를 확인한 뒤 permission_confirmed를 설정하세요.')
    if notification_only:
        topic = config.get('ntfy_topic', '')
        if not isinstance(topic, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', topic):
            raise ValueError('config.json에 유효한 ntfy_topic을 설정하세요.')
        return config
    migrate_default_action_intervals(config)
    validate_request_intervals(config)
    # 기존 설정 파일에도 기본 개봉일을 적용한다.
    config['scan_start_date'] = date.fromisoformat(config.get('scan_start_date', DEFAULT_SCAN_START_DATE)).isoformat()
    topic = config.get('ntfy_topic', '')
    if topic and not re.fullmatch(r'[A-Za-z0-9_-]+', topic):
        raise ValueError('ntfy_topic에는 영문, 숫자, 하이픈, 밑줄만 사용할 수 있습니다.')
    return config


class Notifier:
    def __init__(self, config: dict):
        self.topic = config.get('ntfy_topic', '')
        self.state_path = BASE_DIR / 'notifications.json'
        self.sent = set(json.loads(self.state_path.read_text(encoding='utf-8'))) if self.state_path.exists() else set()

    def send(self, message: str) -> bool:
        # 실제 알림과 테스트가 같은 전송 경로를 사용하도록 분리한다.
        now = datetime.now(KST).strftime('%Y-%m-%d %H:%M:%S KST')
        body = f'{message}\n확인: {now}\n{THEATER_URL}'
        print('\n' + body + '\n', flush=True)
        if os.name == 'nt':
            import winsound
            winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
        if self.topic:
            # 알림 토큰은 환경 변수로만 받는다. 메가박스/결제 자격 증명은 사용하지 않는다.
            headers = {'Title': 'Namdolby seat monitor', 'Priority': '5', 'Click': THEATER_URL}
            token = os.environ.get('NTFY_TOKEN')
            if token:
                headers['Authorization'] = f'Bearer {token}'
            request = Request(f'https://ntfy.sh/{self.topic}', data=body.encode('utf-8'), headers=headers, method='POST')
            try:
                with urlopen(request, timeout=10) as response:
                    if not 200 <= response.status < 300:
                        raise RuntimeError(f'ntfy status: {response.status}')
            except (URLError, TimeoutError, RuntimeError) as error:
                logging.error('휴대폰 알림 실패(PC 출력은 완료): %s', error)
                return False
            logging.info("ntfy 서버가 알림을 수락했습니다. 휴대폰에서 수신 여부를 확인하세요.")
        return True

    def notify_once(self, key: str, message: str) -> None:
        if key in self.sent or not self.send(message):
            return  # 전송 실패는 성공으로 저장하지 않는다.
        self.sent.add(key)
        temporary = self.state_path.with_suffix('.tmp')
        temporary.write_text(json.dumps(sorted(self.sent), ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(self.state_path)


    def notify_pairs(self, showtime, labels: list[str]) -> None:
        # 기존 버전의 콤마 구분 좌석 기록도 존중한다.
        keys = [(label, f'pair|{showtime.key}|{label.replace("+", ", ")}') for label in labels]
        new_pairs = [(label, key) for label, key in keys if key not in self.sent]
        if not new_pairs:
            return
        message = (f'G/H/I 중앙 2연석 확인!\n{showtime.movie}\n{showtime.date} {showtime.time}'
                   f'\n우선 조합: {labels[0]}\n신규 조합: ' + ', '.join(label for label, _ in new_pairs))
        if not self.send(message):
            return
        self.sent.update(key for _, key in new_pairs)
        temporary = self.state_path.with_suffix('.tmp')
        temporary.write_text(json.dumps(sorted(self.sent), ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(self.state_path)


def scan_date_showtimes(browser: MegaboxBrowser, notifier: Notifier, config: dict,
                        selected_date: str) -> bool:
    # 날짜를 선택한 직후 그 날짜의 회차부터 검사한다.
    browser.open_date(selected_date)
    showtimes = [showtime for showtime, _ in browser.read_showtimes(selected_date)]
    logging.info('%s / 대상 돌비 회차 %s개', selected_date, len(showtimes))
    for showtime in showtimes:
        notifier.notify_once(f'opened|{showtime.movie}',
                             f'{showtime.movie} 남돌비 상영 회차 확인\n{showtime.date} {showtime.time}\nG/H/I열 좌석은 아직 확인되지 않았습니다.')
        logging.info('%s %s %s / 잔여 %s석', showtime.movie, showtime.date, showtime.time, showtime.remaining)
        if showtime.remaining < 2:
            continue
        # 현재 일정 화면에서 회차를 찾는다. 좌석 화면에서 돌아온 뒤에는 새 DOM을 읽는다.
        current = [(item, button) for item, button in browser.read_showtimes(selected_date)
                   if item.key == showtime.key]
        if len(current) != 1:
            raise VerificationError('회차 정보가 바뀌었습니다. 다음 조회에서 다시 확인합니다.')
        current_showtime, button = current[0]
        if current_showtime.remaining < 2:
            logging.info('%s %s / 잔여석 감소로 좌석 조회 생략', selected_date, showtime.time)
            continue
        seats = browser.read_seats(current_showtime, button)
        pairs = find_central_block_pairs(seats)
        labels = [f'{left.label}+{right.label}' for left, right in pairs]
        logging.info('%s %s / G/H/I 중앙 2연석 %s', selected_date, showtime.time,
                     ', '.join(labels) or '없음')
        if pairs:
            notifier.notify_pairs(current_showtime, labels)
        # 다음 회차 또는 다음 날짜를 검사할 수 있도록 현재 날짜의 시간표로 돌아간다.
        browser.restore_schedule(selected_date)
    return False


def scan_showtimes(browser: MegaboxBrowser, notifier: Notifier, config: dict,
                   *, refresh_schedule: bool = True) -> bool:
    # 첫 스캔은 사용자가 로그인한 기존 시간표를 그대로 사용한다.
    if refresh_schedule:
        browser.open_schedule()
    scan_start_date = max(datetime.now(KST).date(),
                          date.fromisoformat(config.get('scan_start_date', DEFAULT_SCAN_START_DATE))).isoformat()
    logging.info('스캔 시작일: %s / 이전 날짜는 클릭하지 않습니다.', scan_start_date)
    processed_dates = set()
    unverified = set()
    page_moves = 0
    partial_scan = False
    while True:
        # 같은 화면에 비활성 날짜와 활성 날짜가 섞여 있어도 활성 날짜는 모두 검사한다.
        # 매번 화면을 다시 읽으므로 검사 도중 새로 열린 날짜도 다음 반복에서 확인한다.
        date_statuses = sorted((day, enabled) for day, enabled in browser.list_date_statuses()
                               if day >= scan_start_date)
        pending_dates = [day for day, enabled in date_statuses
                         if enabled and day not in processed_dates]
        if pending_dates:
            selected_date = pending_dates[0]
            logging.info('날짜 선택 및 검사 시작: %s', selected_date)
            try:
                if scan_date_showtimes(browser, notifier, config, selected_date):
                    return True
            except DateUnverified as error:
                logging.warning('%s', error)
                unverified.add(selected_date)
            processed_dates.add(selected_date)
            continue

        # 마지막 표시 날짜가 비활성이라면 현재 예매 범위의 끝으로 판단한다.
        # 비활성 날짜를 영구 저장하지 않고 다음 스캔에서 새 시간표로 다시 확인한다.
        if date_statuses and not date_statuses[-1][1]:
            logging.info('예매 비활성 구간 도달: %s / 이번 스캔 종료', date_statuses[-1][0])
            break

        # 현재 날짜 목록의 검사 대상이 모두 처리된 경우에만 다음 날짜 보기를 누른다.
        if page_moves >= 60:
            raise VerificationError('달력 페이지 안전 한도에 도달했습니다.')
        logging.info('현재 날짜 목록 검사 완료. 다음 날짜 목록 확인')
        try:
            if not browser.advance_date_page():
                break
        except DatePageUnchanged as error:
            # 다음 목록 확인만 실패한 경우 재클릭하지 않고 기존 조회 주기로 돌아간다.
            browser.check_access()
            logging.warning('%s 이번 순회만 부분 완료 처리합니다.', error)
            partial_scan = True
            break
        page_moves += 1
    logging.info('조회 %s: 대상 %s개 날짜, 미확인 날짜 %s',
                 '부분 완료' if partial_scan else '종료', len(processed_dates), sorted(unverified))
    return False


def stop_for_access_restriction(notifier: Notifier, page, error: AccessRestricted) -> None:
    logging.error('자동화 안전 중단: %s', error)
    # 이전 실행의 알림 이력으로 제한 경고가 누락되지 않도록 매번 직접 발송한다.
    notifier.send(f'[긴급] 남돌비 자동화 중단\n{error}\n자동 재시도하지 않습니다. PC 화면을 직접 확인하세요.')
    print('자동화가 중단되었습니다. 브라우저를 확인하고 Enter를 누르면 종료합니다: ', end='', flush=True)
    wait_for_diagnostic_enter(page)


def main() -> None:
    parser = argparse.ArgumentParser(description='남돌비 G/H/I열 중앙 2연석 확인 도구')
    parser.add_argument('mode', choices=('scan', 'monitor', 'notify-test'), help='1회 조회 / 주기 조회 / 알림 테스트')
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s',
                        handlers=[logging.StreamHandler(), logging.FileHandler(BASE_DIR / 'monitor.log', encoding='utf-8')])
    if args.mode == 'notify-test':
        # 메가박스에 접속하지 않고, 중복 알림 기록에도 테스트를 남기지 않는다.
        config = load_config(notification_only=True)
        if not Notifier(config).send('[테스트] 남돌비 알림 수신 확인 — 실제 빈자리 발견 아님'):
            raise SystemExit(1)
        return
    config = load_config()
    with sync_playwright() as playwright:
        # 일반 Chromium 사용. 자동화 차단 우회, 프록시, 계정 인증 자동화는 사용하지 않는다.
        browser = playwright.chromium.launch(headless=False, args=['--start-maximized'])
        context = browser.new_context(locale='ko-KR', timezone_id='Asia/Seoul', no_viewport=True)
        page = context.new_page()
        try:
            megabox = MegaboxBrowser(page, config)
            notifier = Notifier(config)
            # 로그인은 사용자에게 맡기며 인증 정보나 쿠키를 파일에 저장하지 않는다.
            megabox.open_schedule()
            print('브라우저에서 메가박스에 직접 로그인한 뒤 남돌비 상영시간표로 돌아오세요.')
            print('로그인과 페이지 이동을 마쳤으면 PowerShell에서 Enter: ', end='', flush=True)
            if not wait_for_diagnostic_enter(page):
                return
            megabox.check_access()
            first_scan = True
            while True:
                try:
                    scan_showtimes(megabox, notifier, config, refresh_schedule=not first_scan)
                    first_scan = False
                except AccessRestricted:
                    raise
                except (VerificationError, PlaywrightError, ValueError) as error:
                    megabox.raise_if_access_blocked()
                    logging.error('조회 미확인: %s', error)
                    notifier.notify_once('verification_failed', '남돌비 조회 미확인. 자동 조회를 중단했습니다. monitor.log를 확인하세요.')
                    # 접근 제한/선택자 오류를 빈 좌석 또는 매진으로 처리하지 않는다.
                    print('조회 중단. 화면을 확인한 뒤 PowerShell에서 Enter를 누르면 종료합니다: ', end='', flush=True)
                    wait_for_diagnostic_enter(page)
                    break
                if args.mode == 'scan':
                    break
                # 대기 후 시간표를 새로 열고 KST 기준 시작일을 다시 계산한다.
                logging.info('다음 스캔까지 %s초 대기. 이후 시작일을 다시 계산합니다.',
                             config['poll_interval_seconds'])
                megabox.wait_between_scans(config['poll_interval_seconds'])
        except AccessRestricted as error:
            stop_for_access_restriction(notifier, page, error)
        except (VerificationError, PlaywrightError) as error:
            # 초기 진입이나 대기 중 브라우저 오류와 제한 응답이 함께 발생할 수 있다.
            if megabox.access_denied:
                stop_for_access_restriction(notifier, page, AccessRestricted(
                    megabox.access_restriction_reason or '접근 제한 감지'))
            else:
                raise
        finally:
            context.close()
            browser.close()


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, OSError) as error:
        logging.error('%s', error)
        raise SystemExit(1)
    except KeyboardInterrupt:
        print('\n모니터링을 종료합니다.')
