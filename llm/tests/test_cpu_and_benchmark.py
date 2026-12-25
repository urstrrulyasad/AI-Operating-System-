import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "scripts"

def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_cpu_profiles_reserve_and_battery():
    p = load("choose_cpu_profile")
    assert p.choose_profile(12, 6, False) == ("performance", 6, 6)
    assert p.choose_profile(12, 6, True) == ("battery", 2, 3)
    assert p.choose_profile(4, 2, False) == ("performance", 2, 2)
    assert p.choose_profile(1, 1, False) == ("performance", 1, 1)
    assert p.choose_profile(16, 8, False, "balanced")[1] == 3


def test_benchmark_uses_reported_decode_timings(monkeypatch):
    b = load("benchmark_runtime")
    def request(path, body=None, timeout=90):
        if path == "/health": return {"status": "ok"}
        if path == "/v1/models": return {"data": [{"id": "test-model"}]}
        return {"usage": {"completion_tokens": 64}, "timings": {"predicted_per_second": 32.5}}
    monkeypatch.setattr(b, "request", request)
    result = b.measure(3, 64, 1)
    assert result["median_decode_tokens_per_second"] == 32.5
    assert result["target_30_tps_met"] and not result["target_100_tps_met"]
    assert len(result["runs"]) == 3
