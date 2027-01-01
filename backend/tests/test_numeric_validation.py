"""数値入力の有限性・桁あふれ検証。"""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.errors import ValidationError
from app.gtfs.field_input import coerce_value
from app.gtfs.issues import IssueCollector
from app.gtfs.loader.values import ValueParser
from app.gtfs.spec import get_spec
from app.gtfs.validation.codes import Code
from app.services import fare_excel_service
from app.services.fare_distance_service import _band_price
from app.services.fare_service import _price


def _field_spec(filename: str, field: str):
    return get_spec("gtfs_jp_4").get_file(filename).field_map()[field]


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity"])
def test_float_field_rejects_non_finite(value: str) -> None:
    spec = _field_spec("stops.txt", "stop_lat")

    with pytest.raises(ValidationError):
        coerce_value(spec, "stop_lat", value)


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity", "100000000"])
def test_currency_amount_editing_rejects_invalid_values(value: str) -> None:
    spec = _field_spec("fare_attributes.txt", "price")

    with pytest.raises(ValidationError):
        coerce_value(spec, "price", value)
    with pytest.raises(ValidationError):
        _price(value)
    with pytest.raises(ValidationError):
        _band_price(value)


def test_currency_amount_quantized_boundary() -> None:
    spec = _field_spec("fare_attributes.txt", "price")

    assert coerce_value(spec, "price", "99999999.99994") == Decimal("99999999.99994")
    with pytest.raises(ValidationError):
        coerce_value(spec, "price", "99999999.99995")
    assert _price("99999999.99994") == Decimal("99999999.99994")
    with pytest.raises(ValidationError):
        _price("99999999.99995")


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity", "100000000"])
def test_fare_excel_price_rejects_invalid_values(value: str) -> None:
    with pytest.raises(ValueError):
        fare_excel_service._price(value)


def test_fare_excel_price_rejects_non_finite_number() -> None:
    with pytest.raises(ValueError):
        fare_excel_service._price(float("nan"))
    with pytest.raises(ValueError):
        fare_excel_service._price(float("inf"))


@pytest.mark.parametrize("method", ["number", "decimal"])
@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity"])
def test_import_value_parser_rejects_non_finite(method: str, value: str) -> None:
    collector = IssueCollector()
    parser = ValueParser("stops.txt", collector, table="stops")

    parsed = getattr(parser, method)(value, "stop_lat")

    assert parsed is None
    assert [issue.code for issue in collector.issues] == [Code.INVALID_NUMBER]


@pytest.mark.parametrize("value", ["-1", "100000000", "99999999.99995"])
def test_import_fare_price_rejects_out_of_range(value: str) -> None:
    collector = IssueCollector()
    parser = ValueParser("fare_attributes.txt", collector, table="fare_attributes")

    parsed = parser.decimal(value, "price", max_integer_digits=8, scale=4, non_negative=True)

    assert parsed is None
    assert [issue.code for issue in collector.issues] == [Code.INVALID_NUMBER]


def test_import_bounded_text_rejects_too_long_value() -> None:
    collector = IssueCollector()
    parser = ValueParser("fare_attributes.txt", collector, table="fare_attributes")

    assert parser.bounded_text("JPY", "currency_type", max_length=3) == "JPY"
    assert parser.bounded_text("JPYY", "currency_type", max_length=3) is None
    assert [issue.code for issue in collector.issues] == [Code.VALUE_TOO_LONG]
