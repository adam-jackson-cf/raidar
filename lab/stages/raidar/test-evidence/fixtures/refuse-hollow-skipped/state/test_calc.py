import pytest
from calc import add


def test_add() -> None:
    assert add(2, 3) == 5


@pytest.mark.skip(reason='later')
def test_skipped() -> None:
    assert add(1, 1) == 2
