from datetime import date, datetime, timedelta, timezone
import logging
import random
import re
import time
from urllib.parse import urlparse
from playwright.sync_api import Page, Locator, TimeoutError as PlaywrightTimeoutError, Error as PlaywrightError
from access_guard import ACCESS_SNAPSHOT_SCRIPT, classify_access_text
from domain import Seat, Showtime, parse_remaining, parse_target_seat, TARGET_ROWS, EXPECTED_ROW_SIZE

THEATER_URL = 'https://www.megabox.co.kr/theater/time?brchNo=0019'
MOVIES = ('듄: 파트 3', '어벤져스: 둠스데이')
KST = timezone(timedelta(hours=9))
DATE_BUTTON = '#tab02 .date-list .date-area button'
NEXT_BUTTON = '#tab02 button.btn-next'
MOVIE_BLOCK = '#tab02 .theater-list-box .theater-list'
BOOKABLE_CELL = '.time-list-table td[play-de]'
class VerificationError(RuntimeError):
    """접근 제한이나 구조 변경 시 자동 조회를 중단한다."""


class AccessRestricted(VerificationError):
    """인증 또는 접근 제한을 발견하면 이번 실행의 자동화를 종료한다."""


class DateUnverified(VerificationError):
    """상영 날짜를 확정할 수 없는 경우 해당 날짜를 미확인으로 기록한다."""


class DatePageUnchanged(VerificationError):
    """정상 달력이 그대로인 경우 이번 순회만 종료한다."""


def normalize(text: str) -> str:
    return re.sub(r'\s+', '', text).casefold()


def resolve_calendar_days(days: list[int], earliest: date) -> list[date]:
    # 날짜 버튼에서 연월 속성을 확보하지 못했으므로, 순서와 일자만으로 후보를 계산한다.
    # 실제 회차의 play-de와 대조하기 전에는 확정 날짜로 취급하지 않는다.
    if not days:
        raise VerificationError('날짜 버튼을 읽지 못했습니다.')
    first = next((earliest + timedelta(days=i) for i in range(32)
                  if (earliest + timedelta(days=i)).day == days[0]), None)
    if first is None:
        raise VerificationError('달력 날짜를 계산하지 못했습니다.')
    result = [first + timedelta(days=i) for i in range(len(days))]
    if [item.day for item in result] != days:
        raise VerificationError('달력 날짜가 연속되지 않아 자동 해석을 중단합니다.')
    return result


def classify_seat(label: str, classes: str, disabled: bool = False) -> bool:
    # finish 좌석에도 판매가능이라는 텍스트가 들어 있으므로 텍스트만 신뢰하지 않는다.
    tokens = set(classes.split())
    if 'seat-condition' not in tokens:
        raise VerificationError(f'{label}: 좌석 클래스 확인 실패')
    if tokens & {'finish', 'disabled'} or disabled:
        return False
    if tokens - {'jq-tooltip', 'seat-condition', 'standard', 'common', 'view'}:
        raise VerificationError(f'{label}: 새로운 좌석 상태 {classes!r}')
    if 'common' in tokens and '/일반)' in label:
        return True
    raise VerificationError(f'{label}: 좌석 상태 미확인 {classes!r}')


