"""The stability test: where on the path Mac → router → internet a connection is failing.

About once a second, for the time asked: a ping to the default gateway (the router) and to two internet addresses,
each a `ping` process that keeps running and says each reply or timeout on its own line; a DNS query straight to the
resolver the Mac uses (not its cache, so each one goes out); and the Wi-Fi's signal, noise and transmit rate
(CoreWLAN, which shows those without Location Services). `measure` gives each of those as an event as it comes, for
the page to draw live; `summarize` and `verdict` turn them into numbers and a plain answer of where the problem is."""

import asyncio
import contextlib
import os
import random
import re
import socket
import statistics
import struct
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

INTERNET_TARGETS = ("1.1.1.1", "8.8.8.8")
DEFAULT_SECONDS = 30
MAX_SECONDS = 300
_PING = "/sbin/ping"
_ROUTE = "/sbin/route"
_SCUTIL = "/usr/sbin/scutil"
_DNS_NAMES = ("apple.com", "google.com", "cloudflare.com", "wikipedia.org")
_DNS_TIMEOUT = 2.0
_REPLY = re.compile(r"icmp_seq=(\d+) .*time=([\d.]+) ms")
_TIMEOUT = re.compile(r"Request timeout for icmp_seq (\d+)")

# Past these, a part of the path is a problem. Loss in percent, times in ms.
GATEWAY_LOSS = 2.0
GATEWAY_P95 = 50.0
GATEWAY_JITTER = 20.0
INTERNET_LOSS = 2.0
INTERNET_P95 = 150.0
INTERNET_JITTER = 30.0
DNS_FAILURES = 5.0
DNS_AVG = 300.0
WEAK_RSSI = -75
# A sample this far under the run's median signal, or the link gone, is a drop.
DROP_DB = 10


def clamp(seconds: int | float) -> int:
    return max(5, min(MAX_SECONDS, int(seconds or DEFAULT_SECONDS)))


async def _output(*command: str) -> str:
    process = await asyncio.create_subprocess_exec(
        *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
    )
    output, _ = await process.communicate()
    return output.decode(errors="replace")


async def gateway() -> str | None:
    """The default route's gateway: the router, on a home network."""
    for line in (await _output(_ROUTE, "-n", "get", "default")).splitlines():
        if line.strip().startswith("gateway:"):
            return line.split(":", 1)[1].strip() or None
    return None


async def nameserver() -> str | None:
    """The first DNS server the Mac uses."""
    for line in (await _output(_SCUTIL, "--dns")).splitlines():
        if line.strip().startswith("nameserver["):
            return line.split(":", 1)[1].strip()
    with contextlib.suppress(OSError):
        for line in open("/etc/resolv.conf").read().splitlines():  # noqa: SIM115
            if line.startswith("nameserver"):
                return line.split()[1]
    return None


def _dns_query(server: str, name: str) -> float | None:
    """One A query sent straight to `server`: how long its answer took, in ms, or None for no answer or an error
    answer (SERVFAIL, REFUSED)."""
    ident = random.randrange(65536)
    question = b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\0"
    packet = struct.pack(">HHHHHH", ident, 0x0100, 1, 0, 0, 0) + question + struct.pack(">HH", 1, 1)
    family = socket.AF_INET6 if ":" in server else socket.AF_INET
    with socket.socket(family, socket.SOCK_DGRAM) as sock:
        sock.settimeout(_DNS_TIMEOUT)
        start = time.perf_counter()
        try:
            sock.sendto(packet, (server.split("%")[0], 53))
            while True:
                answer, _ = sock.recvfrom(4096)
                if len(answer) >= 4 and struct.unpack(">H", answer[:2])[0] == ident:
                    break
        except OSError:
            return None
        rcode = answer[3] & 0x0F
        return (time.perf_counter() - start) * 1000 if rcode in (0, 3) else None


def wifi_sample() -> dict:
    """The Wi-Fi link now: signal and noise in dBm, transmit rate in Mbps; {} without Wi-Fi."""
    try:
        import CoreWLAN  # macOS only (pyobjc)
    except ImportError:
        return {}
    interface = CoreWLAN.CWWiFiClient.sharedWiFiClient().interface()
    if interface is None or not interface.powerOn():
        return {}
    rssi = interface.rssiValue()
    if not rssi:
        return {"connected": False}
    return {
        "connected": True,
        "rssi": rssi,
        "noise": interface.noiseMeasurement(),
        "tx_rate": interface.transmitRate(),
    }


