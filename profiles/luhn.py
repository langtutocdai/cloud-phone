"""IMEI / ICCID Luhn helpers (3GPP TS 23.003)."""

from __future__ import annotations


def luhn_checksum(digits: str) -> int:
    if not digits.isdigit():
        raise ValueError("Luhn input must be digits")
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2 == 1:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10


def luhn_check_digit(body: str) -> str:
    if not body.isdigit():
        raise ValueError("Luhn body must be digits")
    total = 0
    for index, char in enumerate(reversed(body)):
        value = int(char)
        if index % 2 == 0:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return str((10 - (total % 10)) % 10)


def make_imei(tac: str, snr: str) -> str:
    if len(tac) != 8 or not tac.isdigit():
        raise ValueError("TAC must be 8 digits")
    if len(snr) != 6 or not snr.isdigit():
        raise ValueError("SNR must be 6 digits")
    body = tac + snr
    return body + luhn_check_digit(body)


def imei_is_valid(imei: str) -> bool:
    return len(imei) == 15 and imei.isdigit() and luhn_checksum(imei) == 0


def make_iccid(body19: str) -> str:
    if len(body19) != 19 or not body19.isdigit():
        raise ValueError("ICCID body must be 19 digits")
    return body19 + luhn_check_digit(body19)
