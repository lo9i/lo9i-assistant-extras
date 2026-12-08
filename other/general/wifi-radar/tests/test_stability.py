import json

import httpx
import pytest

from lo9i_wifi_radar import stability
from lo9i_wifi_radar.web.app import StabilityRuns, create_app


def _events(router, internet, dns=None, rssi=None, gateway="192.168.1.1"):
    """A run's events: `router` and `internet` are each a list of ms or None (lost), one per second."""
    targets = (["gateway"] if router is not None else []) + list(stability.INTERNET_TARGETS)
    events = [{"type": "start", "seconds": 10, "gateway": gateway, "targets": targets, "nameserver": "192.168.1.1"}]
    for name, times in [("gateway", router or []), *((t, internet) for t in stability.INTERNET_TARGETS)]:
        events += [{"type": "ping", "target": name, "ms": ms, "t": i} for i, ms in enumerate(times)]
    for i, ms in enumerate(dns or [20] * 10):
        wifi = {"connected": True, "rssi": (rssi or [-50] * 10)[i], "noise": -95, "tx_rate": 400}
        events.append({"type": "sample", "t": i, "dns": True, "dns_ms": ms, "wifi": wifi})
    return events


def _verdict(*args, **kwargs):
    return stability.verdict(stability.summarize(_events(*args, **kwargs)))


@pytest.mark.parametrize(
    ("router", "internet", "dns", "rssi", "code", "level", "reason"),
    [
        ([3] * 10, [12] * 10, None, None, "ok", "ok", None),
        # One spike in 20 replies: stable, the spike noted.
        ([3] * 9 + [120] + [3] * 10, [12] * 20, [20] * 20, [-50] * 20, "ok", "ok", "gateway_spikes"),
        # No loss, a few spikes of 80-140 ms: mild, still placed between the Mac and the router.
        ([3, 90, 4, 120, 3, 5, 80] + [3] * 13, [12] * 20, [20] * 20, [-50] * 20, "wifi", "mild", "gateway_spikes"),
        # A single lost ping is negligible.
        ([3, None] + [3] * 18, [12, None] + [12] * 18, [20] * 20, [-50] * 20, "wifi", "mild", "gateway_loss"),
        # The router loses pings: everything beyond it does too, but the problem is the Wi-Fi/router side.
        (
            [3, None, 3, None, 3, 3, 3, 3, 3, 3],
            [12, None, 12, None] + [12] * 6,
            None,
            None,
            "wifi",
            "problem",
            "gateway_loss",
        ),
        # Spikes in most of the replies, or slow all along: a problem.
        ([3, 90, 120, 100, 3, 80, 90, 3, 4, 100], [12] * 10, None, None, "wifi", "problem", "gateway_spikes"),
        ([150] * 10, [160] * 10, None, None, "wifi", "problem", "gateway_slow"),
        ([3] * 10, [12] * 10, None, [-50] * 5 + [-70] + [-50] * 4, "wifi", "mild", "signal_drops"),
        # The router answers well, the internet doesn't: the ISP's side.
        ([3] * 10, [12, None, None, 12, 12, None, 12, 12, 12, 12], None, None, "isp", "problem", "internet_loss"),
        ([3] * 10, [12, 300, 12, 12, 400, 12, 12, 12, 12, 12], None, None, "isp", "mild", "internet_spikes"),
        ([3] * 10, [12] * 10, [20, None, None, 20, 20, 20, 20, 20, 20, 20], None, "dns", "problem", "dns_failures"),
        ([3] * 10, [12] * 10, [400] * 10, None, "dns", "mild", "dns_slow"),
        ([3] * 10, [12] * 10, [1200] * 10, None, "dns", "problem", "dns_slow"),
        # A router that never answers pings, with the internet fine, can't be judged.
        ([None] * 10, [12] * 10, None, None, "no_gateway_answer", "ok", None),
        ([None] * 10, [None] * 10, None, None, "offline", "problem", "nothing_answers"),
    ],
)
def test_the_verdict_places_and_grades_the_problem(router, internet, dns, rssi, code, level, reason):
    found = _verdict(router, internet, dns, rssi)
    assert (found["code"], found["level"]) == (code, level)
    if reason:
        assert reason in [r["code"] for r in found["reasons"]]
    text = stability.describe(stability.summarize(_events(router, internet, dns, rssi)), found)
    assert ("problem" in text.split(".")[0].lower()) == (level == "problem" and code in ("wifi", "isp"))


def test_latency_numbers():
    stats = stability.summarize(_events([2, 4, 6, None], [10] * 4, dns=[20] * 4, rssi=[-50] * 4))["targets"]["gateway"]
    assert stats == {
        "sent": 4, "received": 3, "loss_pct": 25.0, "min_ms": 2, "avg_ms": 4, "median_ms": 4, "max_ms": 6, "p95_ms": 6,
        "jitter_ms": 2, "spikes": 0,
    }  # fmt: skip


async def test_the_page_streams_a_run_and_its_verdict():
    async def measure(seconds, stop):
        for event in _events([3] * 3, [12] * 3, dns=[20] * 3, rssi=[-50] * 3):
            yield event

    app = create_app(runs=StabilityRuns(measure))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://page") as client:
        assert (await client.post("/api/stability", data={"seconds": "5"})).status_code == 400
        assert (await client.post("/api/stability", json={"seconds": 5})).status_code == 200
        text = (await client.get("/api/stability/events")).text
    events = [json.loads(line[6:]) for line in text.splitlines() if line.startswith('data: {"type"')]
    assert events[0]["type"] == "start" and events[-1]["type"] == "result"
    assert events[-1]["verdict"]["code"] == "ok"
