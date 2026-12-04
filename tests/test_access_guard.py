import unittest
from unittest.mock import Mock, patch

from access_guard import classify_access_text
from browser import AccessRestricted, MegaboxBrowser
from monitor import stop_for_access_restriction


class AccessGuardTest(unittest.TestCase):
    def setUp(self):
        self.page = Mock(url='https://www.megabox.co.kr/booking')
        self.main_frame = Mock(url=self.page.url, parent_frame=None)
        self.main_frame.evaluate.return_value = {'text': '남돌비 상영시간표', 'challenge': False}
        self.page.frames = [self.main_frame]
        self.browser = MegaboxBrowser(self.page, {
            'action_interval_seconds': 3, 'action_jitter_min_seconds': 1,
            'action_jitter_max_seconds': 3,
        })

    def test_normal_booking_and_rating_notices_are_not_restrictions(self):
        for text in ('12세이상관람가 확인불가 시 입장제한', '신중한 예매를 부탁드립니다',
                     '잔여 2석', '비밀번호 찾기', '서비스 이용약관'):
            with self.subTest(text=text):
                self.assertIsNone(classify_access_text(text))
        self.browser.check_access()

    def test_captcha_text_is_detected(self):
        for text in ('자동 입력 방지', '보안문자', "I'm not a robot", 'Verify you are human'):
            with self.subTest(text=text):
                self.assertIn('CAPTCHA', classify_access_text(text))

    def test_access_and_account_warnings_are_detected(self):
        for text in ('비정상적인 접근', '접근이 제한되었습니다', '계정이 아닌 다른 정보',
                     '서비스 이용이 일시 제한되었습니다', '매크로 사용이 감지되었습니다', 'Access Denied'):
            with self.subTest(text=text):
                if text == '계정이 아닌 다른 정보':
                    self.assertIsNone(classify_access_text(text))
                else:
                    self.assertIn('제한', classify_access_text(text))

    def test_visible_captcha_widget_stops_even_without_text(self):
        self.main_frame.evaluate.return_value = {'text': '', 'challenge': True}
        with self.assertRaisesRegex(AccessRestricted, 'CAPTCHA'):
            self.browser.check_access()

    def test_visible_seat_iframe_warning_stops(self):
        frame = Mock(url=self.page.url, parent_frame=self.main_frame)
        frame.frame_element.return_value.is_visible.return_value = True
        frame.evaluate.return_value = {'text': '비정상적인 접근', 'challenge': False}
        self.page.frames.append(frame)
        with self.assertRaisesRegex(AccessRestricted, '제한'):
            self.browser.check_access()

    def test_hidden_iframe_is_not_inspected(self):
        frame = Mock(url=self.page.url, parent_frame=self.main_frame)
        frame.frame_element.return_value.is_visible.return_value = False
        self.page.frames.append(frame)
        self.browser.check_access()
        frame.evaluate.assert_not_called()

    def test_restriction_remains_latched_after_warning_disappears(self):
        self.main_frame.evaluate.return_value = {'text': '접근이 차단되었습니다', 'challenge': False}
        with self.assertRaises(AccessRestricted):
            self.browser.check_access()
        self.main_frame.evaluate.return_value = {'text': '정상', 'challenge': False}
        with self.assertRaises(AccessRestricted):
            self.browser.open_schedule()
        self.page.goto.assert_not_called()

    def test_http_restriction_stops_before_next_action(self):
        for status in (403, 429):
            with self.subTest(status=status):
                self.browser.access_denied = False
                self.browser.record_access_status(Mock(url=self.page.url, status=status))
                with self.assertRaisesRegex(AccessRestricted, str(status)):
                    self.browser.wait_before_action()
        self.page.wait_for_timeout.assert_not_called()

    def test_other_host_http_response_does_not_set_restriction(self):
        self.browser.record_access_status(Mock(url='https://example.invalid/', status=403))
        self.assertFalse(self.browser.access_denied)

    def test_native_warning_is_recorded_without_accepting_dialog(self):
        dialog = Mock(message='비정상적인 접근')
        self.browser.record_access_dialog(dialog)
        dialog.dismiss.assert_called_once()
        dialog.accept.assert_not_called()
        with self.assertRaisesRegex(AccessRestricted, '경고창'):
            self.browser.check_access()

    def test_warning_during_idle_wait_stops_without_refreshing(self):
        def show_warning(_):
            self.main_frame.evaluate.return_value = {'text': 'Too Many Requests', 'challenge': False}
        self.page.wait_for_timeout.side_effect = show_warning
        with self.assertRaises(AccessRestricted):
            self.browser.wait_between_scans(900)
        self.page.goto.assert_not_called()
        self.page.wait_for_timeout.assert_called_once_with(5000)

    def test_warning_after_click_delay_stops_before_click(self):
        def show_warning(_):
            self.main_frame.evaluate.return_value = {'text': '자동입력 방지', 'challenge': False}
        self.page.wait_for_timeout.side_effect = show_warning
        with self.assertRaises(AccessRestricted):
            self.browser.wait_before_action()

    @patch('monitor.wait_for_diagnostic_enter')
    def test_safety_stop_sends_fresh_alert_without_duplicate_state(self, wait):
        notifier = Mock()
        stop_for_access_restriction(notifier, self.page, AccessRestricted('CAPTCHA 감지'))
        stop_for_access_restriction(notifier, self.page, AccessRestricted('CAPTCHA 감지'))
        self.assertEqual(notifier.send.call_count, 2)
        self.assertIn('자동 재시도하지 않습니다', notifier.send.call_args.args[0])
        notifier.notify_once.assert_not_called()
        self.assertEqual(wait.call_count, 2)
