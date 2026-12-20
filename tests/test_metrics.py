"""Consistency tests for the metric catalog."""

from __future__ import annotations

import pytest
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.components.sensor.const import (
    DEVICE_CLASS_STATE_CLASSES,
    DEVICE_CLASS_UNITS,
)
from homeassistant.const import PERCENTAGE

from custom_components.checkmk.metrics import (
    METRIC_SPECS,
    UNIT_SUFFIX_SPECS,
    MetricSpec,
    spec_for,
)

ALL_SPECS = [
    *(pytest.param(spec, id=name) for name, spec in METRIC_SPECS.items()),
    *(
        pytest.param(spec, id=f"suffix:{suffix}")
        for suffix, spec in UNIT_SUFFIX_SPECS.items()
    ),
]


@pytest.mark.parametrize("spec", ALL_SPECS)
def test_spec_is_valid_for_home_assistant(spec: MetricSpec) -> None:
    # HA logs a warning (and drops statistics) when unit, device class and
    # state class do not fit together - catch that here instead.
    if spec.device_class is None:
        return
    assert spec.unit in DEVICE_CLASS_UNITS[spec.device_class]
    assert spec.state_class in DEVICE_CLASS_STATE_CLASSES[spec.device_class]


@pytest.mark.parametrize(
    ("metric", "suffix", "unit", "device_class"),
    [
        ("util", None, PERCENTAGE, None),
        ("fs_used_percent", None, PERCENTAGE, None),
        ("mem_used", None, "B", SensorDeviceClass.DATA_SIZE),
        ("uptime", None, "s", SensorDeviceClass.DURATION),
        ("power", None, "W", SensorDeviceClass.POWER),
        ("power_w", None, "W", SensorDeviceClass.POWER),
        ("temp", None, "°C", SensorDeviceClass.TEMPERATURE),
        ("custom_pct", "%", PERCENTAGE, None),
        ("custom_size", "MB", "MB", SensorDeviceClass.DATA_SIZE),
        ("rta", "ms", "ms", SensorDeviceClass.DURATION),
        ("custom_power", "W", "W", SensorDeviceClass.POWER),
        ("custom_temp", "°C", "°C", SensorDeviceClass.TEMPERATURE),
    ],
)
def test_units_map_to_device_class_and_measurement(
    metric: str, suffix: str | None, unit: str, device_class
) -> None:
    spec = spec_for(metric, suffix)
    assert spec is not None
    assert spec.unit == unit
    assert spec.device_class == device_class
    assert spec.state_class == SensorStateClass.MEASUREMENT


def test_catalog_beats_suffix() -> None:
    assert spec_for("fs_used", "B").unit == "MiB"


def test_unknown_metric_and_suffix() -> None:
    assert spec_for("whatever") is None
    assert spec_for("whatever", "furlongs") is None