async def _pinger(name: str, address: str, seconds: int, started: float, queue: asyncio.Queue) -> None:
    """Pings `address` once a second, putting {"type": "ping", "target": name, "ms": ms or None} on the queue
    for each reply or timeout."""
    process = await asyncio.create_subprocess_exec(
        _PING, "-n", "-i", "1", "-W", "1000", "-c", str(seconds), address,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )  # fmt: skip
    try:
        assert process.stdout
        async for raw in process.stdout:
            line = raw.decode(errors="replace")
            if reply := _REPLY.search(line):
                ms: float | None = float(reply.group(2))
            elif _TIMEOUT.search(line):
                ms = None
            else:
                continue
            t = round(time.monotonic() - started, 2)
            await queue.put({"type": "ping", "target": name, "address": address, "ms": ms, "t": t})
    finally:
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            await process.wait()


async def _sampler(server: str | None, seconds: int, started: float, queue: asyncio.Queue) -> None:
    """Each second, the Wi-Fi link and a DNS query."""
    names = list(_DNS_NAMES)
    for i in range(seconds):
        await asyncio.sleep(max(0.0, started + i + 0.5 - time.monotonic()))
        wifi, dns = await asyncio.gather(
            asyncio.to_thread(wifi_sample),
            asyncio.to_thread(_dns_query, server, names[i % len(names)]) if server else asyncio.sleep(0, None),
        )
        t = round(time.monotonic() - started, 2)
        await queue.put({"type": "sample", "t": t, "wifi": wifi, "dns_ms": dns, "dns": server is not None})


async def measure(seconds: int, stop: asyncio.Event | None = None) -> AsyncIterator[dict]:
    """The test's events as they come: first {"type": "start"}, then pings and samples, ending when the time is up or
    `stop` is set."""
    seconds = clamp(seconds)
    stop = stop or asyncio.Event()
    router, server = await asyncio.gather(gateway(), nameserver())
    targets = ([("gateway", router)] if router else []) + [(a, a) for a in INTERNET_TARGETS]
    started = time.monotonic()
    yield {
        "type": "start",
        "seconds": seconds,
        "gateway": router,
        "targets": [name for name, _ in targets],
        "nameserver": server,
    }
    queue: asyncio.Queue = asyncio.Queue()
    tasks = [asyncio.create_task(_pinger(n, a, seconds, started, queue)) for n, a in targets]
    tasks.append(asyncio.create_task(_sampler(server, seconds, started, queue)))
    stopping = asyncio.create_task(stop.wait())
    try:
        while True:
            if stop.is_set():
                break
            if all(t.done() for t in tasks) and queue.empty():
                break
            getting = asyncio.create_task(queue.get())
            done, _ = await asyncio.wait({getting, stopping}, timeout=1.5, return_when=asyncio.FIRST_COMPLETED)
            if getting in done:
                yield getting.result()
            else:
                getting.cancel()
            # A pinger that ended early (no route) still lets the others finish.
            if time.monotonic() - started > seconds + 3:
                break
    finally:
        stopping.cancel()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


# The numbers, and where the problem is.


@dataclass
class Latency:
    sent: int = 0
    replies: list[float] = field(default_factory=list)

    @property
    def loss(self) -> float:
        return 100.0 * (self.sent - len(self.replies)) / self.sent if self.sent else 0.0

    def stats(self) -> dict:
        if not self.replies:
            return {"sent": self.sent, "received": 0, "loss_pct": round(self.loss, 1)}
        ordered = sorted(self.replies)
        p95 = ordered[min(len(ordered) - 1, round(0.95 * (len(ordered) - 1)))]
        jitter = (
            statistics.fmean(abs(a - b) for a, b in zip(self.replies, self.replies[1:], strict=False))
            if len(self.replies) > 1
            else 0.0
        )
        return {
            "sent": self.sent,
            "received": len(self.replies),
            "loss_pct": round(self.loss, 1),
            "min_ms": round(ordered[0], 1),
            "avg_ms": round(statistics.fmean(ordered), 1),
            "max_ms": round(ordered[-1], 1),
            "p95_ms": round(p95, 1),
            "jitter_ms": round(jitter, 1),
        }


