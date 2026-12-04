from datetime import date
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch
from browser import classify_seat, resolve_calendar_days, VerificationError, MegaboxBrowser, DatePageUnchanged, AccessRestricted
from domain import Seat, find_central_pairs


class CalendarTest(unittest.TestCase):
    def test_rolls_into_next_year(self):
        self.assertEqual(resolve_calendar_days([30, 31, 1, 2], date(2026, 12, 30)),
                         [date(2026, 12, 30), date(2026, 12, 31), date(2027, 1, 1), date(2027, 1, 2)])

    def test_rejects_nonconsecutive_days(self):
        with self.assertRaises(VerificationError):
            resolve_calendar_days([16, 18], date(2026, 12, 4))


class CalendarSnapshotTest(unittest.TestCase):
    def setUp(self):
        self.page = Mock()
        self.browser = MegaboxBrowser(self.page, {
            'action_interval_seconds': 3, 'action_jitter_min_seconds': 1,
            'action_jitter_max_seconds': 3, 'expected_g_row_seat_count': 24,
        })

    def test_reads_day_suffix_and_sorts_by_visual_position(self):
        self.page.locator.return_value.evaluate_all.return_value = [
            {'index': 0, 'text': '5 일', 'x': 30, 'visible': True},
            {'index': 1, 'text': '3 일', 'x': -10, 'visible': False},
            {'index': 2, 'text': '4', 'x': 10, 'visible': True},
        ]
        self.assertEqual(self.browser.read_calendar_snapshot(), [(4, 2), (5, 0)])

    def test_rejects_invalid_day_text(self):
        self.page.locator.return_value.evaluate_all.return_value = [
            {'index': 0, 'text': '2026.12.4', 'x': 10, 'visible': True},
        ]
        with self.assertRaises(VerificationError):
            self.browser.read_calendar_snapshot()

    def test_retries_transient_gap_before_accepting_stable_calendar(self):
        self.browser.calendar_start = date(2026, 12, 4)
        stable = [(4, 0), (5, 1), (6, 2)]
        with patch.object(self.browser, 'check_access'), patch.object(
                self.browser, 'read_calendar_snapshot', side_effect=[[(4, 0), (6, 2)], stable, stable, stable]) as read:
            result = self.browser.calendar_buttons()
        self.assertEqual([day for day, _ in result], [date(2026, 12, day) for day in (4, 5, 6)])
        self.assertEqual(read.call_count, 4)


class CalendarAdvanceTest(unittest.TestCase):
    def setUp(self):
        self.page = Mock()
        self.button = self.page.locator.return_value
        self.button.count.return_value = 1
        self.button.is_visible.return_value = True
        self.button.is_enabled.return_value = True
        self.button.get_attribute.return_value = None
        self.browser = MegaboxBrowser(self.page, {
            'action_interval_seconds': 1, 'action_jitter_min_seconds': 0,
            'action_jitter_max_seconds': 1, 'expected_g_row_seat_count': 24,
        })
        self.calendar = [(date(2026, 12, day), Mock()) for day in range(13, 20)]
        access_patch = patch.object(self.browser, 'check_access')
        wait_patch = patch.object(self.browser, 'wait_before_action')
        self.access = access_patch.start()
        self.addCleanup(access_patch.stop)
        wait_patch.start()
        self.addCleanup(wait_patch.stop)

    def test_unchanged_enabled_calendar_raises_recoverable_exception(self):
        with patch.object(self.browser, 'calendar_buttons', return_value=self.calendar), patch(
                'browser.time.monotonic', side_effect=[0, 1, 9]):
            with self.assertRaises(DatePageUnchanged):
                self.browser.advance_date_page()
        self.button.click.assert_called_once()

    def test_disabled_next_button_ends_page_without_clicking(self):
        self.button.is_enabled.return_value = False
        self.assertFalse(self.browser.advance_date_page())
        self.button.click.assert_not_called()

    def test_access_restriction_at_timeout_is_not_recoverable(self):
        self.access.side_effect = [None, AccessRestricted('CAPTCHA')]
        with patch.object(self.browser, 'calendar_buttons', return_value=self.calendar), patch(
                'browser.time.monotonic', side_effect=[0, 1, 9]):
            with self.assertRaises(AccessRestricted):
                self.browser.advance_date_page()

    def test_invalid_calendar_movement_stays_fatal(self):
        earlier = [(date(2026, 12, day), Mock()) for day in range(6, 13)]
        with patch.object(self.browser, 'calendar_buttons', side_effect=[self.calendar, earlier]), patch(
                'browser.time.monotonic', side_effect=[0, 1]):
            with self.assertRaises(VerificationError) as raised:
                self.browser.advance_date_page()
        self.assertNotIsInstance(raised.exception, DatePageUnchanged)

    def test_missing_button_after_timeout_stays_fatal(self):
        self.button.count.side_effect = [1, 0]
        with patch.object(self.browser, 'calendar_buttons', return_value=self.calendar), patch(
                'browser.time.monotonic', side_effect=[0, 1, 9]):
            with self.assertRaises(VerificationError) as raised:
                self.browser.advance_date_page()
        self.assertNotIsInstance(raised.exception, DatePageUnchanged)


class SeatStatusTest(unittest.TestCase):
    def test_common_and_view_are_available(self):
        self.assertTrue(classify_seat('G12 (스탠다드/일반)', 'jq-tooltip seat-condition standard common view'))

    def test_disabled_and_finish_are_not_available(self):
        for status in ('disabled', 'finish'):
            self.assertFalse(classify_seat('G12 (스탠다드/일반)', f'jq-tooltip seat-condition standard {status}'))

    def test_unknown_status_is_rejected(self):
        with self.assertRaises(VerificationError):
            classify_seat('G12 (스탠다드/일반)', 'seat-condition standard unknown')

    def test_synthetic_fixture_all_g_seats_sold_out(self):
        data = json.loads((Path(__file__).parent / 'fixtures/sold_out_g_row.json').read_text(encoding='utf-8'))
        seats = []
        for record in data:
            # 합성 데이터에는 매진 좌석에도 판매가능 텍스트가 들어 있다.
            self.assertIn('판매가능', record['text'])
            box = record['box']
            seats.append(Seat(record['label'].split()[0], box['x'] + box['w']/2, box['w'],
                              classify_seat(record['label'], dict(record['attrs'])['class'], record['disabled'])))
        self.assertEqual(len(seats), 24)
        center = (min(s.x for s in seats) + max(s.x for s in seats))/2
        self.assertEqual(find_central_pairs(seats, center), [])
        # 같은 테스트 배치에서 정중앙 두 좌석만 풀린 상황을 가정한다.
        opened = [Seat(s.label, s.x, s.width, s.label in ('G12', 'G13')) for s in seats]
        self.assertEqual([(a.label,b.label) for a,b in find_central_pairs(opened, center)], [('G12','G13')])


if __name__ == '__main__':
    unittest.main()
