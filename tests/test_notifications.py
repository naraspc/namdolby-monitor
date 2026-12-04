import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock
from urllib.error import URLError
from monitor import Notifier, load_config


class NotificationTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.base_dir = Path(self.directory.name)
        patcher = patch('monitor.BASE_DIR', self.base_dir)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_notification_only_does_not_require_megabox_permission(self):
        (self.base_dir / 'config.json').write_text(json.dumps({'permission_confirmed': False, 'ntfy_topic': 'test-topic'}))
        self.assertEqual(load_config(notification_only=True)['ntfy_topic'], 'test-topic')

    def test_notification_only_requires_topic(self):
        (self.base_dir / 'config.json').write_text('{}')
        with self.assertRaises(ValueError):
            load_config(notification_only=True)

    @patch('monitor.urlopen')
    def test_test_notification_does_not_update_duplicate_state(self, urlopen):
        urlopen.return_value.__enter__.return_value.status = 200
        notifier = Notifier({'ntfy_topic': 'test-topic'})
        self.assertTrue(notifier.send('테스트'))
        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, 'https://ntfy.sh/test-topic')
        self.assertEqual(request.data.decode('utf-8').splitlines()[0], '테스트')
        self.assertFalse(notifier.state_path.exists())

    @patch('monitor.urlopen', side_effect=URLError('offline'))
    def test_failed_notification_is_not_marked_sent(self, urlopen):
        notifier = Notifier({'ntfy_topic': 'test-topic'})
        notifier.notify_once('pair', '테스트')
        self.assertNotIn('pair', notifier.sent)
        self.assertFalse(notifier.state_path.exists())
