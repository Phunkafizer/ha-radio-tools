"""Protocol registry and rf-protocols command builders for Radio Tools."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from enum import IntEnum
import importlib
import re
from typing import Any

from rf_protocols import ModulationType, RadioFrequencyCommand


class _FallbackFS20CommandType(IntEnum):
    """Fallback FS20 command codes when rf-protocols does not yet ship fs20."""

    OFF = 0
    ON_6_25_PERCENT = 1
    ON_12_5_PERCENT = 2
    ON_18_75_PERCENT = 3
    ON_25_PERCENT = 4
    ON_31_25_PERCENT = 5
    ON_37_5_PERCENT = 6
    ON_43_75_PERCENT = 7
    ON_50_PERCENT = 8
    ON_56_25_PERCENT = 9
    ON_62_5_PERCENT = 10
    ON_68_75_PERCENT = 11
    ON_75_PERCENT = 12
    ON_81_25_PERCENT = 13
    ON_87_5_PERCENT = 14
    ON_93_75_PERCENT = 15
    ON_100_PERCENT = 16
    ON_LAST_VALUE = 17
    TOGGLE_ON_OFF = 18
    DIM_UP = 19
    DIM_DOWN = 20
    DIM_UP_DOWN = 21
    SET_TIMER = 22
    STATUS_REQUEST = 23
    OFF_TIMER = 24
    ON_TIMER = 25
    LAST_VALUE_TIMER = 26
    RESET_TO_DEFAULT = 27


class _FallbackFS20Command(RadioFrequencyCommand):
    """Fallback ELV FS20 OOK encoder compatible with rf_protocols.commands.fs20."""

    def __init__(
        self,
        *,
        housecode: str | int,
        address: str | int,
        command: _FallbackFS20CommandType,
        extension: int | None = None,
        frequency: int = 868_350_000,
        timebase_us: int = 200,
        repeat_count: int = 3,
    ) -> None:
        self.housecode = self._normalize_quaternary(housecode, 16, "housecode")
        self.address = self._normalize_quaternary(address, 8, "address")
        self.command = command
        self.extension = extension
        self.timebase_us = timebase_us
        super().__init__(
            frequency=frequency,
            modulation=ModulationType.OOK,
            repeat_count=repeat_count,
        )

    @staticmethod
    def _normalize_quaternary(value: str | int, bits: int, name: str) -> int:
        if isinstance(value, str):
            expected_len = bits // 2
            if not set(value).issubset({"1", "2", "3", "4"}):
                raise ValueError(
                    f"{name} must contain only symbols '1', '2', '3', and '4'"
                )
            if len(value) != expected_len:
                raise ValueError(f"{name} must be exactly {expected_len} characters long")
            tmp = 0
            for digit in value:
                tmp = (tmp << 2) + (int(digit) - 1)
            return tmp
        if isinstance(value, int):
            if value < 0 or value >= (1 << bits):
                raise ValueError(f"{name} must be between 0 and {(1 << bits) - 1}")
            return value
        raise ValueError(f"{name} must be a string or integer")

    def get_raw_timings(self) -> list[int]:
        symbols = {
            "0": [2 * self.timebase_us, -2 * self.timebase_us],
            "1": [3 * self.timebase_us, -3 * self.timebase_us],
        }
        data = "0000000000001"
        ba = bytearray()
        ba.append(self.housecode >> 8)
        ba.append(self.housecode & 0xFF)
        ba.append(self.address)
        ba.append(int(self.command))
        if self.extension is not None:
            ba.append(self.extension)
        ba.append(sum(ba) & 0xFF)

        for byte in ba:
            data += f"{byte:08b}"
            data += "0" if (byte.bit_count() % 2 == 0) else "1"

        timings: list[int] = []
        for symbol in data:
            timings.extend(symbols[symbol])
        timings[-1] = -10000
        return timings


@dataclass(slots=True)
class FieldSpec:
    """Metadata describing one input field for a protocol."""

    key: str
    label: str
    type: str  # text, number, hex, select, boolean, dip5, tristate12, timings
    default: Any
    required: bool = True
    min: int | None = None
    max: int | None = None
    step: int | None = None
    options: list[dict[str, Any]] | None = None
    placeholder: str | None = None
    helper_text: str | None = None
    advanced: bool = False
    visible_when: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        """Serialize field specification for the frontend."""
        data: dict[str, Any] = {
            "key": self.key,
            "label": self.label,
            "type": self.type,
            "default": self.default,
            "required": self.required,
            "advanced": self.advanced,
        }
        if self.min is not None:
            data["min"] = self.min
        if self.max is not None:
            data["max"] = self.max
        if self.step is not None:
            data["step"] = self.step
        if self.options is not None:
            data["options"] = self.options
        if self.placeholder is not None:
            data["placeholder"] = self.placeholder
        if self.helper_text is not None:
            data["helper_text"] = self.helper_text
        if self.visible_when is not None:
            data["visible_when"] = self.visible_when
        return data


@dataclass(slots=True)
class BuildResult:
    """Result of building an RF command from user parameters."""

    command: RadioFrequencyCommand
    summary: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ProtocolSpec:
    """Metadata and builder for one RF protocol."""

    id: str
    name: str
    category: str
    description: str
    default_frequency: int
    fields: list[FieldSpec]
    builder: Callable[[dict[str, Any]], BuildResult]
    quick_toggle_field: str | None = None
    switchable: bool = False
    dimmable: bool = False

    def as_dict(self) -> dict[str, Any]:
        """Serialize protocol specification for the frontend."""
        return {
            "id": self.id,
            "name": self.name,
            "category": self.category,
            "description": self.description,
            "default_frequency": self.default_frequency,
            "quick_toggle_field": self.quick_toggle_field,
            "switchable": self.switchable or self.quick_toggle_field is not None,
            "dimmable": self.dimmable,
            "fields": [f.as_dict() for f in self.fields],
        }


def _optional_import(module_path: str, attr_name: str) -> Any | None:
    """Import an attribute from rf_protocols if available in the installed version."""
    try:
        module = importlib.import_module(module_path)
    except ImportError:
        return None
    return getattr(module, attr_name, None)


def _parse_int(
    value: Any,
    name: str,
    *,
    min_val: int | None = None,
    max_val: int | None = None,
) -> int:
    """Parse an integer from int or decimal/hex string."""
    if isinstance(value, bool):
        raise ValueError(f"{name} must be an integer")
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError(f"{name} is required")
        try:
            parsed = int(text, 0)
        except ValueError as err:
            raise ValueError(f"{name} must be a valid integer or hex value") from err
    else:
        raise ValueError(f"{name} must be an integer")

    if min_val is not None and parsed < min_val:
        raise ValueError(f"{name} must be >= {min_val}")
    if max_val is not None and parsed > max_val:
        raise ValueError(f"{name} must be <= {max_val}")
    return parsed


def _parse_optional_int(
    value: Any,
    name: str,
    *,
    min_val: int | None = None,
    max_val: int | None = None,
) -> int | None:
    """Parse an optional integer (None or empty string returns None)."""
    if value is None:
        return None
    if isinstance(value, str) and not value.strip():
        return None
    return _parse_int(value, name, min_val=min_val, max_val=max_val)


def _parse_bool(value: Any, name: str) -> bool:
    """Parse a boolean value."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "1", "on", "yes"):
            return True
        if lowered in ("false", "0", "off", "no"):
            return False
    raise ValueError(f"{name} must be a boolean")


