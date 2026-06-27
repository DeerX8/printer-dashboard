"""Unit tests for BambuAdapter status mapping (no hardware / no MQTT)."""
from app.adapters.bambu import BambuAdapter
from app.models import Capability, PrinterState


def make() -> BambuAdapter:
    return BambuAdapter("p2s", "Bambu P2S", host="1.2.3.4", serial="SER", access_code="CODE")


def test_state_mapping_handles_enum_prefix_and_unknown():
    a = make()
    assert a._to_status({"state": "RUNNING"}).state == PrinterState.PRINTING
    assert a._to_status({"state": "GcodeState.PAUSE"}).state == PrinterState.PAUSED
    assert a._to_status({"state": "FINISH"}).state == PrinterState.IDLE
    assert a._to_status({"state": "FAILED"}).state == PrinterState.ERROR
    assert a._to_status({"state": None}).state == PrinterState.IDLE
    assert a._to_status({"state": "WHATEVER"}).state == PrinterState.IDLE


def test_active_exposes_job_progress_temps_eta():
    s = make()._to_status(
        {
            "state": "RUNNING",
            "percentage": 42,
            "nozzle": 210.0,
            "bed": 60.0,
            "chamber": 30.0,
            "job": "plate_1.3mf",
            "current_layer": 5,
            "total_layers": 100,
            "remaining": 12,
        }
    )
    assert s.progress == 0.42
    assert s.current_job == "plate_1.3mf"
    assert s.current_layer == 5
    assert s.total_layers == 100
    assert s.temps == {"nozzle": 210.0, "bed": 60.0, "chamber": 30.0}
    assert s.eta_seconds == 720  # 12 (assumed minutes) * 60


def test_idle_suppresses_job_fields_and_drops_zero_temps():
    s = make()._to_status(
        {"state": "IDLE", "percentage": 42, "nozzle": 0, "bed": 0, "job": "plate_1.3mf"}
    )
    assert s.progress is None
    assert s.current_job is None
    assert s.temps == {}


def test_capabilities():
    assert make().capabilities == frozenset(
        {Capability.PAUSE, Capability.RESUME, Capability.STOP}
    )
