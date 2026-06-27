"""Unit tests for SdcpAdapter status parsing + command envelope (no hardware)."""
import json

from app.adapters.sdcp import SdcpAdapter
from app.models import Capability, PrinterState

# A real idle status captured from a Centauri Carbon (firmware V1.4.46).
IDLE_STATUS = {
    "CurrentStatus": [0],
    "TempOfHotbed": 34.46452690709205,
    "TempOfNozzle": 35.53398821513076,
    "TempOfBox": 29.60410138135995,
    "CurrenCoord": "202.00,264.50,53.60",
    "PrintInfo": {"Status": 0, "CurrentLayer": 175, "TotalLayer": 514, "Filename": "", "Progress": 0},
}


def make() -> SdcpAdapter:
    return SdcpAdapter("c1", "Centauri #1", host="192.168.0.6", mainboard_id="ABC123")


def test_idle_suppresses_job_fields_but_keeps_temps():
    s = make()._to_status(IDLE_STATUS)
    assert s.state == PrinterState.IDLE
    assert s.progress is None
    assert s.current_job is None
    assert s.current_layer is None  # leftover layer numbers hidden when idle
    assert s.temps == {"nozzle": 35.5, "bed": 34.5, "chamber": 29.6}
    assert s.capabilities == frozenset({Capability.PAUSE, Capability.RESUME, Capability.STOP})


def test_printing_exposes_job_fields():
    st = {
        "TempOfNozzle": 210.0,
        "TempOfHotbed": 60.0,
        "PrintInfo": {"Status": 13, "CurrentLayer": 100, "TotalLayer": 200, "Filename": "x.gcode", "Progress": 50},
    }
    s = make()._to_status(st)
    assert s.state == PrinterState.PRINTING
    assert s.progress == 0.5
    assert s.current_job == "x.gcode"
    assert s.current_layer == 100
    assert s.total_layers == 200


def test_paused_and_error_states():
    paused = make()._to_status({"PrintInfo": {"Status": 10}})
    assert paused.state == PrinterState.PAUSED
    err = make()._to_status({"PrintInfo": {"Status": 13, "ErrorNumber": 5}})
    assert err.state == PrinterState.ERROR
    assert "error 5" in (err.message or "")


def test_command_envelope():
    env = json.loads(make()._cmd(129))
    assert env["Data"]["Cmd"] == 129
    assert env["Data"]["MainboardID"] == "ABC123"
    assert env["Data"]["From"] == 0
    assert env["Topic"] == "sdcp/request/ABC123"