def _parse_timings(value: Any) -> list[int]:
    """Parse raw signed microsecond timings from list or delimited string."""
    if isinstance(value, list):
        raw_items = value
    elif isinstance(value, str):
        tokens = [t for t in re.split(r"[\s,;]+", value.strip()) if t]
        raw_items = tokens
    else:
        raise ValueError("timings must be a list of integers or a text sequence")

    if not raw_items:
        raise ValueError("timings must contain at least one value")

    timings: list[int] = []
    for item in raw_items:
        val = _parse_int(item, "timing")
        if val == 0:
            raise ValueError("timing values must be non-zero microseconds")
        timings.append(val)
    return timings


def encode_brennenstuhl_tristate(system_code: str, unit: str, on: bool) -> str:
    """Encode Brennenstuhl / ELRO 5-DIP + unit A-E into a 12-symbol PT2262 string."""
    code = system_code.strip()
    if len(code) != 5 or not set(code).issubset({"0", "1"}):
        raise ValueError("system_code must be exactly 5 DIP bits ('0' or '1')")

    unit_upper = unit.strip().upper()
    unit_map = {
        "A": "0FFFF",
        "B": "F0FFF",
        "C": "FF0FF",
        "D": "FFF0F",
        "E": "FFFF0",
    }
    if unit_upper not in unit_map:
        raise ValueError("unit must be one of A, B, C, D, E")

    # On PT2262 DIP switches: ON ('1') ties pin to GND -> '0', OFF ('0') floats -> 'F'.
    sys_tristate = "".join("0" if bit == "1" else "F" for bit in code)
    cmd_tristate = "0F" if on else "F0"
    return f"{sys_tristate}{unit_map[unit_upper]}{cmd_tristate}"


def encode_intertechno_classic_tristate(
    house: str, group: int, channel: int, on: bool
) -> str:
    """Encode Intertechno Classic (House A-P, Group 1-4, Channel 1-4) to PT2262 tristate."""
    house_upper = house.strip().upper()
    if len(house_upper) != 1 or not ("A" <= house_upper <= "P"):
        raise ValueError("house must be a single letter A..P")
    if group < 1 or group > 4:
        raise ValueError("group must be in range 1..4")
    if channel < 1 or channel > 4:
        raise ValueError("channel must be in range 1..4")

    house_idx = ord(house_upper) - ord("A")
    device_idx = (group - 1) * 4 + (channel - 1)

    def _bits_lsb_to_tristate(val: int, width: int) -> str:
        return "".join("F" if (val >> i) & 1 else "0" for i in range(width))

    house_sym = _bits_lsb_to_tristate(house_idx, 4)
    device_sym = _bits_lsb_to_tristate(device_idx, 4)
    fixed_sym = "0F"
    cmd_sym = "FF" if on else "F0"
    return f"{house_sym}{device_sym}{fixed_sym}{cmd_sym}"


def _rf_common_fields(
    *,
    frequency: int,
    repeat_count: int | None = None,
    repeat_key: str = "repeat_count",
    timebase_us: int | None = None,
) -> list[FieldSpec]:
    """Create common advanced RF parameter fields."""
    fields: list[FieldSpec] = [
        FieldSpec(
            key="frequency",
            label="Frequency (Hz)",
            type="number",
            default=frequency,
            min=300_000_000,
            max=930_000_000,
            step=10_000,
            helper_text=f"Default: {frequency / 1_000_000:.3f} MHz",
            advanced=True,
        )
    ]
    if timebase_us is not None:
        fields.append(
            FieldSpec(
                key="timebase_us",
                label="Timebase (µs)",
                type="number",
                default=timebase_us,
                min=50,
                max=2000,
                step=5,
                helper_text="Base pulse duration in microseconds",
                advanced=True,
            )
        )
    if repeat_count is not None:
        fields.append(
            FieldSpec(
                key=repeat_key,
                label="Repeat count",
                type="number",
                default=repeat_count,
                min=0,
                max=25,
                step=1,
                advanced=True,
            )
        )
    return fields


