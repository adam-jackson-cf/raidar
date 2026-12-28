from calc import add


def test_add() -> None:
    assert add(2, 3) == 5


def test_add_zero() -> None:
    assert add(0, 7) == 7
