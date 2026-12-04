from dataclasses import dataclass
from statistics import median
import re


@dataclass(frozen=True)
class Showtime:
    movie: str
    date: str
    time: str
    remaining: int

    @property
    def key(self) -> str:
        return f'{self.movie}|{self.date}|{self.time}'


@dataclass(frozen=True)
class Seat:
    label: str
    x: float
    width: float
    available: bool


def parse_remaining(text: str) -> int:
    if text.strip() == '매진':
        return 0
    match = re.fullmatch(r'\s*([\d,]+)\s*석\s*', text)
    if not match:
        raise ValueError(f'잔여석 형식을 확인할 수 없습니다: {text!r}')
    return int(match[1].replace(',', ''))


def parse_seat_number(label: str) -> int:
    # G열 전체 좌석의 번호를 읽어야 매진 좌석을 포함한 중앙 위치를 계산할 수 있다.
    match = re.fullmatch(r'G\s*0*(\d+)', label.strip(), re.IGNORECASE)
    if not match:
        raise ValueError(f'G열 좌석 번호 형식 오류: {label!r}')
    return int(match[1])


def find_central_pairs(seats: list[Seat], screen_center_x: float,
                       allow_nearest_available: bool = False) -> list[tuple[Seat, Seat]]:
    if len(seats) < 2:
        raise ValueError('G열 전체 배치를 읽지 못했습니다.')
    ordered = sorted(seats, key=lambda seat: seat.x)
    numbers = [parse_seat_number(seat.label) for seat in ordered]
    if len(set(numbers)) != len(numbers) or len({seat.x for seat in ordered}) != len(ordered):
        raise ValueError('좌석 번호 또는 위치가 중복되었습니다.')
    if any(seat.width <= 0 for seat in ordered):
        raise ValueError('좌석 폭을 읽지 못했습니다.')
    if not ordered[0].x <= screen_center_x <= ordered[-1].x:
        raise ValueError('스크린 중앙이 G열 범위 밖에 있습니다.')

    # 연속 번호여도 통로를 사이에 둔 좌석은 2연석이 아니다.
    typical_width = median(seat.width for seat in ordered)
    adjacent_pairs = [
        (left, right) for left, right in zip(ordered, ordered[1:])
        if abs(parse_seat_number(left.label) - parse_seat_number(right.label)) == 1
        and right.x - left.x <= typical_width * 1.5
    ]
    if not adjacent_pairs:
        raise ValueError('인접 좌석을 확인하지 못했습니다.')

    def center_distance(pair: tuple[Seat, Seat]) -> float:
        return abs((pair[0].x + pair[1].x) / 2 - screen_center_x)

    # 기본값은 전체 배치의 최중앙 2연석만 알림. 매진이라고 외곽으로 이동하지 않는다.
    if allow_nearest_available:
        candidates = [pair for pair in adjacent_pairs if all(s.available for s in pair)]
        if not candidates:
            return []
    else:
        candidates = adjacent_pairs
    closest_distance = min(map(center_distance, candidates))
    return [pair for pair in candidates
            if abs(center_distance(pair) - closest_distance) <= 0.5
            and all(seat.available for seat in pair)]


TARGET_ROWS = ('G', 'H', 'I')
EXPECTED_ROW_SIZE = 24
CENTRAL_SEAT_NUMBERS = range(7, 19)


def parse_target_seat(label: str) -> tuple[str, int]:
    """관람 대상 열과 좌석 번호를 분리한다."""
    match = re.fullmatch(r'([GHI])\s*0*(\d+)', label.strip(), re.IGNORECASE)
    if not match:
        raise ValueError(f'대상 좌석 번호 형식 오류: {label!r}')
    return match[1].upper(), int(match[2])


def find_central_block_pairs(seats: list[Seat]) -> list[tuple[Seat, Seat]]:
    # 각 열의 전체 배치를 검증한 후 중앙 블록의 모든 인접 조합을 확인한다.
    # 좌석이 연속 번호여도 실제 통로가 있으면 같은 2연석으로 취급하지 않는다.
    rows = {row: [] for row in TARGET_ROWS}
    for seat in seats:
        row, _ = parse_target_seat(seat.label)
        rows[row].append(seat)

    ranked_pairs = []
    for row_index, row in enumerate(TARGET_ROWS):
        ordered = sorted(rows[row], key=lambda seat: seat.x)
        numbers = [parse_target_seat(seat.label)[1] for seat in ordered]
        if numbers != list(range(1, EXPECTED_ROW_SIZE + 1)):
            raise ValueError(f'{row}열 전체 24석의 번호/배치 불일치')
        if len({seat.x for seat in ordered}) != EXPECTED_ROW_SIZE or any(seat.width <= 0 for seat in ordered):
            raise ValueError(f'{row}열 좌석 좌표 불일치')
        typical_width = median(seat.width for seat in ordered)
        center_x = (ordered[0].x + ordered[-1].x) / 2
        # 진단에서 확인한 중앙 블록(7~18번)이 실제 화면에서도 동일한지 확인한다.
        for left, right in zip(ordered, ordered[1:]):
            left_number = parse_target_seat(left.label)[1]
            right_number = parse_target_seat(right.label)[1]
            is_adjacent = right.x - left.x <= typical_width * 1.5
            if left_number in (6, 18):
                if is_adjacent:
                    raise ValueError(f'{row}열 통로 배치 불일치')
                continue
            if not is_adjacent:
                raise ValueError(f'{row}열 좌석 간격 불일치')
            if left_number not in CENTRAL_SEAT_NUMBERS or right_number not in CENTRAL_SEAT_NUMBERS:
                continue
            if left.available and right.available:
                distance = abs((left.x + right.x) / 2 - center_x) / typical_width
                ranked_pairs.append((distance, row_index, left_number, (left, right)))
    # 동일 회차에서는 중앙에 가까운 조합부터, 동률이면 G/H/I 순으로 정렬한다.
    ranked_pairs.sort(key=lambda entry: entry[:3])
    return [entry[3] for entry in ranked_pairs]