def _build_registry() -> dict[str, ProtocolSpec]:
    """Discover available protocols from rf_protocols and build the registry."""
    registry: dict[str, ProtocolSpec] = {}

    def register(spec: ProtocolSpec) -> None:
        registry[spec.id] = spec

    # ── PT2262 / Tristate family ───────────────────────────────────────────
    pt2262_cls = _optional_import("rf_protocols.commands.pt2262", "PT2262Command")
    if pt2262_cls is not None:

        def _build_brennenstuhl(params: dict[str, Any]) -> BuildResult:
            system_code = str(params.get("system_code", "10101"))
            unit = str(params.get("unit", "A"))
            on = _parse_bool(params.get("on", True), "on")
            tristate = encode_brennenstuhl_tristate(system_code, unit, on)
            timebase_us = _parse_int(
                params.get("timebase_us", 350), "timebase_us", min_val=50, max_val=2000
            )
            frequency = _parse_int(
                params.get("frequency", 433_920_000), "frequency", min_val=1
            )
            repeat_count = _parse_int(
                params.get("repeat_count", 5), "repeat_count", min_val=0, max_val=25
            )
            cmd = pt2262_cls(
                data=tristate,
                timebase_us=timebase_us,
                frequency=frequency,
                repeat_count=repeat_count,
            )
            return BuildResult(
                command=cmd,
                summary={
                    "tristate": tristate,
                    "system_code": system_code,
                    "unit": unit.upper(),
                    "state": "ON" if on else "OFF",
                },
            )

        register(
            ProtocolSpec(
                id="brennenstuhl",
                name="Brennenstuhl / ELRO (DIP-Switch)",
                category="Tristate / PT2262",
                description=(
                    "5-DIP system code + unit A–E (Brennenstuhl RCS 1000 N, "
                    "ELRO AB440, mumbi, etc.) encoded via PT2262."
                ),
                default_frequency=433_920_000,
                quick_toggle_field="on",
                fields=[
                    FieldSpec(
                        key="system_code",
                        label="System Code (DIP 1–5)",
                        type="dip5",
                        default="10101",
                        helper_text="1 = ON/UP, 0 = OFF/DOWN",
                    ),
                    FieldSpec(
                        key="unit",
                        label="Unit / Channel",
                        type="select",
                        default="A",
                        options=[
                            {"value": u, "label": f"Unit {u}"}
                            for u in ("A", "B", "C", "D", "E")
                        ],
                    ),
                    FieldSpec(
                        key="on",
                        label="Command",
                        type="boolean",
                        default=True,
                    ),
                    *_rf_common_fields(
                        frequency=433_920_000, repeat_count=5, timebase_us=350
                    ),
                ],
                builder=_build_brennenstuhl,
            )
        )

        def _build_intertechno_classic(params: dict[str, Any]) -> BuildResult:
            house = str(params.get("house", "A"))
            group = _parse_int(params.get("group", 1), "group", min_val=1, max_val=4)
            channel = _parse_int(
                params.get("channel", 1), "channel", min_val=1, max_val=4
            )
            on = _parse_bool(params.get("on", True), "on")
            tristate = encode_intertechno_classic_tristate(house, group, channel, on)
            timebase_us = _parse_int(
                params.get("timebase_us", 420), "timebase_us", min_val=50, max_val=2000
            )
            frequency = _parse_int(
                params.get("frequency", 433_920_000), "frequency", min_val=1
            )
            repeat_count = _parse_int(
                params.get("repeat_count", 5), "repeat_count", min_val=0, max_val=25
            )
            cmd = pt2262_cls(
                data=tristate,
                timebase_us=timebase_us,
                frequency=frequency,
                repeat_count=repeat_count,
            )
            return BuildResult(
                command=cmd,
                summary={
                    "tristate": tristate,
                    "house": house.upper(),
                    "group": group,
                    "channel": channel,
                    "state": "ON" if on else "OFF",
                },
            )

        register(
            ProtocolSpec(
                id="intertechno_classic",
                name="Intertechno Classic (Code Wheel A–P)",
                category="Tristate / PT2262",
                description=(
                    "Classic Intertechno CMR/IT-1500/PAR-1000 code-wheel sockets "
                    "(House A–P, Group 1–4, Channel 1–4) encoded via PT2262."
                ),
                default_frequency=433_920_000,
                quick_toggle_field="on",
                fields=[
                    FieldSpec(
                        key="house",
                        label="House Code (Rotary A–P)",
                        type="rotary16",
                        default="A",
                        options=[
                            {"value": chr(c), "label": chr(c)}
                            for c in range(ord("A"), ord("P") + 1)
                        ],
                        helper_text="Click a letter, use ◀ / ▶, or scroll the wheel",
                    ),
                    FieldSpec(
                        key="group",
                        label="Group",
                        type="select",
                        default=1,
                        options=[{"value": i, "label": f"Group {i}"} for i in range(1, 5)],
                    ),
                    FieldSpec(
                        key="channel",
                        label="Channel",
                        type="select",
                        default=1,
                        options=[
                            {"value": i, "label": f"Channel {i}"} for i in range(1, 5)
                        ],
                    ),
                    FieldSpec(
                        key="on",
                        label="Command",
                        type="boolean",
                        default=True,
                    ),
                    *_rf_common_fields(
                        frequency=433_920_000, repeat_count=5, timebase_us=420
                    ),
                ],
                builder=_build_intertechno_classic,
            )
        )

        def _build_pt2262(params: dict[str, Any]) -> BuildResult:
            data = str(params.get("data", "00000000000F")).strip().upper()
            timebase_us = _parse_int(
                params.get("timebase_us", 350), "timebase_us", min_val=50, max_val=2000
            )
            frequency = _parse_int(
                params.get("frequency", 433_920_000), "frequency", min_val=1
            )
            repeat_count = _parse_int(
                params.get("repeat_count", 5), "repeat_count", min_val=0, max_val=25
            )
            cmd = pt2262_cls(
                data=data,
                timebase_us=timebase_us,
                frequency=frequency,
                repeat_count=repeat_count,
            )
            return BuildResult(command=cmd, summary={"tristate": cmd.data})

        register(
            ProtocolSpec(
                id="pt2262",
                name="ITTristate / PT2262 (Raw 12 Symbols)",
                category="Tristate / PT2262",
                description=(
                    "Direct 12-symbol tristate encoding (0, 1, F, X) for PT2262 / "
                    "HX2262 and compatible chips."
                ),
                default_frequency=433_920_000,
                fields=[
                    FieldSpec(
                        key="data",
                        label="Tristate Code (A0–A11)",
                        type="tristate12",
                        default="00000000000F",
                        placeholder="00000000000F",
                        helper_text="12 symbols using 0, 1, F (floating), or X",
                    ),
                    *_rf_common_fields(
                        frequency=433_920_000, repeat_count=5, timebase_us=350
                    ),
                ],
                builder=_build_pt2262,
            )
        )

    # ── KAKU / Intertechno Self-Learning ──────────────────────────────────
    kaku_cls = _optional_import("rf_protocols.commands.kaku", "KakuCommand")
    if kaku_cls is not None:

        def _build_kaku(params: dict[str, Any]) -> BuildResult:
            kaku_id = _parse_int(
                params.get("id", 123456), "id", min_val=0, max_val=(1 << 26) - 1
            )
            group = _parse_bool(params.get("group", False), "group")
            channel = (
                None
                if group
                else _parse_int(
                    params.get("channel", 1), "channel", min_val=1, max_val=16
                )
            )
            mode = str(params.get("mode", "switch")).strip().lower()
            on: bool | None = None
            dimlevel: int | None = None
            if mode == "dim":
                dimlevel = _parse_int(
                    params.get("dimlevel", 50), "dimlevel", min_val=0, max_val=100
                )
            elif mode == "switch":
                on = _parse_bool(params.get("on", True), "on")
            else:
                raise ValueError("mode must be 'switch' or 'dim'")

            frequency = _parse_int(
                params.get("frequency", 433_920_000), "frequency", min_val=1
            )
            timebase_us = _parse_int(
                params.get("timebase_us", 275), "timebase_us", min_val=50, max_val=2000
            )
            frame_repeats = _parse_int(
                params.get("frame_repeats", 4), "frame_repeats", min_val=0, max_val=25
            )
            cmd = kaku_cls(
                id=kaku_id,
                group=group,
                channel=channel,
                on=on,
                dimlevel=dimlevel,
                frame_repeats=frame_repeats,
                frequency=frequency,
                timebase_us=timebase_us,
            )
            return BuildResult(
                command=cmd,
                summary={
                    "id": kaku_id,
                    "group": group,
                    "channel": cmd.channel,
                    "action": f"DIM {dimlevel}%" if dimlevel is not None else ("ON" if on else "OFF"),
                },
            )

        register(
            ProtocolSpec(
                id="kaku",
                name="Intertechno Self-Learning / KAKU",
                category="Switches & Dimmers",
                description=(
                    "Self-learning Intertechno / KlikAanKlikUit / Coco / Hama PPM "
                    "protocol (26-bit ID, channel 1–16, switch or dim)."
                ),
                default_frequency=433_920_000,
                quick_toggle_field="on",
                dimmable=True,
                fields=[
                    FieldSpec(
                        key="id",
                        label="System ID (26-bit)",
                        type="number",
                        default=123456,
                        min=0,
                        max=(1 << 26) - 1,
                        helper_text="0 .. 67108863 (decimal or 0x hex)",
                    ),
                    FieldSpec(
                        key="group",
                        label="Group Command (All Channels)",
                        type="boolean",
                        default=False,
                    ),
                    FieldSpec(
                        key="channel",
                        label="Channel (1–16)",
                        type="number",
                        default=1,
                        min=1,
                        max=16,
                        visible_when={"group": False},
                    ),
                    FieldSpec(
                        key="mode",
                        label="Command Mode",
                        type="select",
                        default="switch",
                        options=[
                            {"value": "switch", "label": "Switch (On / Off)"},
                            {"value": "dim", "label": "Dim Level (0–100%)"},
                        ],
                    ),
                    FieldSpec(
                        key="on",
                        label="State",
                        type="boolean",
                        default=True,
                        visible_when={"mode": "switch"},
                    ),
                    FieldSpec(
                        key="dimlevel",
                        label="Dim Level (%)",
                        type="number",
                        default=50,
                        min=0,
                        max=100,
                        visible_when={"mode": "dim"},
                    ),
                    *_rf_common_fields(
                        frequency=433_920_000,
                        repeat_count=4,
                        repeat_key="frame_repeats",
                        timebase_us=275,
                    ),
                ],
                builder=_build_kaku,
            )
        )

    # ── ELV FS20 ───────────────────────────────────────────────────────────
    fs20_cls = (
        _optional_import("rf_protocols.commands.fs20", "FS20Command")
        or _FallbackFS20Command
    )
    fs20_enum = (
        _optional_import("rf_protocols.commands.fs20", "FS20CommandType")
        or _FallbackFS20CommandType
    )
    if fs20_cls is not None and fs20_enum is not None:

        def _build_fs20(params: dict[str, Any]) -> BuildResult:
            housecode = str(params.get("housecode", "11111111")).strip()
            address = str(params.get("address", "1111")).strip()
            cmd_name = str(params.get("command", "ON_100_PERCENT")).strip()
            try:
                cmd_enum = fs20_enum[cmd_name]
            except KeyError:
                cmd_enum = fs20_enum(_parse_int(cmd_name, "command", min_val=0, max_val=31))

            extension = _parse_optional_int(
                params.get("extension"), "extension", min_val=0, max_val=255
            )
            frequency = _parse_int(
                params.get("frequency", 868_350_000), "frequency", min_val=1
            )
            timebase_us = _parse_int(
                params.get("timebase_us", 200), "timebase_us", min_val=50, max_val=2000
            )
            repeat_count = _parse_int(
                params.get("repeat_count", 3), "repeat_count", min_val=0, max_val=25
            )
            cmd = fs20_cls(
                housecode=housecode,
                address=address,
                command=cmd_enum,
                extension=extension,
                frequency=frequency,
                timebase_us=timebase_us,
                repeat_count=repeat_count,
            )
            return BuildResult(
                command=cmd,
                summary={
                    "housecode": housecode,
                    "address": address,
                    "command": cmd_enum.name,
                    "extension": extension,
                },
            )

        fs20_options = [
            {"value": member.name, "label": f"{member.value:02d} – {member.name.replace('_', ' ').title()}"}
            for member in fs20_enum
            if not member.name.startswith("UNUSED_")
        ]

        register(
            ProtocolSpec(
                id="fs20",
                name="ELV FS20 (868.35 MHz)",
                category="Switches & Dimmers",
                description=(
                    "ELV FS20 home automation protocol using quaternary housecode "
                    "(8 digits 1–4) and address (4 digits 1–4)."
                ),
                default_frequency=868_350_000,
                switchable=True,
                dimmable=True,
                fields=[
                    FieldSpec(
                        key="housecode",
                        label="House Code (8 digits, 1–4)",
                        type="text",
                        default="11111111",
                        placeholder="11111111",
                        helper_text="8 quaternary digits (each 1, 2, 3, or 4)",
                    ),
                    FieldSpec(
                        key="address",
                        label="Address / Channel (4 digits, 1–4)",
                        type="text",
                        default="1111",
                        placeholder="1111",
                        helper_text="4 quaternary digits (each 1, 2, 3, or 4)",
                    ),
                    FieldSpec(
                        key="command",
                        label="Command",
                        type="select",
                        default="ON_100_PERCENT",
                        options=fs20_options,
                    ),
                    FieldSpec(
                        key="extension",
                        label="Extension Byte (optional)",
                        type="number",
                        default="",
                        required=False,
                        min=0,
                        max=255,
                        placeholder="Leave empty if unused",
                        helper_text="Optional 0..255 parameter for timer/extended commands",
                    ),
                    *_rf_common_fields(
                        frequency=868_350_000, repeat_count=3, timebase_us=200
                    ),
                ],
                builder=_build_fs20,
            )
        )

    # ── EV1527 / RT1527 ───────────────────────────────────────────────────
    ev1527_cls = _optional_import("rf_protocols.commands.ev1527", "EV1527Command")
    if ev1527_cls is not None:

        def _build_ev1527(params: dict[str, Any]) -> BuildResult:
            device_id = _parse_int(
                params.get("device_id", 12345),
                "device_id",
                min_val=0,
                max_val=(1 << 20) - 1,
            )
            data = _parse_int(params.get("data", 1), "data", min_val=0, max_val=15)
            frequency = _parse_int(
                params.get("frequency", 433_920_000), "frequency", min_val=1
            )
            timebase_us = _parse_int(
                params.get("timebase_us", 275), "timebase_us", min_val=50, max_val=2000
            )
            frame_repeats = _parse_int(
                params.get("frame_repeats", 4), "frame_repeats", min_val=0, max_val=25
            )
            cmd = ev1527_cls(
                device_id=device_id,
                data=data,
                frame_repeats=frame_repeats,
                frequency=frequency,
                timebase_us=timebase_us,
            )
            return BuildResult(
                command=cmd,
                summary={"device_id": device_id, "data": data},
            )

        register(
            ProtocolSpec(
                id="ev1527",
                name="EV1527 / RT1527 (Logilight, eMylo)",
                category="Switches & Dimmers",
                description="24-bit PWM fixed code (20-bit device ID + 4-bit button/data).",
                default_frequency=433_920_000,
                fields=[
                    FieldSpec(
                        key="device_id",
                        label="Device ID (20-bit)",
                        type="number",
                        default=12345,
                        min=0,
                        max=(1 << 20) - 1,
                        helper_text="0 .. 1048575 (decimal or 0x hex)",
                    ),
                    FieldSpec(
                        key="data",
                        label="Data / Button (4-bit)",
                        type="number",
                        default=1,
                        min=0,
                        max=15,
                        helper_text="0 .. 15",
                    ),
                    *_rf_common_fields(
                        frequency=433_920_000,
                        repeat_count=4,
                        repeat_key="frame_repeats",
                        timebase_us=275,
                    ),
                ],
                builder=_build_ev1527,
            )
        )

    # ── Pilota Casa ────────────────────────────────────────────────────────
    pilota_cls = _optional_import("rf_protocols.commands.pilota_casa", "PilotaCasaCommand")
    if pilota_cls is not None:

        def _build_pilota_casa(params: dict[str, Any]) -> BuildResult:
            device_id = _parse_int(
                params.get("id", 1234), "id", min_val=0, max_val=65535
            )
            group = _parse_int(params.get("group", 1), "group", min_val=0, max_val=4)
            channel = (
                0
                if group == 0
                else _parse_int(
                    params.get("channel", 1), "channel", min_val=1, max_val=3
                )
            )
            on = _parse_bool(params.get("on", True), "on")
            frequency = _parse_int(
                params.get("frequency", 433_920_000), "frequency", min_val=1
            )
            timebase_us = _parse_int(
                params.get("timebase_us", 600), "timebase_us", min_val=50, max_val=2000
            )
            frame_repeats = _parse_int(
                params.get("frame_repeats", 5), "frame_repeats", min_val=0, max_val=25
            )
            cmd = pilota_cls(
                id=device_id,
                group=group,
                channel=channel,
                on=on,
                frame_repeats=frame_repeats,
                frequency=frequency,
                timebase_us=timebase_us,
            )
            return BuildResult(
                command=cmd,
                summary={
                    "id": device_id,
                    "group": group,
                    "channel": channel,
                    "state": "ON" if on else "OFF",
                },
            )

        register(
            ProtocolSpec(
                id="pilota_casa",
                name="Pilota Casa",
                category="Switches & Dimmers",
                description="Pilota Casa 32-bit PWM remote control protocol.",
                default_frequency=433_920_000,
                quick_toggle_field="on",
                fields=[
                    FieldSpec(
                        key="id",
                        label="Remote ID (16-bit)",
                        type="number",
                        default=1234,
                        min=0,
                        max=65535,
                    ),
                    FieldSpec(
                        key="group",
                        label="Group",
                        type="select",
                        default=1,
                        options=[
                            {"value": 0, "label": "All Groups (0)"},
                            {"value": 1, "label": "Group 1"},
                            {"value": 2, "label": "Group 2"},
                            {"value": 3, "label": "Group 3"},
                            {"value": 4, "label": "Group 4"},
                        ],
                    ),
                    FieldSpec(
                        key="channel",
                        label="Channel",
                        type="select",
                        default=1,
                        options=[
                            {"value": 1, "label": "Channel 1"},
                            {"value": 2, "label": "Channel 2"},
                            {"value": 3, "label": "Channel 3"},
                        ],
                        visible_when={"group": [1, 2, 3, 4]},
                    ),
                    FieldSpec(
                        key="on",
                        label="Command",
                        type="boolean",
                        default=True,
                    ),
                    *_rf_common_fields(
                        frequency=433_920_000,
                        repeat_count=5,
                        repeat_key="frame_repeats",
                        timebase_us=600,
                    ),
                ],
                builder=_build_pilota_casa,
            )
        )

    # ── Somfy RTS ──────────────────────────────────────────────────────────
    somfy_btn = _optional_import("rf_protocols.codes.somfy.rts", "SomfyRTSButton")
    if somfy_btn is not None:

        def _build_somfy(params: dict[str, Any]) -> BuildResult:
            address = _parse_int(
                params.get("address", "0x123456"),
                "address",
                min_val=0,
                max_val=0xFFFFFF,
            )
            rolling_code = _parse_int(
                params.get("rolling_code", 1),
                "rolling_code",
                min_val=0,
                max_val=0xFFFF,
            )
            btn_name = str(params.get("button", "MY")).strip().upper()
            try:
                button = somfy_btn[btn_name]
            except KeyError as err:
                raise ValueError(f"Unknown Somfy RTS button '{btn_name}'") from err
            frame_repeats = _parse_int(
                params.get("frame_repeats", 3), "frame_repeats", min_val=0, max_val=20
            )
            cmd = button.to_command(
                address=address,
                rolling_code=rolling_code,
                frame_repeats=frame_repeats,
            )
            return BuildResult(
                command=cmd,
                summary={
                    "address": f"0x{address:06X}",
                    "rolling_code": rolling_code,
                    "button": button.name,
                },
            )

        register(
            ProtocolSpec(
                id="somfy_rts",
                name="Somfy RTS (433.42 MHz)",
                category="Blinds & Hoods",
                description=(
                    "Somfy RTS rolling-code protocol (433.42 MHz). Remember to "
                    "increment the rolling code on each transmission."
                ),
                default_frequency=433_420_000,
                fields=[
                    FieldSpec(
                        key="address",
                        label="Remote Address (24-bit hex)",
                        type="hex",
                        default="0x123456",
                        placeholder="0x123456",
                        helper_text="0x000000 .. 0xFFFFFF",
                    ),
                    FieldSpec(
                        key="rolling_code",
                        label="Rolling Code (16-bit)",
                        type="number",
                        default=1,
                        min=0,
                        max=65535,
                        helper_text="Must increase after every transmission",
                    ),
                    FieldSpec(
                        key="button",
                        label="Button",
                        type="select",
                        default="MY",
                        options=[
                            {"value": m.name, "label": m.name} for m in somfy_btn
                        ],
                    ),
                    FieldSpec(
                        key="frame_repeats",
                        label="Frame repeats",
                        type="number",
                        default=3,
                        min=0,
                        max=20,
                        advanced=True,
                    ),
                ],
                builder=_build_somfy,
            )
        )

    # ── Novy Cooker Hood ───────────────────────────────────────────────────
    novy_btn = _optional_import(
        "rf_protocols.codes.novy.cooker_hood", "NovyCookerHoodButton"
    )
    if novy_btn is not None:

        def _build_novy(params: dict[str, Any]) -> BuildResult:
            channel = _parse_int(
                params.get("channel", 1), "channel", min_val=1, max_val=10
            )
            btn_name = str(params.get("button", "POWER")).strip().upper()
            try:
                button = novy_btn[btn_name]
            except KeyError as err:
                raise ValueError(f"Unknown Novy button '{btn_name}'") from err
            frequency = _parse_int(
                params.get("frequency", 433_920_000), "frequency", min_val=1
            )
            timebase_us = _parse_int(
                params.get("timebase_us", 360), "timebase_us", min_val=50, max_val=2000
            )
            repeat_count = _parse_int(
                params.get("repeat_count", 5), "repeat_count", min_val=0, max_val=25
            )
            cmd = button.to_command(
                channel=channel,
                timebase_us=timebase_us,
                frequency=frequency,
                repeat_count=repeat_count,
            )
            return BuildResult(
                command=cmd,
                summary={"channel": channel, "button": button.name},
            )

        register(
            ProtocolSpec(
                id="novy",
                name="Novy Cooker Hood",
                category="Blinds & Hoods",
                description="Novy 433.92 MHz cooker-hood remote (channels 1–10).",
                default_frequency=433_920_000,
                fields=[
                    FieldSpec(
                        key="channel",
                        label="Channel (1–10)",
                        type="number",
                        default=1,
                        min=1,
                        max=10,
                    ),
                    FieldSpec(
                        key="button",
                        label="Button",
                        type="select",
                        default="POWER",
                        options=[
                            {
                                "value": m.name,
                                "label": m.name.replace("_", " ").title(),
                            }
                            for m in novy_btn
                        ],
                    ),
                    *_rf_common_fields(
                        frequency=433_920_000, repeat_count=5, timebase_us=360
                    ),
                ],
                builder=_build_novy,
            )
        )

    # ── CAME Fixed-Code ────────────────────────────────────────────────────
    came_cls = _optional_import("rf_protocols.commands.came", "CameCommand")
    if came_cls is not None:

        def _build_came(params: dict[str, Any]) -> BuildResult:
            bit_count = _parse_int(params.get("bit_count", 12), "bit_count")
            if bit_count not in (12, 24):
                raise ValueError("bit_count must be 12 or 24")
            code = _parse_int(
                params.get("code", "0x001"),
                "code",
                min_val=0,
                max_val=(1 << bit_count) - 1,
            )
            frequency = _parse_int(
                params.get("frequency", 433_920_000), "frequency", min_val=1
            )
            cmd = came_cls(code=code, bit_count=bit_count, frequency=frequency)
            return BuildResult(
                command=cmd,
                summary={"bit_count": bit_count, "code": f"0x{code:X}"},
            )

        register(
            ProtocolSpec(
                id="came",
                name="CAME Gate / Garage (Fixed Code)",
                category="Garage Doors",
                description="CAME TOP/TAM/TWIN fixed-code 12-bit or 24-bit remote.",
                default_frequency=433_920_000,
                fields=[
                    FieldSpec(
                        key="bit_count",
                        label="Bit Length",
                        type="select",
                        default=12,
                        options=[
                            {"value": 12, "label": "12-bit"},
                            {"value": 24, "label": "24-bit"},
                        ],
                    ),
                    FieldSpec(
                        key="code",
                        label="Code (hex or decimal)",
                        type="hex",
                        default="0x001",
                        placeholder="0x123",
                    ),
                    *_rf_common_fields(frequency=433_920_000),
                ],
                builder=_build_came,
            )
        )

    # ── Hörmann HSM ────────────────────────────────────────────────────────
    hormann_cls = _optional_import("rf_protocols.commands.hormann", "HormannCommand")
    if hormann_cls is not None:

        def _build_hormann(params: dict[str, Any]) -> BuildResult:
            code = _parse_int(
                params.get("code", "0x0"),
                "code",
                min_val=0,
                max_val=(1 << 44) - 1,
            )
            frequency = _parse_int(
                params.get("frequency", 868_300_000), "frequency", min_val=1
            )
            cmd = hormann_cls(code=code, frequency=frequency)
            return BuildResult(command=cmd, summary={"code": f"0x{code:011X}"})

        register(
            ProtocolSpec(
                id="hormann",
                name="Hörmann HSM (868.3 MHz)",
                category="Garage Doors",
                description="Hörmann fixed-code 44-bit 'blue button' HSM/HS/HSE remotes.",
                default_frequency=868_300_000,
                fields=[
                    FieldSpec(
                        key="code",
                        label="44-bit Code (hex or decimal)",
                        type="hex",
                        default="0x00000000000",
                        placeholder="0x123456789AB",
                    ),
                    *_rf_common_fields(frequency=868_300_000),
                ],
                builder=_build_hormann,
            )
        )

    # ── Marantec ───────────────────────────────────────────────────────────
    marantec_cls = _optional_import("rf_protocols.commands.marantec", "MarantecCommand")
    if marantec_cls is not None:

        def _build_marantec(params: dict[str, Any]) -> BuildResult:
            code = _parse_int(
                params.get("code", "0x0"),
                "code",
                min_val=0,
                max_val=(1 << 49) - 1,
            )
            frequency = _parse_int(
                params.get("frequency", 868_350_000), "frequency", min_val=1
            )
            cmd = marantec_cls(code=code, frequency=frequency)
            return BuildResult(command=cmd, summary={"code": f"0x{code:013X}"})

        register(
            ProtocolSpec(
                id="marantec",
                name="Marantec (868.35 MHz)",
                category="Garage Doors",
                description="Marantec fixed-code 49-bit Manchester-coded gate remote.",
                default_frequency=868_350_000,
                fields=[
                    FieldSpec(
                        key="code",
                        label="49-bit Code (hex or decimal)",
                        type="hex",
                        default="0x0000000000000",
                        placeholder="0x123456789ABCD",
                    ),
                    *_rf_common_fields(frequency=868_350_000),
                ],
                builder=_build_marantec,
            )
        )

    # ── Harbor Breeze A25 ──────────────────────────────────────────────────
    hb_cls = _optional_import(
        "rf_protocols.commands.harbor_breeze_a25", "HarborBreezeA25Command"
    )
    if hb_cls is not None:

        def _build_harbor_breeze(params: dict[str, Any]) -> BuildResult:
            address = _parse_int(
                params.get("address", 0), "address", min_val=0, max_val=(1 << 13) - 1
            )
            command_val = _parse_int(
                params.get("command", 0), "command", min_val=0, max_val=(1 << 6) - 1
            )
            frequency = _parse_int(
                params.get("frequency", 315_000_000), "frequency", min_val=1
            )
            cmd = hb_cls(address=address, command=command_val, frequency=frequency)
            return BuildResult(
                command=cmd,
                summary={"address": address, "command": command_val},
            )

        register(
            ProtocolSpec(
                id="harbor_breeze_a25",
                name="Harbor Breeze A25 (315 MHz)",
                category="Fans",
                description="Harbor Breeze A25 ceiling fan remote (13-bit address, 6-bit command).",
                default_frequency=315_000_000,
                fields=[
                    FieldSpec(
                        key="address",
                        label="Address (13-bit)",
                        type="number",
                        default=0,
                        min=0,
                        max=8191,
                    ),
                    FieldSpec(
                        key="command",
                        label="Command (6-bit)",
                        type="number",
                        default=0,
                        min=0,
                        max=63,
                    ),
                    *_rf_common_fields(frequency=315_000_000),
                ],
                builder=_build_harbor_breeze,
            )
        )

    # ── Raw OOK Timings ────────────────────────────────────────────────────
    ook_cls = _optional_import("rf_protocols.commands.ook", "OOKCommand")
    if ook_cls is not None:

        def _build_raw_ook(params: dict[str, Any]) -> BuildResult:
            timings = _parse_timings(params.get("timings", ""))
            frequency = _parse_int(
                params.get("frequency", 433_920_000), "frequency", min_val=1
            )
            repeat_count = _parse_int(
                params.get("repeat_count", 1), "repeat_count", min_val=0, max_val=25
            )
            cmd = ook_cls(
                frequency=frequency,
                timings=timings,
                repeat_count=repeat_count,
            )
            return BuildResult(command=cmd, summary={"pulses": len(timings)})

        register(
            ProtocolSpec(
                id="raw_ook",
                name="Raw OOK Timings",
                category="Raw",
                description=(
                    "Transmit raw signed alternating microsecond timings "
                    "(positive = HIGH mark, negative = LOW space)."
                ),
                default_frequency=433_920_000,
                fields=[
                    FieldSpec(
                        key="timings",
                        label="Raw Timings (µs)",
                        type="timings",
                        default="350, -1050, 350, -1050, 350, -10850",
                        placeholder="350, -1050, 350, -1050, ...",
                        helper_text="Comma- or space-separated signed microseconds (Flipper RAW format)",
                    ),
                    *_rf_common_fields(frequency=433_920_000, repeat_count=1),
                ],
                builder=_build_raw_ook,
            )
        )

    return registry


