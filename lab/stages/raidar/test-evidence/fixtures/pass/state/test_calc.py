from calc import add


def test_add() -> None:
    assert add(2, 3) == 5


from calc import multiply


def test_multiply() -> None:
    assert multiply(3, 4) == 12
