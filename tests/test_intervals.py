import unittest
from unittest.mock import Mock, patch

from browser import MegaboxBrowser, VerificationError
from monitor import migrate_default_action_intervals, validate_request_intervals


class RequestIntervalTest(unittest.TestCase):
    def setUp(self):
        self.config = {
            'poll_interval_seconds': 900,
            'action_interval_seconds': 1,
            'action_jitter_min_seconds': 0,
            'action_jitter_max_seconds': 1,
            'expected_g_row_seat_count': 24,
        }
        self.page = Mock(url='about:blank')

    def test_default_intervals_are_valid(self):
        validate_request_intervals(self.config)

    def test_rejects_base_interval_below_one_second(self):
        self.config['action_interval_seconds'] = 0.9
        with self.assertRaises(ValueError):
            validate_request_intervals(self.config)

    def test_rejects_reversed_jitter_range(self):
        self.config['action_jitter_min_seconds'] = 4
        with self.assertRaises(ValueError):
            validate_request_intervals(self.config)

    def test_rejects_negative_and_nonfinite_intervals(self):
        for invalid_value in (-1, float('nan'), float('inf'), True, '3'):
            with self.subTest(value=invalid_value):
                self.config['action_jitter_min_seconds'] = invalid_value
                with self.assertRaises(ValueError):
                    validate_request_intervals(self.config)

    @patch('browser.random.uniform', side_effect=[0, 0.5, 1])
    def test_jitter_is_added_to_base_for_every_action(self, random_delay):
        browser = MegaboxBrowser(self.page, self.config)
        for _ in range(3):
            browser.wait_before_action()
        self.assertEqual([call.args[0] for call in self.page.wait_for_timeout.call_args_list],
                         [1000, 1500, 2000])
        self.assertEqual(random_delay.call_count, 3)
        random_delay.assert_called_with(0, 1)

    def test_previous_default_intervals_are_migrated(self):
        self.config.update(action_interval_seconds=3, action_jitter_min_seconds=1, action_jitter_max_seconds=3)
        migrate_default_action_intervals(self.config)
        self.assertEqual(tuple(self.config[key] for key in (
            'action_interval_seconds', 'action_jitter_min_seconds', 'action_jitter_max_seconds')), (1, 0, 1))
        validate_request_intervals(self.config)

    def test_custom_intervals_are_preserved(self):
        self.config.update(action_interval_seconds=5, action_jitter_min_seconds=1, action_jitter_max_seconds=2)
        original = self.config.copy()
        migrate_default_action_intervals(self.config)
        self.assertEqual(self.config, original)

    def test_migration_does_not_accept_boolean_interval(self):
        self.config.update(action_interval_seconds=3, action_jitter_min_seconds=True, action_jitter_max_seconds=3)
        migrate_default_action_intervals(self.config)
        with self.assertRaises(ValueError):
            validate_request_intervals(self.config)

    def test_access_denied_stops_before_waiting(self):
        browser = MegaboxBrowser(self.page, self.config)
        browser.access_denied = True
        with self.assertRaises(VerificationError):
            browser.wait_before_action()
        self.page.wait_for_timeout.assert_not_called()

    def test_access_denied_during_wait_stops_next_action(self):
        browser = MegaboxBrowser(self.page, self.config)
        self.page.wait_for_timeout.side_effect = lambda _: setattr(browser, 'access_denied', True)
        with self.assertRaises(VerificationError):
            browser.open_schedule()
        self.page.goto.assert_not_called()


if __name__ == '__main__':
    unittest.main()
