from calc import add


def test_add() -> None:
    assert add(2, 3) == 5


def test_tautology() -> None:
    assert 1 == 1
