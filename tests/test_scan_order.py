import unittest
from unittest.mock import Mock, patch
from browser import DateUnverified, DatePageUnchanged, AccessRestricted, VerificationError
from domain import Showtime
from monitor import scan_showtimes


class ScanOrderTest(unittest.TestCase):
    def setUp(self):
        # 테스트 실행 날짜에 따라 개봉일 필터 결과가 달라지지 않도록 고정한다.
        from datetime import datetime
        clock = patch('monitor.datetime')
        mocked = clock.start()
        mocked.now.return_value = datetime(2026, 12, 4)
        self.addCleanup(clock.stop)

    def test_checks_visible_dates_before_advancing_and_skips_overlap(self):
        browser = Mock()
        notifier = Mock()
        browser.list_date_statuses.side_effect = [
            [('2026-12-16', True), ('2026-12-17', True)],
            [('2026-12-16', True), ('2026-12-17', True)],
            [('2026-12-16', True), ('2026-12-17', True)],
            [('2026-12-17', True), ('2026-12-18', True)],
            [('2026-12-17', True), ('2026-12-18', True)],
        ]
        browser.advance_date_page.side_effect = [True, False]
        browser.read_showtimes.return_value = []
        scan_showtimes(browser, notifier, {})
        actual = [(call[0], call[1]) for call in browser.method_calls
                  if call[0] in ('open_date', 'read_showtimes', 'advance_date_page')]
        self.assertEqual(actual, [
            ('open_date', ('2026-12-16',)), ('read_showtimes', ('2026-12-16',)),
            ('open_date', ('2026-12-17',)), ('read_showtimes', ('2026-12-17',)),
            ('advance_date_page', ()),
            ('open_date', ('2026-12-18',)), ('read_showtimes', ('2026-12-18',)),
            ('advance_date_page', ()),
        ])

    def test_restores_date_after_seat_read_and_does_not_skip_other_showtimes(self):
        browser = Mock()
        notifier = Mock()
        day = '2026-12-16'
        browser.list_date_statuses.return_value = [(day, True)]
        browser.advance_date_page.return_value = False
        first = Showtime('듄: 파트 3', day, '08:00', 2)
        second = Showtime('어벤져스: 둠스데이', day, '20:15', 1)
        link = Mock()
        browser.read_showtimes.return_value = [(first, link), (second, Mock())]
        from domain import Seat
        browser.read_seats.return_value = [Seat(f'{row}{i}', i*20 + (20 if i>6 else 0) + (20 if i>18 else 0), 20, False)
                                           for row in 'GHI' for i in range(1,25)]
        scan_showtimes(browser, notifier, {'allow_nearest_available': False})
        browser.read_seats.assert_called_once_with(first, link)
        self.assertEqual(browser.open_schedule.call_count, 1)
        self.assertEqual(browser.open_date.call_count, 1)
        browser.restore_schedule.assert_called_once_with(day)
        self.assertEqual(notifier.notify_once.call_count, 2)

    def test_skips_dates_before_release_without_selecting_them(self):
        browser = Mock()
        browser.list_date_statuses.return_value = [('2026-12-04', True), ('2026-12-15', True), ('2026-12-16', True), ('2026-12-17', True)]
        browser.advance_date_page.return_value = False
        browser.read_showtimes.return_value = []
        scan_showtimes(browser, Mock(), {}, refresh_schedule=False)
        browser.open_schedule.assert_not_called()
        self.assertEqual([call.args[0] for call in browser.open_date.call_args_list],
                         ['2026-12-16', '2026-12-17'])

    def test_skips_empty_pre_release_calendar_page(self):
        browser = Mock()
        browser.list_date_statuses.side_effect = [[('2026-12-04', True), ('2026-12-15', True)], [('2026-12-16', True)], [('2026-12-16', True)]]
        browser.advance_date_page.side_effect = [True, False]
        browser.read_showtimes.return_value = []
        scan_showtimes(browser, Mock(), {}, refresh_schedule=False)
        browser.open_date.assert_called_once_with('2026-12-16')

    def test_unverified_date_does_not_block_next_visible_date(self):
        browser = Mock()
        browser.list_date_statuses.return_value = [('2026-12-16', True), ('2026-12-17', True)]
        browser.open_date.side_effect = [DateUnverified('일정 미확인'), None]
        browser.read_showtimes.return_value = []
        browser.advance_date_page.return_value = False
        scan_showtimes(browser, Mock(), {})
        browser.read_showtimes.assert_called_once_with('2026-12-17')

    def test_stops_at_disabled_tail_without_advancing_calendar(self):
        browser = Mock()
        browser.list_date_statuses.return_value = [
            ('2026-12-16', True), ('2026-12-17', False), ('2026-12-18', False)]
        browser.read_showtimes.return_value = []
        scan_showtimes(browser, Mock(), {})
        browser.open_date.assert_called_once_with('2026-12-16')
        browser.advance_date_page.assert_not_called()

    def test_scans_enabled_date_after_disabled_gap(self):
        browser = Mock()
        browser.list_date_statuses.return_value = [
            ('2026-12-16', True), ('2026-12-17', False),
            ('2026-12-18', True), ('2026-12-19', False)]
        browser.read_showtimes.return_value = []
        scan_showtimes(browser, Mock(), {})
        self.assertEqual([call.args[0] for call in browser.open_date.call_args_list],
                         ['2026-12-16', '2026-12-18'])
        browser.advance_date_page.assert_not_called()

    def test_newly_enabled_date_is_scanned_next_cycle(self):
        browser = Mock()
        browser.read_showtimes.return_value = []
        browser.list_date_statuses.return_value = [('2026-12-16', True), ('2026-12-17', False)]
        scan_showtimes(browser, Mock(), {})
        browser.list_date_statuses.return_value = [
            ('2026-12-16', True), ('2026-12-17', True), ('2026-12-18', False)]
        scan_showtimes(browser, Mock(), {})
        self.assertEqual([call.args[0] for call in browser.open_date.call_args_list],
                         ['2026-12-16', '2026-12-16', '2026-12-17'])
        self.assertEqual(browser.open_schedule.call_count, 2)

    def test_today_after_release_becomes_start_date(self):
        from datetime import datetime
        browser = Mock()
        browser.list_date_statuses.return_value = [
            ('2026-12-16', True), ('2026-12-17', True), ('2026-12-18', True), ('2026-12-19', False)]
        browser.read_showtimes.return_value = []
        with patch('monitor.datetime') as clock:
            clock.now.return_value = datetime(2026, 12, 18)
            scan_showtimes(browser, Mock(), {})
        browser.open_date.assert_called_once_with('2026-12-18')

    def test_all_dates_disabled_stops_without_clicking(self):
        browser = Mock()
        browser.list_date_statuses.return_value = [('2026-12-16', False), ('2026-12-17', False)]
        scan_showtimes(browser, Mock(), {})
        browser.open_date.assert_not_called()
        browser.advance_date_page.assert_not_called()


    def test_unchanged_page_ends_only_current_scan_and_next_scan_rechecks_dates(self):
        browser = Mock()
        browser.read_showtimes.return_value = []
        browser.list_date_statuses.return_value = [('2026-12-19', True)]
        browser.advance_date_page.side_effect = DatePageUnchanged('날짜 목록 변경 없음')
        with self.assertLogs(level='WARNING'):
            self.assertFalse(scan_showtimes(browser, Mock(), {}, refresh_schedule=False))
        browser.advance_date_page.assert_called_once()
        browser.check_access.assert_called_once()
        browser.list_date_statuses.return_value = [('2026-12-19', True), ('2026-12-20', True), ('2026-12-21', False)]
        self.assertFalse(scan_showtimes(browser, Mock(), {}))
        browser.open_schedule.assert_called_once()
        self.assertEqual([call.args[0] for call in browser.open_date.call_args_list],
                         ['2026-12-19', '2026-12-19', '2026-12-20'])

    def test_unchanged_page_does_not_suppress_access_restriction(self):
        browser = Mock()
        browser.read_showtimes.return_value = []
        browser.list_date_statuses.return_value = [('2026-12-19', True)]
        browser.advance_date_page.side_effect = DatePageUnchanged('날짜 목록 변경 없음')
        browser.check_access.side_effect = AccessRestricted('CAPTCHA')
        with self.assertRaises(AccessRestricted):
            scan_showtimes(browser, Mock(), {})

    def test_unknown_calendar_structure_remains_fatal(self):
        browser = Mock()
        browser.read_showtimes.return_value = []
        browser.list_date_statuses.return_value = [('2026-12-19', True)]
        browser.advance_date_page.side_effect = VerificationError('구조 변경')
        with self.assertRaises(VerificationError):
            scan_showtimes(browser, Mock(), {})


if __name__ == '__main__':
    unittest.main()
