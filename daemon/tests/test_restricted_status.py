import pytest

from vision_daemon.fast_router import summarize_fast_result
from vision_daemon.tools import system


@pytest.mark.parametrize("denial", [PermissionError, system.psutil.AccessDenied])
def test_restricted_network_is_not_reported_as_offline(monkeypatch, denial):
    def denied():
        raise denial()

    monkeypatch.setattr(system.psutil, "net_if_addrs", denied)
    with monkeypatch.context() as patch:
        patch.setattr(system.shutil, "which", lambda _: pytest.fail("unexpected fallback"))
        result = system._network_status({}, None)
    assert result["status"] == "restricted"
    assert result["interfaces"] is None
    summary = summarize_fast_result("network_status", {}, result)
    assert "cannot read network interfaces" in summary


def test_empty_interfaces_are_distinct_from_restricted(monkeypatch):
    monkeypatch.setattr(system.psutil, "net_if_addrs", lambda: {})
    monkeypatch.setattr(system.shutil, "which", lambda _: None)
    result = system._network_status({}, None)
    assert result == {"ok": True, "interfaces": {}}
    assert summarize_fast_result("network_status", {}, result) == "No non-loopback IP addresses found."
