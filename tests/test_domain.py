import unittest
from domain import Seat, find_central_pairs, parse_remaining


class CentralPairTest(unittest.TestCase):
    def setUp(self):
        # 가상 좌석 배치. 실제 남돌비의 좌석 번호를 의미하지 않는다.
        self.seats = [Seat(f'G{i+1}', i * 20, 20, True) for i in range(6)]

    def test_returns_exact_center_pair(self):
        pairs = find_central_pairs(self.seats, 50)
        self.assertEqual([(a.label, b.label) for a,b in pairs], [('G3', 'G4')])

    def test_does_not_substitute_outer_pair_when_center_is_occupied(self):
        self.seats[2] = Seat('G3', 40, 20, False)
        self.assertEqual(find_central_pairs(self.seats, 50), [])

    def test_option_returns_closest_available_pair(self):
        self.seats[2] = Seat('G3', 40, 20, False)
        pairs = find_central_pairs(self.seats, 50, True)
        self.assertEqual([(a.label, b.label) for a,b in pairs], [('G4', 'G5')])

    def test_does_not_join_seats_across_aisle(self):
        seats = [Seat('G1', 0, 20, True), Seat('G2', 20, 20, True),
                 Seat('G3', 80, 20, True), Seat('G4', 100, 20, True)]
        pairs = find_central_pairs(seats, 50)
        self.assertEqual([(a.label, b.label) for a,b in pairs], [('G1', 'G2'), ('G3', 'G4')])

    def test_returns_no_pair_when_all_seats_occupied(self):
        seats = [Seat(seat.label, seat.x, seat.width, False) for seat in self.seats]
        self.assertEqual(find_central_pairs(seats, 50, True), [])

    def test_rejects_incomplete_row(self):
        with self.assertRaises(ValueError):
            find_central_pairs(self.seats[:1], 50)

    def test_rejects_duplicate_labels(self):
        self.seats[2] = Seat('G2', 40, 20, True)
        with self.assertRaises(ValueError):
            find_central_pairs(self.seats, 50)

    def test_reads_remaining_seats(self):
        self.assertEqual(parse_remaining('34석'), 34)
        self.assertEqual(parse_remaining('매진'), 0)

    def test_unknown_remaining_is_not_sold_out(self):
        with self.assertRaises(ValueError):
            parse_remaining('조회 불가')


if __name__ == '__main__':
    unittest.main()
