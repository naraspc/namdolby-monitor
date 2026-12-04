from datetime import date
import unittest
from unittest.mock import Mock, patch

from browser import MegaboxBrowser, VerificationError


class RestoreScheduleTest(unittest.TestCase):
    def setUp(self):
        self.page = Mock()
        self.browser = MegaboxBrowser(self.page, {
            'action_interval_seconds': 3, 'action_jitter_min_seconds': 1,
            'action_jitter_max_seconds': 3, 'expected_g_row_seat_count': 24,
        })
        self.browser.check_access = Mock()
        self.browser.wait_before_action = Mock()
        self.browser.calendar_start = date(2026, 12, 16)
        self.browser.read_calendar_snapshot = Mock(return_value=[(16, 0)])
        self.browser.open_date = Mock()
        self.browser.seat_screen_visible = Mock(return_value=True)
        self.button = Mock()

    def test_clicks_internal_previous_and_restores_same_date(self):
        self.browser.schedule_restored = Mock(side_effect=[False, False, True])
        self.browser.find_seat_previous_button = Mock(return_value=self.button)
        self.browser.restore_schedule('2026-12-16')
        self.button.click.assert_called_once()
        self.page.go_back.assert_not_called()
        self.page.goto.assert_not_called()
        self.browser.open_date.assert_called_once_with('2026-12-16')
        self.assertEqual(self.browser.calendar_start, date(2026, 12, 16))

    def test_already_restored_does_not_click_previous(self):
        self.browser.schedule_restored = Mock(return_value=True)
        self.browser.find_seat_previous_button = Mock()
        self.browser.restore_schedule('2026-12-16')
        self.browser.find_seat_previous_button.assert_not_called()
        self.browser.open_date.assert_called_once_with('2026-12-16')

    def test_failed_navigation_stops_without_repeat(self):
        self.browser.schedule_restored = Mock(return_value=False)
        self.browser.find_seat_previous_button = Mock(return_value=self.button)
        with patch('browser.time.monotonic', side_effect=[0, 1, 16]):
            with self.assertRaises(VerificationError):
                self.browser.restore_schedule('2026-12-16')
        self.button.click.assert_called_once()
        self.page.go_back.assert_not_called()
        self.page.goto.assert_not_called()
        self.browser.open_date.assert_not_called()

    def test_schedule_behind_seat_screen_is_not_restored(self):
        self.page.locator.return_value.is_visible.return_value = True
        self.assertFalse(self.browser.schedule_restored())

    def set_candidates(self, scope, candidates):
        scope.get_by_role.return_value.or_.return_value.or_.return_value.all.return_value = candidates

    def test_prefers_previous_button_in_seat_frame(self):
        self.button.is_visible.return_value = True
        self.button.is_enabled.return_value = True
        self.button.evaluate.return_value = False
        self.set_candidates(self.page.frame_locator.return_value, [self.button])
        self.assertIs(self.browser.find_seat_previous_button(), self.button)
        self.page.get_by_role.assert_not_called()

    def test_excludes_calendar_previous_button(self):
        self.set_candidates(self.page.frame_locator.return_value, [])
        self.button.is_visible.return_value = True
        self.button.is_enabled.return_value = True
        self.button.evaluate.return_value = True
        self.set_candidates(self.page, [self.button])
        with self.assertRaises(VerificationError):
            self.browser.find_seat_previous_button()

    def test_ambiguous_previous_buttons_stop(self):
        self.button.is_visible.return_value = True
        self.button.is_enabled.return_value = True
        self.button.evaluate.return_value = False
        self.set_candidates(self.page.frame_locator.return_value, [self.button, self.button])
        with self.assertRaises(VerificationError):
            self.browser.find_seat_previous_button()


if __name__ == '__main__':
    unittest.main()