def summarize(events: list[dict]) -> dict:
    """The run's numbers from its events: each target's latency, DNS, and the Wi-Fi link."""
    start = next((e for e in events if e["type"] == "start"), {})
    targets: dict[str, Latency] = {name: Latency() for name in start.get("targets", [])}
    dns_times: list[float] = []
    dns_failures = 0
    wifi: list[dict] = []
    for event in events:
        if event["type"] == "ping":
            latency = targets.setdefault(event["target"], Latency())
            latency.sent += 1
            if event["ms"] is not None:
                latency.replies.append(event["ms"])
        elif event["type"] == "sample":
            if event.get("dns"):
                if event["dns_ms"] is None:
                    dns_failures += 1
                else:
                    dns_times.append(event["dns_ms"])
            if event.get("wifi"):
                wifi.append(event["wifi"])
    queries = len(dns_times) + dns_failures
    dns = {
        "server": start.get("nameserver"),
        "queries": queries,
        "failures": dns_failures,
        "failure_pct": round(100.0 * dns_failures / queries, 1) if queries else 0.0,
    }
    if dns_times:
        dns |= {"avg_ms": round(statistics.fmean(dns_times), 1), "max_ms": round(max(dns_times), 1)}
    return {
        "seconds": start.get("seconds"),
        "gateway": start.get("gateway"),
        "targets": {name: latency.stats() for name, latency in targets.items()},
        "dns": dns,
        "wifi": _wifi_stats(wifi),
    }


def _wifi_stats(samples: list[dict]) -> dict:
    if not samples:
        return {}
    linked = [s for s in samples if s.get("connected")]
    found: dict = {"samples": len(samples), "disconnected": len(samples) - len(linked)}
    if linked:
        rssi = [s["rssi"] for s in linked]
        median = statistics.median(rssi)
        found |= {
            "rssi_avg": round(statistics.fmean(rssi)),
            "rssi_min": min(rssi),
            "rssi_max": max(rssi),
            "noise_avg": round(statistics.fmean(s["noise"] for s in linked)),
            "tx_min": min(s["tx_rate"] for s in linked),
            "tx_max": max(s["tx_rate"] for s in linked),
        }
        found["drops"] = found["disconnected"] + sum(1 for r in rssi if r <= median - DROP_DB)
    else:
        found["drops"] = found["disconnected"]
    return found


def _internet(summary: dict) -> list[dict]:
    return [s for name, s in summary["targets"].items() if name != "gateway"]


def verdict(summary: dict) -> dict:
    """Where the problem is: {"code": wifi | isp | dns | ok | no_gateway_answer | offline, "reasons": [{"code", ...}]}.
    The Wi-Fi/router side first, since the rest of the path goes through it."""
    router = summary["targets"].get("gateway")
    internet = _internet(summary)
    wifi = summary.get("wifi") or {}
    dns = summary["dns"]
    reasons: list[dict] = []

    def judge(stats: dict, side: str, loss: float, p95: float, jitter: float) -> None:
        if stats["loss_pct"] > loss:
            reasons.append({"code": f"{side}_loss", "value": stats["loss_pct"]})
        if stats.get("p95_ms", 0) > p95:
            reasons.append({"code": f"{side}_latency", "value": stats["p95_ms"]})
        if stats.get("jitter_ms", 0) > jitter:
            reasons.append({"code": f"{side}_jitter", "value": stats["jitter_ms"]})

    if not any(s["sent"] for s in summary["targets"].values()):
        return {"code": "too_short", "reasons": []}
    internet_down = bool(internet) and all(s["received"] == 0 for s in internet)
    if internet_down and (router is None or router["received"] == 0):
        return {"code": "offline", "reasons": [{"code": "nothing_answers" if router else "no_route"}]}

    if router and router["received"]:
        judge(router, "gateway", GATEWAY_LOSS, GATEWAY_P95, GATEWAY_JITTER)
    if wifi.get("drops"):
        reasons.append({"code": "signal_drops", "value": wifi["drops"]})
    wifi_side = bool(reasons)
    if wifi_side:
        if wifi.get("rssi_avg") is not None and wifi["rssi_avg"] < WEAK_RSSI:
            reasons.append({"code": "weak_signal", "value": wifi["rssi_avg"]})
        return {"code": "wifi", "reasons": reasons}

    # The better of the internet targets: one far address having a bad day isn't the connection's problem.
    if internet:
        best = min(internet, key=lambda s: (s["loss_pct"], s.get("p95_ms", 1e9)))
        judge(best, "internet", INTERNET_LOSS, INTERNET_P95, INTERNET_JITTER)
    if reasons:
        return {"code": "isp", "reasons": reasons}

    if dns["queries"] and (dns["failure_pct"] > DNS_FAILURES or dns.get("avg_ms", 0) > DNS_AVG):
        if dns["failure_pct"] > DNS_FAILURES:
            reasons.append({"code": "dns_failures", "value": dns["failure_pct"]})
        if dns.get("avg_ms", 0) > DNS_AVG:
            reasons.append({"code": "dns_slow", "value": dns["avg_ms"]})
        return {"code": "dns", "reasons": reasons}

    if router is not None and router["received"] == 0:
        # Some routers don't answer pings: the internet is fine, so the router can't be judged.
        return {"code": "no_gateway_answer", "reasons": []}
    return {"code": "ok", "reasons": []}


