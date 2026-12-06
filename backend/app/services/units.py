"""计量单位归一与限值比较。

检测报告的检出值和限值经常使用不同单位（mg/kg、μg/kg、g/kg 等）。
比较前必须先把两边换算到同一基准，并保留精确的十进制结果，
这样 "10 mg/kg" 与 "10000 μg/kg" 才能被判定为恰好达到限值而不是超过限值。
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import re


class MeasurementError(ValueError):
    """读数或限值无法解析、单位不一致等可回显给用户的错误。"""


# 单位 -> (基准维度, 换算到基准单位的系数)
# 土壤/固体按质量基准归一为 mg/kg；水样按体积基准归一为 mg/L。
_UNITS: dict[str, tuple[str, Decimal]] = {
    "mg/kg": ("mass", Decimal("1")),
    "mgkg-1": ("mass", Decimal("1")),
    "ppm": ("mass", Decimal("1")),
    "g/kg": ("mass", Decimal("1000")),
    "gkg-1": ("mass", Decimal("1000")),
    "mg/g": ("mass", Decimal("1000")),
    "μg/kg": ("mass", Decimal("0.001")),
    "ug/kg": ("mass", Decimal("0.001")),
    "µg/kg": ("mass", Decimal("0.001")),
    "μgkg-1": ("mass", Decimal("0.001")),
    "ugkg-1": ("mass", Decimal("0.001")),
    "ng/g": ("mass", Decimal("0.001")),
    "ngg-1": ("mass", Decimal("0.001")),
    "ppb": ("mass", Decimal("0.001")),
    "ng/kg": ("mass", Decimal("0.000001")),
    "ngkg-1": ("mass", Decimal("0.000001")),
    "%": ("mass", Decimal("10000")),
    "mg/100g": ("mass", Decimal("10")),
    "mg/100克": ("mass", Decimal("10")),
    "g/100g": ("mass", Decimal("10000")),
    "mg/L": ("volume", Decimal("1")),
    "mg/l": ("volume", Decimal("1")),
    "g/L": ("volume", Decimal("1000")),
    "g/l": ("volume", Decimal("1000")),
    "μg/L": ("volume", Decimal("0.001")),
    "ug/L": ("volume", Decimal("0.001")),
    "ug/l": ("volume", Decimal("0.001")),
    "μg/l": ("volume", Decimal("0.001")),
    "ng/mL": ("volume", Decimal("0.001")),
    "ng/ml": ("volume", Decimal("0.001")),
}

_NUMBER = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?", re.IGNORECASE)
_UNIT_CHARS = re.compile(r"[A-Za-zμµ%/²³·]+(?:[0-9]*)?")


def _canonical_unit(unit: str) -> str:
    unit = unit.strip().replace(" ", "")
    unit = unit.replace("µ", "μ").replace("·", "")
    # 常见的 "mg/kg-1" 写法统一成 mgkg-1 便于查表
    if unit.startswith("mg/kg"):
        unit = "mg/kg" + unit[len("mg/kg"):]
    return unit


def parse_measurement(text: object, default_unit: str | None = None) -> tuple[Decimal, str]:
    """把 "35.2 mg/kg" 一类文本拆成数值和单位，允许单位单独传入。"""
    raw = str(text or "").strip().replace(",", "")
    if not raw:
        raise MeasurementError("缺少检出值或限值")
    match = _NUMBER.match(raw)
    if not match:
        raise MeasurementError(f"读数「{raw}」不是有效数字")
    try:
        value = Decimal(match.group(0))
    except InvalidOperation as exc:
        raise MeasurementError(f"读数「{raw}」不是有效数字") from exc
    rest = raw[match.end():].strip()
    unit = default_unit or ""
    if rest:
        # 允许 "10 mg/kg" 和 "10mg/kg" 两种写法；只取数字后的单位字符
        unit_match = _UNIT_CHARS.match(rest)
        if unit_match:
            unit = unit_match.group(0)
    unit = _canonical_unit(unit)
    if not unit:
        raise MeasurementError(f"读数「{raw}」缺少计量单位，无法与限值核对")
    if unit not in _UNITS:
        raise MeasurementError(f"计量单位「{unit}」未登记换算关系，无法核对限值")
    return value, unit


def normalize(value: Decimal, unit: str) -> tuple[str, Decimal]:
    dimension, factor = _UNITS[unit]
    converted = value * factor
    # 去掉 Decimal 尾随零，同时避免科学计数法
    normalized = format(converted.normalize(), "f")
    return dimension, Decimal(normalized)


@dataclass(frozen=True)
class Comparison:
    reading: Decimal
    limit: Decimal
    reading_unit: str
    limit_unit: str
    dimension: str
    reading_normalized: str
    limit_normalized: str
    limit_relation: str
    verdict: str
    exceed: bool
    ratio: str

    def as_dict(self) -> dict[str, object]:
        return {
            "检出值单位": self.reading_unit,
            "标准限值单位": self.limit_unit,
            "归一检出值": self.reading_normalized,
            "归一限值": self.limit_normalized,
            "计量基准": "mg/kg" if self.dimension == "mass" else "mg/L",
            "限值比较": self.limit_relation,
            "判定结论": self.verdict,
            "是否超标": self.exceed,
            "占限值比例": self.ratio,
        }


def compare_measurements(reading_text: object, limit_text: object) -> Comparison:
    """核对检出值与限值；单位先归一，再严格区分达到限值与超过限值。"""
    reading, reading_unit = parse_measurement(reading_text)
    limit, limit_unit = parse_measurement(limit_text)
    reading_dim, reading_norm = normalize(reading, reading_unit)
    limit_dim, limit_norm = normalize(limit, limit_unit)
    if reading_dim != limit_dim:
        base = "质量基准（mg/kg）" if reading_dim == "mass" else "体积基准（mg/L）"
        other = "质量基准（mg/kg）" if limit_dim == "mass" else "体积基准（mg/L）"
        raise MeasurementError(
            f"检出值按{base}计量、限值按{other}计量，计量单位不一致，不能直接比较"
        )

    if reading_norm > limit_norm:
        relation, verdict, exceed = "超过限值", "超标", True
    elif reading_norm == limit_norm:
        # 恰好等于限值是边界值：达到限值但仍然达标，不能算作超标。
        relation, verdict, exceed = "达到限值", "达标", False
    else:
        relation, verdict, exceed = "低于限值", "达标", False

    ratio = "—"
    if limit_norm:
        ratio = format((reading_norm / limit_norm).quantize(Decimal("0.0001")), "f")
    return Comparison(
        reading=reading,
        limit=limit,
        reading_unit=reading_unit,
        limit_unit=limit_unit,
        dimension=reading_dim,
        reading_normalized=format(reading_norm.normalize(), "f"),
        limit_normalized=format(limit_norm.normalize(), "f"),
        limit_relation=relation,
        verdict=verdict,
        exceed=exceed,
        ratio=ratio,
    )


def equivalent_values(left: object, right: object) -> bool:
    """两个带单位的读数是否在归一后等值（用于方法限值一致性校验）。"""
    try:
        left_value, left_unit = parse_measurement(left)
        right_value, right_unit = parse_measurement(right)
        left_dim, left_norm = normalize(left_value, left_unit)
        right_dim, right_norm = normalize(right_value, right_unit)
        return left_dim == right_dim and left_norm == right_norm
    except MeasurementError:
        return False
