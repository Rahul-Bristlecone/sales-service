"""The PIN rules and the wrong-PIN wording (DESIGN.md 3.9 and 5.1). tests/test_pin_sign_in.py covers the routes."""

import pytest

from sales_service.auth.pins import (
    PIN_FORMAT_MESSAGE,
    PIN_TOO_SIMPLE_MESSAGE,
    check_pin_rules,
    wrong_pin_message,
)
from sales_service.common.errors import ApiError


@pytest.mark.parametrize("pin", ["2580", "1235", "7890", "9012", "0987", "1122", "121212", "135790", "000001", "4320", "97531"])
def test_pins_that_follow_the_rules(pin):
    assert check_pin_rules(pin, "PIN not saved") == pin


@pytest.mark.parametrize(
    "pin",
    ["", "1", "123", "1234567", "12a4", " 2580", "2580 ", "25-80", "٢٥٨٠", 2580, 25.8, None, ["2580"]],
)
def test_a_pin_is_4_to_6_ascii_digits(pin):
    with pytest.raises(ApiError) as error:
        check_pin_rules(pin, "PIN not saved")

    assert (error.value.status, error.value.title, error.value.detail, error.value.code) == (
        400,
        "PIN not saved",
        PIN_FORMAT_MESSAGE,
        None,
    )


@pytest.mark.parametrize(
    "pin",
    ["0000", "1111", "99999", "666666", "1234", "0123", "23456", "456789", "4321", "3210", "65432", "987654", "543210"],
)
def test_a_pin_isnt_all_one_digit_or_a_straight_run(pin):
    with pytest.raises(ApiError) as error:
        check_pin_rules(pin, "PIN not changed")

    assert (error.value.status, error.value.title, error.value.detail) == (400, "PIN not changed", PIN_TOO_SIMPLE_MESSAGE)


@pytest.mark.parametrize(
    ("left", "message"),
    [
        (4, "Wrong PIN. 4 more wrong tries will lock it."),
        (2, "Wrong PIN. 2 more wrong tries will lock it."),
        (1, "Wrong PIN. 1 more wrong try will lock it."),
    ],
)
def test_the_wrong_pin_message_says_how_many_tries_are_left(left, message):
    assert wrong_pin_message(left) == message
