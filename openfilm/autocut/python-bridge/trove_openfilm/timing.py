"""Frame boundaries on OpenFilm's millisecond clock."""
from fractions import Fraction
from math import floor


def milliseconds(seconds: Fraction) -> int:
    return floor(1000 * seconds + Fraction(1, 2))


def span_ms(first: int, end: int, rate: Fraction) -> tuple[int, int]:
    """Round both programme boundaries, not the duration, so adjacent shots meet."""
    at = milliseconds(first / rate)
    return at, milliseconds(end / rate) - at
