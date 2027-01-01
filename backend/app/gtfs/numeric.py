"""金額など数値入力の共通判定。"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

# fare_attributes.price は Numeric(12, 4)。整数部 8 桁（1 億未満）が上限。
MAX_CURRENCY_AMOUNT = Decimal("100000000")
CURRENCY_AMOUNT_QUANTUM = Decimal("0.0001")


def is_valid_currency_amount(value: Decimal) -> bool:
    """有限かつ 0 以上、4 桁丸め後も 1 億未満か。"""
    if not value.is_finite() or value < 0:
        return False
    try:
        quantized = value.quantize(CURRENCY_AMOUNT_QUANTUM)
    except InvalidOperation:
        return False
    return Decimal(0) <= quantized < MAX_CURRENCY_AMOUNT


__all__ = [
    "CURRENCY_AMOUNT_QUANTUM",
    "MAX_CURRENCY_AMOUNT",
    "is_valid_currency_amount",
]