_REASONS = {
    "gateway_loss": "{value}% of pings to the router were lost",
    "gateway_latency": "the router took up to {value} ms to answer (95th percentile)",
    "gateway_jitter": "the router's answer time varied by {value} ms on average (jitter)",
    "signal_drops": "the Wi-Fi signal dropped {value} times",
    "weak_signal": "the signal is weak ({value} dBm on average)",
    "internet_loss": "{value}% of pings to the internet were lost while the router answered them all",
    "internet_latency": "the internet took up to {value} ms to answer (95th percentile) while the router was quick",
    "internet_jitter": "the internet's answer time varied by {value} ms on average (jitter)",
    "dns_failures": "{value}% of DNS lookups failed",
    "dns_slow": "DNS lookups took {value} ms on average",
    "no_route": "the Mac has no default route: it isn't connected to a network",
    "nothing_answers": "neither the router nor the internet answered",
}
_VERDICTS = {
    "wifi": "The problem is on the Wi-Fi/router side (between the Mac and the router)",
    "isp": "The problem is on the internet/ISP side: the Mac reaches the router fine, but beyond it doesn't",
    "dns": "The connection is fine but DNS (name lookups) is failing or slow",
    "ok": "All fine: the Wi-Fi, the router, the internet and DNS were stable",
    "no_gateway_answer": "The internet and DNS were stable; the router doesn't answer pings, so it couldn't be timed",
    "offline": "No connection",
    "too_short": "The test stopped before any ping was answered or timed out",
}


def describe(summary: dict, found: dict) -> str:
    """The verdict and numbers in plain words, for the assistant."""
    lines = [_VERDICTS[found["code"]] + "."]
    if found["reasons"]:
        lines.append(
            "Why: " + "; ".join(_REASONS[r["code"]].format(value=r.get("value")) for r in found["reasons"]) + "."
        )
    lines.append(f"Over {summary['seconds']} s:")
    for name, stats in summary["targets"].items():
        label = f"router ({summary['gateway']})" if name == "gateway" else name
        if stats["received"]:
            lines.append(
                f"- {label}: {stats['received']}/{stats['sent']} answered ({stats['loss_pct']}% loss), "
                f"{stats['min_ms']}/{stats['avg_ms']}/{stats['max_ms']} ms min/avg/max, p95 {stats['p95_ms']} ms, "
                f"jitter {stats['jitter_ms']} ms"
            )
        else:
            lines.append(f"- {label}: no answers to {stats['sent']} pings")
    dns = summary["dns"]
    if dns["queries"]:
        timing = f", {dns['avg_ms']} ms avg, {dns['max_ms']} ms max" if "avg_ms" in dns else ""
        lines.append(f"- DNS ({dns['server']}): {dns['failures']}/{dns['queries']} failed{timing}")
    wifi = summary.get("wifi") or {}
    if wifi.get("rssi_avg") is not None:
        lines.append(
            f"- Wi-Fi: signal {wifi['rssi_avg']} dBm avg ({wifi['rssi_min']} to {wifi['rssi_max']}), noise "
            f"{wifi['noise_avg']} dBm, transmit rate {wifi['tx_min']:g} to {wifi['tx_max']:g} Mbps, "
            f"{wifi['drops']} drops"
        )
    elif wifi:
        lines.append(f"- Wi-Fi: not connected in {wifi['disconnected']} of {wifi['samples']} samples")
    return "\n".join(lines)


def available() -> bool:
    return os.path.exists(_PING)
