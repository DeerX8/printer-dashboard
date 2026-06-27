"""Unit tests for MoonrakerAdapter pure logic (no hardware / no WebSocket):
state mapping, delta-merge, and field derivation."""
from app.adapters.moonraker import MoonrakerAdapter
from app.models import Capability, PrinterState


def make() -> MoonrakerAdapter:
    return MoonrakerAdapter("neptune4", "Neptune 4 Max", host="192.168.0.50", port=80)


def test_base_and_ws_urls_use_configured_port():
    a = make()
    assert a._base == "http://192.168.0.50:80"
    assert a._ws_url == "ws://192.168.0.50:80/websocket"
    assert a.capabilities == frozenset({Capability.PAUSE, Capability.RESUME, Capability.STOP})


def test_state_mapping():
    a = make()
    cases = {
        "standby": PrinterState.IDLE,
        "printing": PrinterState.PRINTING,
        "paused": PrinterState.PAUSED,
        "complete": PrinterState.IDLE,
        "cancelled": PrinterState.IDLE,
        "error": PrinterState.ERROR,
    }
    for native, expected in cases.items():
        a._objs = {"print_stats": {"state": native}}
        assert a._to_status().state == expected, native


def test_delta_merge_keeps_prior_fields():
    a = make()
    # full snapshot
    a._merge(
        {
            "print_stats": {"state": "printing", "filename": "benchy.gcode", "print_duration": 600.0},
            "virtual_sdcard": {"progress": 0.25},
            "heater_bed": {"temperature": 60.0},
            "extruder": {"temperature": 210.0},
        }
    )
    # a delta touching only the bed temperature
    changed = a._merge({"heater_bed": {"temperature": 60.4}})
    assert changed is True
    s = a._to_status()
    # prior fields survive the partial update
    assert s.current_job == "benchy.gcode"
    assert s.progress == 0.25
    assert s.temps["bed"] == 60.4
    assert s.temps["nozzle"] == 210.0


def test_delta_with_no_tracked_object_is_ignored():
    a = make()
    assert a._merge({"toolhead": {"position": [0, 0, 0]}}) is False


def test_progress_job_eta_only_when_active():
    a = make()
    # printing -> progress, job, and a derived ETA are present
    a._objs = {
        "print_stats": {"state": "printing", "filename": "x.gcode", "print_duration": 300.0},
        "virtual_sdcard": {"progress": 0.5},
    }
    s = a._to_status()
    assert s.progress == 0.5
    assert s.current_job == "x.gcode"
    assert s.eta_seconds == 300  # 300/0.5 - 300

    # idle -> progress/job suppressed
    a._objs = {"print_stats": {"state": "standby", "filename": "x.gcode"}, "virtual_sdcard": {"progress": 0.0}}
    s = a._to_status()
    assert s.progress is None
    assert s.current_job is None
    assert s.eta_seconds is None


def test_force_state_for_klippy_shutdown():
    a = make()
    a._objs = {"print_stats": {"state": "printing"}, "extruder": {"temperature": 200.0}}
    s = a._to_status(force_state=PrinterState.ERROR, message="Klipper shutdown")
    assert s.state == PrinterState.ERROR
    assert s.message == "Klipper shutdown"
    assert s.temps["nozzle"] == 200.0
