"""Unit tests for Radio Tools protocol registry and rf-protocols builders."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
import unittest

# Allow running tests against the sibling rf-protocols checkout when not installed in site-packages.
_ROOT = Path(__file__).resolve().parent.parent
_SIBLING_RF_PROTOCOLS = _ROOT.parent / "rf-protocols"
if _SIBLING_RF_PROTOCOLS.is_dir() and str(_SIBLING_RF_PROTOCOLS) not in sys.path:
    sys.path.insert(0, str(_SIBLING_RF_PROTOCOLS))

# Import protocols.py directly without importing Home Assistant in __init__.py.
_PROTOCOLS_PATH = _ROOT / "custom_components" / "radio_tools" / "protocols.py"
_SPEC = importlib.util.spec_from_file_location("radio_tools_protocols", _PROTOCOLS_PATH)
assert _SPEC is not None and _SPEC.loader is not None
protocols = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = protocols
_SPEC.loader.exec_module(protocols)

from rf_protocols import ModulationType, RadioFrequencyCommand  # noqa: E402


class TestProtocolEncoders(unittest.TestCase):
    """Test tristate helpers and protocol command builders."""

    def test_brennenstuhl_tristate_encoding(self) -> None:
        self.assertEqual(
            protocols.encode_brennenstuhl_tristate("10101", "A", True),
            "0F0F00FFFF0F",
        )
        self.assertEqual(
            protocols.encode_brennenstuhl_tristate("11111", "C", False),
            "00000FF0FFF0",
        )
        with self.assertRaises(ValueError):
            protocols.encode_brennenstuhl_tristate("101", "A", True)
        with self.assertRaises(ValueError):
            protocols.encode_brennenstuhl_tristate("10101", "Z", True)

    def test_intertechno_classic_tristate_encoding(self) -> None:
        # House A (0000), Group 1 + Channel 1 -> device 0 (0000), fixed 0F, ON -> FF
        self.assertEqual(
            protocols.encode_intertechno_classic_tristate("A", 1, 1, True),
            "000000000FFF",
        )
        # House P (FFFF), Group 4 + Channel 4 -> device 15 (FFFF), fixed 0F, OFF -> F0
        self.assertEqual(
            protocols.encode_intertechno_classic_tristate("P", 4, 4, False),
            "FFFFFFFF0FF0",
        )
        # House B (F000), Group 1 + Channel 2 -> device 1 (F000), fixed 0F, ON -> FF
        self.assertEqual(
            protocols.encode_intertechno_classic_tristate("B", 1, 2, True),
            "F000F0000FFF",
        )
        with self.assertRaises(ValueError):
            protocols.encode_intertechno_classic_tristate("Q", 1, 1, True)

    def test_all_registered_protocols_build_with_defaults(self) -> None:
        schemas = protocols.get_protocol_schemas()
        self.assertGreaterEqual(len(schemas), 10)

        for schema in schemas:
            proto_id = schema["id"]
            defaults = {f["key"]: f["default"] for f in schema["fields"]}
            with self.subTest(protocol=proto_id):
                result = protocols.build_command(proto_id, defaults)
                self.assertIsInstance(result.command, RadioFrequencyCommand)
                self.assertEqual(result.command.modulation, ModulationType.OOK)
                timings = result.command.get_raw_timings()
                self.assertIsInstance(timings, list)
                self.assertGreater(len(timings), 0)

    def test_fs20_builder(self) -> None:
        if "fs20" not in protocols.PROTOCOLS:
            self.skipTest("fs20 not present in rf-protocols")
        result = protocols.build_command(
            "fs20",
            {
                "housecode": "12341234",
                "address": "1112",
                "command": "ON_100_PERCENT",
                "extension": "",
            },
        )
        self.assertEqual(result.command.frequency, 868_350_000)
        self.assertGreater(len(result.command.get_raw_timings()), 20)

        with self.assertRaises(ValueError):
            protocols.build_command(
                "fs20",
                {
                    "housecode": "12345678",  # invalid quaternary digits
                    "address": "1111",
                    "command": "OFF",
                },
            )

    def test_kaku_switch_and_dim(self) -> None:
        if "kaku" not in protocols.PROTOCOLS:
            self.skipTest("kaku not present in rf-protocols")
        sw = protocols.build_command(
            "kaku",
            {"id": 42, "group": False, "channel": 3, "mode": "switch", "on": True},
        )
        self.assertEqual(sw.summary["action"], "ON")
        self.assertGreater(len(sw.command.get_raw_timings()), 100)

        dim = protocols.build_command(
            "kaku",
            {"id": 42, "group": True, "mode": "dim", "dimlevel": 75},
        )
        self.assertEqual(dim.summary["action"], "DIM 75%")
        self.assertGreater(len(dim.command.get_raw_timings()), len(sw.command.get_raw_timings()))

    def test_somfy_rts_hex_address(self) -> None:
        if "somfy_rts" not in protocols.PROTOCOLS:
            self.skipTest("somfy_rts not present in rf-protocols")
        res = protocols.build_command(
            "somfy_rts",
            {"address": "0xABCDEF", "rolling_code": 10, "button": "UP"},
        )
        self.assertEqual(res.command.frequency, 433_420_000)
        self.assertEqual(res.summary["address"], "0xABCDEF")

    def test_raw_ook_parsing(self) -> None:
        res = protocols.build_command(
            "raw_ook",
            {"timings": "350, -1050 350; -3500", "frequency": 433_920_000, "repeat_count": 2},
        )
        self.assertEqual(res.command.get_raw_timings(), [350, -1050, 350, -3500])
        self.assertEqual(res.command.repeat_count, 2)

        with self.assertRaises(ValueError):
            protocols.build_command("raw_ook", {"timings": "350, 0, -350"})

    def test_unknown_protocol_raises(self) -> None:
        with self.assertRaises(ValueError):
            protocols.build_command("does_not_exist", {})

    def test_fallback_fs20_matches_rf_protocols_fs20(self) -> None:
        try:
            from rf_protocols.commands.fs20 import FS20Command, FS20CommandType
        except ImportError:
            self.skipTest("rf_protocols.commands.fs20 not available in installed rf-protocols")

        ref = FS20Command(
            housecode="12344321",
            address="1214",
            command=FS20CommandType.ON_100_PERCENT,
        )
        fb = protocols._FallbackFS20Command(
            housecode="12344321",
            address="1214",
            command=protocols._FallbackFS20CommandType.ON_100_PERCENT,
        )
        self.assertEqual(fb.frequency, ref.frequency)
        self.assertEqual(fb.repeat_count, ref.repeat_count)
        self.assertEqual(fb.get_raw_timings(), ref.get_raw_timings())

    def test_build_switch_params(self) -> None:
        on_p, off_p = protocols.build_switch_params(
            "brennenstuhl", {"system_code": "10101", "unit": "B", "on": False}
        )
        self.assertTrue(on_p["on"])
        self.assertFalse(off_p["on"])

        fs_on, fs_off = protocols.build_switch_params(
            "fs20", {"housecode": "11111111", "address": "1112", "command": "OFF"}
        )
        self.assertEqual(fs_on["command"], "ON_100_PERCENT")
        self.assertEqual(fs_off["command"], "OFF")

        kaku_on, kaku_off = protocols.build_switch_params(
            "kaku", {"id": 99, "group": False, "channel": 2, "mode": "dim", "dimlevel": 50}
        )
        self.assertEqual(kaku_on["mode"], "switch")
        self.assertTrue(kaku_on["on"])
        self.assertFalse(kaku_off["on"])

        with self.assertRaises(ValueError):
            protocols.build_switch_params("raw_ook", {"timings": "350, -350"})

    def test_build_dim_command(self) -> None:
        kaku_half = protocols.build_dim_command(
            "kaku", {"id": 99, "group": False, "channel": 2}, 128
        )
        self.assertEqual(kaku_half.summary["action"], "DIM 50%")

        kaku_off = protocols.build_dim_command(
            "kaku", {"id": 99, "group": False, "channel": 2}, 0
        )
        self.assertEqual(kaku_off.summary["action"], "OFF")

        fs_half = protocols.build_dim_command(
            "fs20", {"housecode": "11111111", "address": "1112"}, 128
        )
        self.assertEqual(fs_half.summary["command"], "ON_50_PERCENT")

        fs_off = protocols.build_dim_command(
            "fs20", {"housecode": "11111111", "address": "1112"}, 0
        )
        self.assertEqual(fs_off.summary["command"], "OFF")

        with self.assertRaises(ValueError):
            protocols.build_dim_command("brennenstuhl", {"system_code": "10101", "unit": "A"}, 128)


if __name__ == "__main__":
    unittest.main()