PROTOCOLS: dict[str, ProtocolSpec] = _build_registry()


def get_protocol_schemas() -> list[dict[str, Any]]:
    """Return serialized protocol schemas for all available protocols."""
    return [spec.as_dict() for spec in PROTOCOLS.values()]


def build_command(protocol_id: str, params: dict[str, Any]) -> BuildResult:
    """Build a RadioFrequencyCommand for the requested protocol and parameters."""
    spec = PROTOCOLS.get(protocol_id)
    if spec is None:
        raise ValueError(f"Unknown or unavailable protocol: '{protocol_id}'")
    return spec.builder(params)


def build_switch_params(
    protocol_id: str, params: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Derive validated (on_params, off_params) for creating a Switch entity."""
    spec = PROTOCOLS.get(protocol_id)
    if spec is None:
        raise ValueError(f"Unknown or unavailable protocol: '{protocol_id}'")

    if spec.quick_toggle_field is not None:
        base = dict(params)
        if protocol_id == "kaku":
            base["mode"] = "switch"
        on_params = {**base, spec.quick_toggle_field: True}
        off_params = {**base, spec.quick_toggle_field: False}
    elif protocol_id == "fs20":
        base = dict(params)
        cmd_name = str(base.get("command", "ON_100_PERCENT")).strip()
        on_cmd = "ON_100_PERCENT" if cmd_name == "OFF" else cmd_name
        on_params = {**base, "command": on_cmd}
        off_params = {**base, "command": "OFF"}
    else:
        raise ValueError(
            f"Protocol '{spec.name}' does not support creating a Switch entity"
        )

    # Validate both ON and OFF commands immediately
    build_command(protocol_id, on_params)
    build_command(protocol_id, off_params)
    return on_params, off_params


def build_dim_command(
    protocol_id: str, base_params: dict[str, Any], brightness: int
) -> BuildResult:
    """Build a dimmable RF command from Home Assistant brightness (0..255)."""
    clamped = max(0, min(255, int(brightness)))

    if protocol_id == "kaku":
        if clamped == 0:
            return build_command("kaku", {**base_params, "mode": "switch", "on": False})
        dimlevel = max(1, min(100, round(clamped * 100 / 255)))
        return build_command(
            "kaku", {**base_params, "mode": "dim", "dimlevel": dimlevel}
        )

    if protocol_id == "fs20":
        if clamped == 0:
            return build_command("fs20", {**base_params, "command": "OFF"})
        # FS20 brightness levels 1..16 correspond to 6.25%..100%
        step = max(1, min(16, round(clamped * 16 / 255)))
        return build_command("fs20", {**base_params, "command": str(step)})

    raise ValueError(f"Protocol '{protocol_id}' does not support dimming")


