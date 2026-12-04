import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from browser import classify_seat, VerificationError
from domain import Seat, Showtime, find_central_block_pairs
from monitor import scan_date_showtimes, scan_showtimes, load_config


def build_seats(available_labels):
    # 실제 진단 배치와 동일한 좌석 간격을 사용하되 판매 상태는 테스트 조건에 맞춘다.
    return [Seat(f'{row}{number}', number * 20 + (20 if number > 6 else 0)
                 + (20 if number > 18 else 0), 20, f'{row}{number}' in available_labels)
            for row in 'GHI' for number in range(1, 25)]


def labels_of(pairs):
    return [(left.label, right.label) for left, right in pairs]


class CentralBlockTest(unittest.TestCase):
    def test_all_33_pairs_are_returned_in_priority_order(self):
        seats = build_seats({f'{row}{number}' for row in 'GHI' for number in range(1, 25)})
        pairs = labels_of(find_central_block_pairs(seats))
        self.assertEqual(len(pairs), 33)
        self.assertEqual(pairs[:3], [('G12', 'G13'), ('H12', 'H13'), ('I12', 'I13')])
        self.assertEqual(set(pairs), {(f'{row}{n}', f'{row}{n+1}') for row in 'GHI' for n in range(7, 18)})

    def test_finds_off_center_pair_even_if_exact_center_is_sold_out(self):
        self.assertEqual(labels_of(find_central_block_pairs(build_seats({'I8', 'I9'}))), [('I8', 'I9')])

    def test_does_not_join_rows_or_cross_aisles_or_use_outer_blocks(self):
        seats = build_seats({'G5', 'G6', 'G7', 'H18', 'H19', 'I20', 'I21', 'G12', 'H12'})
        self.assertEqual(find_central_block_pairs(seats), [])

    def test_synthetic_fixture_has_no_available_pair(self):
        data = json.loads((Path(__file__).parent / 'fixtures/sold_out_ghi_rows.json').read_text(encoding='utf-8'))
        seats = [Seat(record['label'].split()[0], record['box']['x'] + record['box']['w']/2, record['box']['w'],
                      classify_seat(record['label'], dict(record['attrs'])['class'], record['disabled'])) for record in data]
        self.assertEqual(len(seats), 72)
        self.assertEqual(find_central_block_pairs(seats), [])

    def test_rejects_incomplete_or_shifted_row(self):
        seats = build_seats(set())
        with self.assertRaises(ValueError):
            find_central_block_pairs(seats[:-1])
        seats[6] = Seat('G7', seats[5].x + 20, 20, True)
        with self.assertRaises(ValueError):
            find_central_block_pairs(seats)


class NotificationOnlyTest(unittest.TestCase):
    def setUp(self):
        self.browser = Mock(spec=__import__('browser').MegaboxBrowser)
        self.notifier = Mock()
        self.day = '2026-12-16'
        self.showtime = Showtime('어벤져스: 둠스데이', self.day, '20:15', 8)
        self.browser.read_showtimes.return_value = [(self.showtime, Mock())]
        self.browser.read_seats.return_value = build_seats({'G8','G9','H12','H13','I12','I13'})

    def test_notification_only_mode_does_not_choose_seats(self):
        self.assertFalse(scan_date_showtimes(self.browser, self.notifier, {}, self.day))
        self.browser.restore_schedule.assert_called_once_with(self.day)
        self.notifier.notify_pairs.assert_called_once_with(self.showtime, ['H12+H13','I12+I13','G8+G9'])


if __name__ == '__main__':
    unittest.main()