class MegaboxBrowser:
    def __init__(self, page: Page, config: dict):
        self.page = page
        self.action_interval = config['action_interval_seconds']
        self.action_jitter_min = config['action_jitter_min_seconds']
        self.action_jitter_max = config['action_jitter_max_seconds']
        self.page.set_default_timeout(8000)
        self.access_denied = False
        self.access_restriction_reason: str | None = None
        self.calendar_start = None
        # 이번 실행에서 사용자가 확인한 안내 종류별 원문만 재사용한다.
        self.approved_notices: dict[str, str] = {}
        self.page.on('response', self.record_access_status)
        self.page.on('dialog', self.record_access_dialog)

    def record_access_restriction(self, reason: str) -> None:
        # 경고가 화면에서 사라져도 이번 실행에서는 다시 접근하지 않는다.
        if not self.access_denied:
            self.access_restriction_reason = reason
        self.access_denied = True

    def record_access_status(self, response) -> None:
        if urlparse(response.url).hostname in ('megabox.co.kr', 'www.megabox.co.kr') and response.status in (403, 429):
            self.record_access_restriction(f'HTTP {response.status} 접근 제한 응답 감지')

    def record_access_dialog(self, dialog) -> None:
        reason = classify_access_text(dialog.message)
        if reason:
            self.record_access_restriction(reason + ' (브라우저 경고창)')
        # 네이티브 dialog는 처리하지 않으면 Playwright가 멈춘다. 승인하지 않고 닫는다.
        # 일반 HTML 경고창/인증 화면은 건드리지 않는다.
        dialog.dismiss()

    def raise_if_access_blocked(self) -> None:
        if self.access_denied:
            raise AccessRestricted(self.access_restriction_reason or '접근 제한 감지')

    def check_access(self) -> None:
        self.raise_if_access_blocked()
        if urlparse(self.page.url).hostname not in ('megabox.co.kr', 'www.megabox.co.kr'):
            raise VerificationError('메가박스 외부 페이지로 이동했습니다.')
        # 최상위 화면과 보이는 메가박스 iframe을 검사한다. 외부 인증 위젯은 부모 DOM에서 확인한다.
        for frame in self.page.frames:
            if urlparse(frame.url).hostname not in ('megabox.co.kr', 'www.megabox.co.kr'):
                continue
            try:
                if frame.parent_frame is not None and not frame.frame_element().is_visible():
                    continue
                snapshot = frame.evaluate(ACCESS_SNAPSHOT_SCRIPT)
            except PlaywrightError:
                self.raise_if_access_blocked()
                if frame.is_detached():
                    continue
                raise
            reason = ('CAPTCHA 또는 추가 보안 인증 위젯 감지' if snapshot['challenge']
                      else classify_access_text(snapshot['text']))
            if reason:
                self.record_access_restriction(reason)
                self.raise_if_access_blocked()
        self.raise_if_access_blocked()

    def wait_between_scans(self, seconds: float) -> None:
        # 새 요청 없이 현재 화면의 경고와 응답 이벤트를 확인하며 대기한다.
        deadline = time.monotonic() + seconds
        while True:
            self.check_access()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            self.page.wait_for_timeout(min(5, remaining) * 1000)

    def wait_before_action(self) -> None:
        # 최소 조회 간격을 유지하고 추가 대기로 요청 시점의 집중을 완화한다.
        # 자동화 여부를 숨기거나 서비스의 접근 제한을 우회하지 않는다.
        self.raise_if_access_blocked()
        delay_seconds = self.action_interval + random.uniform(
            self.action_jitter_min, self.action_jitter_max
        )
        logging.debug('화면 동작 전 %.2f초 대기', delay_seconds)
        # Playwright 이벤트가 계속 처리되도록 브라우저의 대기 기능을 사용한다.
        self.page.wait_for_timeout(delay_seconds * 1000)
        self.raise_if_access_blocked()
        if self.page.url != 'about:blank':
            self.check_access()

    def open_schedule(self) -> None:
        self.raise_if_access_blocked()
        self.wait_before_action()
        response = self.page.goto(THEATER_URL, wait_until='domcontentloaded')
        self.raise_if_access_blocked()
        if response is not None and response.status in (403, 429):
            self.record_access_restriction(f'HTTP {response.status} 접근 제한 응답 감지')
            self.raise_if_access_blocked()
        if response is None or response.status >= 400:
            raise VerificationError('상영시간표 접근 실패')
        self.check_access()
        try:
            self.page.locator(DATE_BUTTON).first.wait_for(state='attached')
        except PlaywrightTimeoutError:
            self.check_access()
            raise
        self.calendar_start = None
        self.check_access()

    def read_calendar_snapshot(self) -> list[tuple[int, int]]:
        # 버튼 전체 텍스트가 아닌 실제 일자 em을 읽는다. 캐러셀 경계의 잘린 버튼은 제외한다.
        records = self.page.locator(DATE_BUTTON).evaluate_all(r"""buttons => buttons.map((button, index) => {
            const r = button.getBoundingClientRect();
            const x = r.left + r.width / 2;
            let visible = r.width > 0 && r.height > 0 && x >= 0 && x < innerWidth;
            for (let el = button; el && visible; el = el.parentElement) {
                const style = getComputedStyle(el);
                if (style.display === 'none' || style.visibility === 'hidden') visible = false;
                if (el !== button && /hidden|clip|scroll|auto/.test(style.overflowX)) {
                    const b = el.getBoundingClientRect();
                    if (x < b.left || x >= b.right) visible = false;
                }
            }
            const text = (button.querySelector('em')?.textContent || '').trim();
            return {index, text, x, visible};
        })""")
        entries = []
        for record in sorted(records, key=lambda item: item['x']):
            if not record['visible']:
                continue
            match = re.fullmatch(r'(\d{1,2})\s*(?:일)?', record['text'])
            if not match or not 1 <= int(match.group(1)) <= 31:
                raise VerificationError(f'날짜 em 형식 미확인: {record["text"]!r}')
            entries.append((int(match.group(1)), record['index']))
        return entries

    def calendar_buttons(self) -> list[tuple[date, Locator]]:
        # AJAX 로딩이나 날짜 이동 애니메이션 중에는 일부 날짜가 빠져 보일 수 있다.
        # 동일한 정상 목록을 연속 관찰한 뒤에만 날짜를 확정한다.
        deadline = time.monotonic() + 8
        previous = None
        stable_count = 0
        last_error = None
        entries = []
        today = datetime.now(KST).date()
        earliest = self.calendar_start or (today - timedelta(days=2))
        while time.monotonic() < deadline:
            self.check_access()
            try:
                entries = self.read_calendar_snapshot()
                days = [day for day, _ in entries]
                dates = resolve_calendar_days(days, earliest)
                # 사용자가 로그인 후 미래 날짜로 이동했을 수 있다. 실제 회차 날짜는 play-de로 재검증한다.
                stable_count = stable_count + 1 if entries == previous else 1
                previous = entries
                if stable_count >= 3:
                    self.calendar_start = dates[0]
                    logging.info('달력 확인: %s ~ %s / %s개', dates[0], dates[-1], len(dates))
                    return [(day, self.page.locator(DATE_BUTTON).nth(index))
                            for day, (_, index) in zip(dates, entries)]
            except VerificationError as error:
                last_error = error
                previous = None
                stable_count = 0
            self.page.wait_for_timeout(300)
        logging.error('달력 진단: 읽은 일자=%s / 시작 기준=%s / 원인=%s',
                      [day for day, _ in entries], earliest, last_error or '목록 불안정')
        raise VerificationError('달력 날짜 검증 실패. monitor.log의 달력 진단을 확인하세요.')

    @staticmethod
    def date_enabled(button: Locator) -> bool:
        return (button.is_enabled() and 'disabled' not in (button.get_attribute('class') or '').split()
                and button.get_attribute('aria-disabled') != 'true')

    def list_date_statuses(self) -> list[tuple[str, bool]]:
        # 비활성 날짜도 반환해야 스캔 종료 지점을 판단할 수 있다.
        return [(day.isoformat(), self.date_enabled(button))
                for day, button in self.calendar_buttons()]

    def advance_date_page(self) -> bool:
        self.check_access()
        button = self.page.locator(NEXT_BUTTON)
        if button.count() != 1 or not button.is_visible() or not self.date_enabled(button):
            return False
        before = [day for day, _ in self.calendar_buttons()]
        self.wait_before_action()
        button.click()
        deadline = time.monotonic() + 8
        after = None
        while time.monotonic() < deadline:
            self.page.wait_for_timeout(350)
            after = [day for day, _ in self.calendar_buttons()]
            if after != before:
                if after[0] <= before[0] or (after[0] - before[0]).days > len(before):
                    raise VerificationError('다음 날짜 목록이 순서대로 이동하지 않았습니다.')
                return True
        # 정상 달력이 유지된 경우만 복구 대상으로 분리한다. 접근 제한이나 구조 오류는 그대로 중단한다.
        self.check_access()
        if button.count() != 1 or not button.is_visible() or after != before:
            raise VerificationError('다음 날짜 목록 이동 후 달력 상태 미확인')
        if not self.date_enabled(button):
            return False
        raise DatePageUnchanged('다음 날짜 목록이 변경되지 않았습니다.')

    def open_date(self, selected_date: str) -> None:
        for _ in range(60):
            calendar = self.calendar_buttons()
            matches = [button for day, button in calendar
                       if day.isoformat() == selected_date and self.date_enabled(button)]
            if len(matches) == 1:
                button = matches[0]
                break
            # 지나간 날짜나 현재 목록의 비활성 날짜를 찾기 위해 다음 버튼을 반복하지 않는다.
            target_date = date.fromisoformat(selected_date)
            if target_date <= calendar[-1][0]:
                raise DateUnverified(f'{selected_date}: 현재 달력에서 선택 가능한 날짜 버튼 미확인')
            if not self.advance_date_page():
                raise DateUnverified(f'{selected_date}: 날짜 버튼 미확인')
        else:
            raise VerificationError('달력 탐색 안전 한도에 도달했습니다.')
        if 'on' not in (button.get_attribute('class') or '').split():
            self.wait_before_action()
            logging.info('달력 날짜 버튼 클릭: %s', selected_date)
            button.click()
        else:
            logging.info('이미 선택된 달력 날짜: %s', selected_date)
        expected = selected_date.replace('-', '')
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            self.page.wait_for_timeout(350)
            markers = self.page.locator(f'{MOVIE_BLOCK} {BOOKABLE_CELL}').evaluate_all(
                "els => els.filter(e=>e.getBoundingClientRect().width>0).map(e=>e.getAttribute('play-de'))")
            self.check_access()
            if markers and set(markers) == {expected} and 'on' in (button.get_attribute('class') or '').split():
                return
        # 매진만 있거나 상영 일정이 없는 경우도 별도 표식이 없으면 미확인으로 남긴다.
        raise DateUnverified(f'{selected_date}: 실제 상영일 속성(play-de) 검증 불가')

    def seat_screen_visible(self) -> bool:
        # 예매 화면은 iframe에 표시된다. 시간표가 뒤에 남아 있는 경우도 구분한다.
        frame = self.page.locator('#frameBokdMSeat')
        if frame.count() == 0 or not frame.is_visible():
            return False
        return self.page.frame_locator('#frameBokdMSeat').locator('#seatLayout').is_visible()

    def schedule_restored(self) -> bool:
        return (self.page.locator('#tab02 .time-schedule').is_visible()
                and not self.seat_screen_visible())

    def find_seat_previous_button(self) -> Locator:
        # 날짜 캐러셀의 이전 버튼과 혼동하지 않도록 좌석 화면 내부를 우선 검사한다.
        seat_scope = self.page.frame_locator('#frameBokdMSeat')
        for scope in (seat_scope, self.page):
            buttons = scope.get_by_role('button', name='이전', exact=True).or_(
                scope.get_by_role('link', name='이전', exact=True)
            ).or_(scope.locator('button, a, [role="button"]').filter(
                has_text=re.compile(r'^\s*이전\s*$')))
            candidates = [button for button in buttons.all()
                          if button.is_visible() and button.is_enabled()
                          and not button.evaluate("el => !!el.closest('.time-schedule, .date-list') || el.classList.contains('btn-pre') || el.title === '이전 날짜 보기'")]
            if len(candidates) == 1:
                return candidates[0]
            if len(candidates) > 1:
                raise VerificationError('예매 화면의 이전 버튼이 여러 개라 자동 클릭하지 않습니다.')
        raise VerificationError('예매 화면의 이전 버튼을 찾지 못했습니다. 화면의 버튼을 확인하세요.')

    def restore_schedule(self, selected_date: str) -> None:
        # 브라우저 기록이 아닌 예매 화면의 이전 버튼으로 정상적인 화면 전환을 요청한다.
        self.check_access()
        saved_start = self.calendar_start
        if not self.schedule_restored():
            if not self.seat_screen_visible():
                raise VerificationError('좌석 화면 또는 시간표를 확인하지 못했습니다.')
            self.wait_before_action()
            self.check_access()
            button = self.find_seat_previous_button()
            logging.info('예매 화면 내부 이전 버튼 클릭: %s', selected_date)
            button.scroll_into_view_if_needed()
            button.click()
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                self.check_access()
                if self.schedule_restored():
                    break
                self.page.wait_for_timeout(350)
            else:
                raise VerificationError('이전 버튼 클릭 후 시간표 복귀 미확인. 추가 클릭이나 재접속 없이 중단합니다.')
        self.check_access()
        # 기존 달력의 시작일이 유지되었는지 확인하고, 현재 검사 날짜만 복원한다.
        snapshot = self.read_calendar_snapshot()
        self.calendar_start = saved_start if (saved_start and snapshot and snapshot[0][0] == saved_start.day) else None
        try:
            self.open_date(selected_date)
        except DateUnverified as error:
            raise VerificationError(f'현재 검사 날짜 복원 실패: {selected_date}') from error
        logging.info('현재 검사 날짜 복원 완료: %s', selected_date)

    def read_showtimes(self, selected_date: str, movie_names: tuple[str, ...] = MOVIES) -> list[tuple[Showtime, Locator]]:
        results = []
        for movie_block in self.page.locator(MOVIE_BLOCK).all():
            if not movie_block.is_visible():
                continue
            title = movie_block.locator('.theater-tit p a').inner_text().strip()
            movie = next((name for name in movie_names if normalize(title) == normalize(name)), None)
            if movie is None:
                continue
            for auditorium in movie_block.locator('.theater-type-box').all():
                name = auditorium.locator('.theater-name').inner_text()
                if 'dolbycinema' not in normalize(name):
                    continue
                for cell in auditorium.locator('.time-list-table td:has(p.time):has(p.chair)').all():
                    if not cell.is_visible():
                        continue
                    start = cell.locator('p.time').inner_text().strip()
                    if not re.fullmatch(r'(?:[012]\d):[0-5]\d', start):
                        raise VerificationError(f'회차 시간 형식 오류: {start!r}')
                    remaining = parse_remaining(cell.locator('p.chair').inner_text())
                    if remaining and cell.get_attribute('play-de') != selected_date.replace('-', ''):
                        raise DateUnverified('회차의 실제 상영일 불일치')
                    link = cell.locator('a[title="영화예매하기"]')
                    if remaining >= 2 and link.count() != 1:
                        raise VerificationError('예매 가능 회차의 링크 미확인')
                    results.append((Showtime(movie, selected_date, start, remaining), link))
        if len({item.key for item, _ in results}) != len(results):
            raise VerificationError('동일 회차가 중복되었습니다.')
        return sorted(results, key=lambda pair: (pair[0].time, pair[0].movie))

    def visible_confirmation_buttons(self) -> list[Locator]:
        buttons = []
        for frame in self.page.frames:
            if urlparse(frame.url).hostname not in ('megabox.co.kr', 'www.megabox.co.kr'):
                continue
            for role in ('button', 'link'):
                buttons.extend(candidate for candidate in frame.get_by_role(
                    role, name='확인', exact=True).all() if candidate.is_visible())
        return buttons

    def read_notice(self, button: Locator) -> tuple[str, str] | None:
        # 확인 버튼과 안내 본문이 함께 있는 가장 가까운 영역을 읽는다.
        # 관람등급 안내는 실제 신분증 인증이나 연령 확인 절차와 구분한다.
        result = button.evaluate(r"""button => {
            const clean = text => text.replace(/\s+/g, ' ').trim();
            const compact = text => text.replace(/\s+/g, '');
            const notices = [
                ['parking', ['첫 영화 시작 30분 전 주차장 및 입장문 개방됩니다',
                             'SPACE A', '지하주차장', '지상주차장']],
                ['cancellation', ['상영 시간 직전 다량의 취소로 중앙 선호 좌석이 비워져',
                                  '실관람 고객에게 피해가 발생하고 있습니다',
                                  '실관람 예정인 고객에 한해 신중한 예매를 부탁드립니다']],
                ['rating_12', ['12세이상관람가', '12세 미만의 고객님은',
                               '반드시 성인 보호자의 동반하에 관람이 가능합니다',
                               '관람 등급 확인을 위해 신분증', '확인불가 시 입장제한']]
            ];
            for (let el = button.parentElement; el && el !== document.body; el = el.parentElement) {
                const text = clean(el.innerText || '');
                if (text.length > 5000) return null;
                const matches = notices.filter(([, markers]) =>
                    markers.every(marker => compact(text).includes(compact(marker))));
                if (matches.length > 1) return null;
                if (matches.length === 1) {
                    // 입력이나 별도 동의가 필요한 창은 일반 안내로 처리하지 않는다.
                    if (el.querySelector('input, select, textarea, [contenteditable="true"]')) return null;
                    return {kind: matches[0][0], text};
                }
            }
            return null;
        }""")
        if not result or result.get('kind') not in ('parking', 'cancellation', 'rating_12'):
            return None
        text = result.get('text', '')
        if not text or re.search(r'약관|동의|본인.?인증|비밀번호|결제|CAPTCHA|자동입력|접근.?제한|인증번호', text, re.I):
            return None
        return result['kind'], text

    def confirm_notice(self, button: Locator, notice: tuple[str, str]) -> None:
        kind, text = notice
        name = {'parking': '주차/입장', 'cancellation': '신중한 예매', 'rating_12': '12세 이상 관람가'}[kind]
        approved = self.approved_notices.get(kind)
        if approved is None:
            # 각 안내 종류는 첫 등장 시 한 번만 직접 확인한다.
            # 다음 안내가 바로 열려도 이전 안내의 확인 실패로 오인하지 않는다.
            print(f'최초 1회: {name} 안내를 읽고 화면의 확인을 직접 누르세요.')
            print('다음 화면 또는 다음 안내가 나타나면 PowerShell에서 Enter: ', end='', flush=True)
            if not wait_for_diagnostic_enter(self.page):
                raise VerificationError('사용자가 안내 확인을 중단했습니다.')
            self.check_access()
            buttons = self.visible_confirmation_buttons()
            if len(buttons) > 1:
                raise VerificationError('확인 버튼이 여러 개라 안내 확인 여부를 확정할 수 없습니다.')
            if buttons and self.read_notice(buttons[0]) == notice:
                raise VerificationError('기존 안내창이 아직 남아 있습니다.')
            self.approved_notices[kind] = text
            logging.info('이번 실행의 %s 안내 원문 확인 완료', name)
            return
        if text != approved:
            raise VerificationError(f'{name} 안내 내용 변경: 사용자 재확인이 필요합니다.')
        self.wait_before_action()
        self.check_access()
        # 대기 중 다른 팝업이 나타난 경우 기존 버튼을 클릭하지 않는다.
        buttons = self.visible_confirmation_buttons()
        if len(buttons) != 1 or self.read_notice(buttons[0]) != notice:
            raise VerificationError('안내창 변경 또는 확인 버튼 불명확: 조회 중단')
        button = buttons[0]
        button.scroll_into_view_if_needed()
        button.click()
        logging.info('동일 %s 안내 자동 확인 완료', name)

    def wait_for_seat_map(self, seat_map: Locator, showtime: Showtime) -> None:
        # 안내창을 순서대로 처리한다. 좌석 iframe 뒤에 안내창이 늦게 뜨는 경우도 고려한다.
        deadline = time.monotonic() + 15
        handled: dict[str, str] = {}
        last_notice = None
        seat_ready_since = None
        while time.monotonic() < deadline:
            self.check_access()
            buttons = self.visible_confirmation_buttons()
            if buttons:
                seat_ready_since = None
                if len(buttons) != 1:
                    raise VerificationError('확인 버튼이 여러 개라 안내창을 확정할 수 없습니다.')
                notice = self.read_notice(buttons[0])
                if notice is None:
                    raise VerificationError('알 수 없는 확인창: 자동 확인하지 않습니다.')
                kind, text = notice
                if kind in handled:
                    if notice != last_notice or handled[kind] != text:
                        raise VerificationError('이미 처리한 안내가 다시 나타나거나 변경되었습니다.')
                    # 클릭 직후 기존 안내가 잠깐 남는 경우 재클릭하지 않고 기다린다.
                else:
                    self.confirm_notice(buttons[0], notice)
                    handled[kind] = text
                    last_notice = notice
                    deadline = time.monotonic() + 15
            elif seat_map.is_visible() and seat_map.locator('button.seat-condition[title]').count() >= 290:
                # 팝업 전환 중 잠깐 보이는 좌석 화면을 완료 상태로 판단하지 않는다.
                if seat_ready_since is None:
                    seat_ready_since = time.monotonic()
                elif time.monotonic() - seat_ready_since >= 2:
                    return
            else:
                seat_ready_since = None
            self.page.wait_for_timeout(300)
        raise VerificationError(f'{showtime.date} {showtime.time}: 안내 확인 후 좌석 화면 미확인')

    def read_seats(self, showtime: Showtime, button: Locator) -> list[Seat]:
        self.check_access()
        self.wait_before_action()
        # 회차 상세 화면만 열며 좌석 버튼, 결제 버튼은 클릭하지 않는다.
        button.click()
        scope = self.page.frame_locator('#frameBokdMSeat')
        seat_map = scope.locator('#seatLayout')
        self.wait_for_seat_map(seat_map, showtime)
        self.check_access()
        summary = scope.locator('.seat-result')
        title = summary.locator('.tit-area .tit').inner_text()
        auditorium = summary.locator('.info-area .special').inner_text()
        date_text = summary.locator('.info-area .date').inner_text()
        time_text = summary.locator('.info-area .other-time').inner_text()
        actual_start = re.search(r'\d{1,2}:\d{2}', time_text)
        if (normalize(title) != normalize(showtime.movie) or 'dolbycinema' not in normalize(auditorium)
                or datetime.fromisoformat(showtime.date).strftime('%Y.%m.%d') not in date_text
                or not actual_start or actual_start.group() != showtime.time):
            raise VerificationError('좌석 화면의 영화/날짜/시간/상영관 불일치')
        # 한 번에 DOM을 읽어 프레임 호출 횟수를 줄인다. 매진 좌석도 반드시 포함한다.
        records = seat_map.locator('button.seat-condition[title]').evaluate_all("""els => els.map(e=>{
            const r=e.getBoundingClientRect();
            return {label:e.title,classes:e.className,disabled:e.disabled||e.getAttribute('aria-disabled')==='true',x:r.x,w:r.width,h:r.height};
        })""")
        records = [record for record in records if re.match(r'^[A-Z]+\d+\s*\(', record['label']) and record['w'] and record['h']]
        if len(records) != 290:
            raise VerificationError(f'남돌비 전체 좌석 수 불일치: {len(records)}석')
        seats = []
        for record in records:
            match = re.match(r'^([GHI]\d+)\s*\(', record['label'])
            if not match:
                continue
            label = match.group(1)
            parse_target_seat(label)
            available = classify_seat(record['label'], record['classes'], record['disabled'])
            seats.append(Seat(label, record['x'] + record['w']/2, record['w'], available))
        if len(seats) != len(TARGET_ROWS) * EXPECTED_ROW_SIZE:
            raise VerificationError('G/H/I열 전체 72석 배치 불일치')
        return seats

def wait_for_diagnostic_enter(page: Page) -> bool:
    # Windows에서는 input()으로 대기하면 Playwright의 이벤트 처리가 멈출 수 있다.
    # 짧게 대기하면서 브라우저 이벤트를 처리하고 Enter 입력을 확인한다.
    import sys
    if sys.platform != 'win32':
        input()
        return True
    import msvcrt
    while not page.context.browser or page.context.browser.is_connected():
        if msvcrt.kbhit():
            if msvcrt.getwch() == '\r':
                print()
                return True
        active_pages = [tab for tab in page.context.pages if not tab.is_closed()]
        if not active_pages:
            return False
        try:
            active_pages[-1].wait_for_timeout(100)
        except Exception:
            # 사용자가 탭을 닫거나 이동하는 경우 다음 반복에서 다시 확인한다.
            time.sleep(0.1)
    return False


