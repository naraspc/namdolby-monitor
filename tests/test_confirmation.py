import unittest
from unittest.mock import Mock, patch
from browser import MegaboxBrowser, VerificationError
from domain import Showtime


class ConfirmationTest(unittest.TestCase):
    def setUp(self):
        self.page = Mock()
        self.browser = MegaboxBrowser(self.page, {
            'action_interval_seconds': 3, 'action_jitter_min_seconds': 1,
            'action_jitter_max_seconds': 3, 'expected_g_row_seat_count': 24,
        })
        self.browser.check_access = Mock()
        self.browser.wait_before_action = Mock()
        self.button = Mock()
        self.notice = ('parking', '주차 안내 원문')
        self.browser.visible_confirmation_buttons = Mock(return_value=[self.button])
        self.browser.read_notice = Mock(return_value=self.notice)
        self.seat_map = Mock()
        self.seat_map.locator.return_value.count.return_value = 290
        self.showtime = Showtime('어벤져스: 둠스데이', '2026-12-16', '23:20', 8)

    def test_normal_seat_screen_needs_no_user_input(self):
        self.browser.visible_confirmation_buttons.return_value = []
        with patch('browser.wait_for_diagnostic_enter') as wait:
            self.browser.wait_for_seat_map(self.seat_map, self.showtime)
            wait.assert_not_called()

    def test_first_notice_requires_one_manual_confirmation(self):
        self.browser.visible_confirmation_buttons.return_value = []
        with patch('browser.wait_for_diagnostic_enter', return_value=True) as wait:
            self.browser.confirm_notice(self.button, self.notice)
            wait.assert_called_once_with(self.page)
        self.assertEqual(self.browser.approved_notices['parking'], self.notice[1])
        self.button.click.assert_not_called()

    def test_identical_notice_scrolls_and_clicks_without_user_input(self):
        self.browser.approved_notices['parking'] = self.notice[1]
        with patch('browser.wait_for_diagnostic_enter') as wait:
            self.browser.confirm_notice(self.button, self.notice)
            wait.assert_not_called()
        self.button.scroll_into_view_if_needed.assert_called_once()
        self.button.click.assert_called_once()

    def test_changed_notice_stops_without_click(self):
        self.browser.approved_notices['parking'] = '다른 안내'
        with self.assertRaises(VerificationError):
            self.browser.confirm_notice(self.button, self.notice)
        self.button.click.assert_not_called()

    def test_unknown_popup_stops_without_click(self):
        self.browser.read_notice.return_value = None
        with self.assertRaises(VerificationError):
            self.browser.wait_for_seat_map(self.seat_map, self.showtime)
        self.button.click.assert_not_called()

    def test_multiple_confirmation_buttons_stop(self):
        self.browser.visible_confirmation_buttons.return_value = [self.button, Mock()]
        with self.assertRaises(VerificationError):
            self.browser.wait_for_seat_map(self.seat_map, self.showtime)
        self.button.click.assert_not_called()

    def test_notice_change_during_wait_stops(self):
        self.browser.approved_notices['parking'] = self.notice[1]
        self.browser.read_notice.return_value = ('parking', '새 안내')
        with self.assertRaises(VerificationError):
            self.browser.confirm_notice(self.button, self.notice)
        self.button.click.assert_not_called()

    def test_recognized_notice_continues_to_seat_map(self):
        self.browser.approved_notices['parking'] = self.notice[1]
        self.browser.visible_confirmation_buttons.side_effect = lambda: [] if self.button.click.called else [self.button]
        self.browser.wait_for_seat_map(self.seat_map, self.showtime)
        self.button.click.assert_called_once()

    def test_sensitive_notice_not_recognized(self):
        button = Mock()
        button.evaluate.return_value = {'kind': 'parking', 'text': '주차 안내 및 결제 동의'}
        self.assertIsNone(MegaboxBrowser.read_notice(self.browser, button))

    def test_three_notices_processed_sequentially(self):
        notices = [('parking', '주차'), ('cancellation', '취소'), ('rating_12', '등급')]
        buttons = [Mock() for _ in notices]
        self.browser.approved_notices = dict(notices)
        def visible_buttons():
            return next(([button] for button in buttons if not button.click.called), [])
        self.browser.visible_confirmation_buttons.side_effect = visible_buttons
        self.browser.read_notice.side_effect = lambda button: notices[buttons.index(button)]
        self.browser.wait_for_seat_map(self.seat_map, self.showtime)
        for button in buttons:
            button.click.assert_called_once()

    def test_each_notice_approval_is_independent(self):
        self.browser.approved_notices['parking'] = '주차'
        self.browser.visible_confirmation_buttons.return_value = []
        with patch('browser.wait_for_diagnostic_enter', return_value=True) as wait:
            self.browser.confirm_notice(self.button, ('cancellation', '취소'))
            wait.assert_called_once()
        self.assertEqual(self.browser.approved_notices, {'parking': '주차', 'cancellation': '취소'})

if __name__ == '__main__':
    unittest.main()
