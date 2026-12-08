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

# How bad each part of the path is, all in one place. A verdict has a level: ok (stable; a spike now and then is
# normal on Wi-Fi), mild (spikes or jitter worth knowing about, no real loss) or problem (real loss, frequent spikes
# or drops, or slow all along). Loss in percent, times in ms, shares of a run's replies or samples.
OK, MILD, PROBLEM = 0, 1, 2
LEVELS = ("ok", "mild", "problem")
# Loss is a problem past this share, and with at least LOSS_MIN_LOST pings lost; any less is mild.
LOSS_PROBLEM_PCT = 2.0
LOSS_MIN_LOST = 2
# A reply slower than this is a spike: the router answers over Wi-Fi in a few ms, the internet in tens.
GATEWAY_SPIKE_MS = 50.0
INTERNET_SPIKE_MS = 150.0
# Spikes in up to this share of the replies are ok (noted); more is mild; past SPIKES_PROBLEM_SHARE, a problem.
SPIKES_OK_SHARE = 0.05
SPIKES_PROBLEM_SHARE = 0.25
# A median past these is slow all along: a problem.
GATEWAY_SLOW_MS = 100.0
INTERNET_SLOW_MS = 250.0
# Jitter (average change between replies) past these is mild.
GATEWAY_JITTER = 20.0
INTERNET_JITTER = 30.0
# DNS: failures past this share (and at least 2) or an average past DNS_SLOW_MS are a problem; one failure, or an
# average past DNS_MILD_MS, mild.
DNS_FAILURES = 5.0
DNS_MILD_MS = 300.0
DNS_SLOW_MS = 1000.0
# A signal sample this far under the run's median is a dip; dips in up to DIPS_OK_SHARE of the samples are ok, more
# mild, past DIPS_PROBLEM_SHARE (or the link gone at all) a problem.
DROP_DB = 10
DIPS_OK_SHARE = 0.05
DIPS_PROBLEM_SHARE = 0.15
WEAK_RSSI = -75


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

    def stats(self, spike_ms: float) -> dict:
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
            "median_ms": round(statistics.median(ordered), 1),
            "max_ms": round(ordered[-1], 1),
            "p95_ms": round(p95, 1),
            "jitter_ms": round(jitter, 1),
            "spikes": sum(1 for r in self.replies if r > spike_ms),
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
        "targets": {
            name: latency.stats(GATEWAY_SPIKE_MS if name == "gateway" else INTERNET_SPIKE_MS)
            for name, latency in targets.items()
        },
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


def _judge(stats: dict, side: str) -> tuple[int, list[dict]]:
    """How bad one target's pings were, and why: (level, reasons), each reason with its own level."""
    gateway = side == "gateway"
    spike_ms, slow_ms, jitter_ms = (
        (GATEWAY_SPIKE_MS, GATEWAY_SLOW_MS, GATEWAY_JITTER)
        if gateway
        else (INTERNET_SPIKE_MS, INTERNET_SLOW_MS, INTERNET_JITTER)
    )
    reasons: list[dict] = []
    lost = stats["sent"] - stats["received"]
    if lost:
        bad = lost >= LOSS_MIN_LOST and stats["loss_pct"] > LOSS_PROBLEM_PCT
        reasons.append({"code": f"{side}_loss", "value": stats["loss_pct"], "level": PROBLEM if bad else MILD})
    if stats["received"]:
        if stats["median_ms"] > slow_ms:
            reasons.append({"code": f"{side}_slow", "value": stats["median_ms"], "level": PROBLEM})
        spikes = stats["spikes"]
        if spikes:
            share = spikes / stats["received"]
            level = PROBLEM if share > SPIKES_PROBLEM_SHARE else MILD if share > SPIKES_OK_SHARE else OK
            reasons.append(
                {"code": f"{side}_spikes", "value": spikes, "max": stats["max_ms"], "over": spike_ms, "level": level}
            )
        if stats["jitter_ms"] > jitter_ms:
            reasons.append({"code": f"{side}_jitter", "value": stats["jitter_ms"], "level": MILD})
    return max((r["level"] for r in reasons), default=OK), reasons


def _judge_signal(wifi: dict) -> tuple[int, list[dict]]:
    if not wifi.get("samples"):
        return OK, []
    dips = wifi["drops"] - wifi["disconnected"]
    share = dips / wifi["samples"]
    level = PROBLEM if wifi["disconnected"] or share > DIPS_PROBLEM_SHARE else MILD if share > DIPS_OK_SHARE else OK
    return (level, [{"code": "signal_drops", "value": wifi["drops"], "level": level}]) if wifi["drops"] else (OK, [])


def _judge_dns(dns: dict) -> tuple[int, list[dict]]:
    reasons: list[dict] = []
    if not dns["queries"]:
        return OK, reasons
    if dns["failures"]:
        bad = dns["failures"] >= 2 and dns["failure_pct"] > DNS_FAILURES
        reasons.append({"code": "dns_failures", "value": dns["failure_pct"], "level": PROBLEM if bad else MILD})
    avg = dns.get("avg_ms", 0)
    if avg > DNS_MILD_MS:
        reasons.append({"code": "dns_slow", "value": avg, "level": PROBLEM if avg > DNS_SLOW_MS else MILD})
    return max((r["level"] for r in reasons), default=OK), reasons


def verdict(summary: dict) -> dict:
    """Where the trouble is and how bad: {"code": wifi | isp | dns | ok | no_gateway_answer | offline | too_short,
    "level": ok | mild | problem, "reasons": [{"code", "value", "level", ...}]}. The Wi-Fi/router side first, since the
    rest of the path goes through it: a problem there is the answer, whatever beyond it looks like."""
    router = summary["targets"].get("gateway")
    internet = _internet(summary)
    wifi = summary.get("wifi") or {}

    def done(code: str, level: int, reasons: list[dict]) -> dict:
        reasons = sorted(reasons, key=lambda r: -r.get("level", 0))
        return {"code": code, "level": LEVELS[level], "reasons": [r | {"level": LEVELS[r["level"]]} for r in reasons]}

    if not any(s["sent"] for s in summary["targets"].values()):
        return done("too_short", OK, [])
    internet_down = bool(internet) and all(s["received"] == 0 for s in internet)
    if internet_down and (router is None or router["received"] == 0):
        return done("offline", PROBLEM, [{"code": "nothing_answers" if router else "no_route", "level": PROBLEM}])

    pinged, gateway_reasons = _judge(router, "gateway") if router and router["received"] else (OK, [])
    signal, signal_reasons = _judge_signal(wifi)
    wifi_level, wifi_reasons = max(pinged, signal), gateway_reasons + signal_reasons
    if wifi_level > OK and wifi.get("rssi_avg") is not None and wifi["rssi_avg"] < WEAK_RSSI:
        wifi_reasons.append({"code": "weak_signal", "value": wifi["rssi_avg"], "level": OK})
    # The better of the internet targets: one far address having a bad day isn't the connection's problem.
    isp_level, isp_reasons = OK, []
    if internet:
        best = min(internet, key=lambda s: (s["loss_pct"], s.get("spikes", 0), s.get("p95_ms", 1e9)))
        isp_level, isp_reasons = _judge(best, "internet")
    dns_level, dns_reasons = _judge_dns(summary["dns"])

    # The worst side; on a tie, the nearer one (what's beyond the router goes through it).
    sides = [("wifi", wifi_level, wifi_reasons), ("isp", isp_level, isp_reasons), ("dns", dns_level, dns_reasons)]
    code, level, reasons = max(sides, key=lambda side: side[1])
    if level > OK:
        return done(code, level, [r for r in reasons if r["level"] or r["code"] == "weak_signal"])
    # Stable: what was noted (a spike or dip now and then) goes along.
    notes = [r for _, _, side in sides for r in side]
    if router is not None and router["received"] == 0:
        # Some routers don't answer pings: the internet is fine, so the router can't be judged.
        return done("no_gateway_answer", OK, notes)
    return done("ok", OK, notes)


_REASONS = {
    "gateway_loss": "{value}% of pings to the router were lost",
    "gateway_slow": "the router took {value} ms to answer (median), slow all along",
    "gateway_spikes": "latency spikes over {over:g} ms from the router: {value} (up to {max} ms)",
    "gateway_jitter": "the router's answer time varied by {value} ms on average (jitter)",
    "signal_drops": "the Wi-Fi signal dropped {value} times",
    "weak_signal": "the signal is weak ({value} dBm on average)",
    "internet_loss": "{value}% of pings to the internet were lost while the router answered",
    "internet_slow": "the internet took {value} ms to answer (median), slow all along, while the router was quick",
    "internet_spikes": "latency spikes over {over:g} ms from the internet: {value} (up to {max} ms)",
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
    "wifi_mild": "Some latency spikes on the Wi-Fi (mild), between the Mac and the router; the connection works",
    "isp_mild": "Some latency spikes on the internet side (mild), beyond the router; the connection works",
    "dns_mild": "DNS (name lookups) was somewhat slow or missed a lookup (mild); the connection works",
    "ok": "Stable connection: the Wi-Fi, the router, the internet and DNS answered well",
    "no_gateway_answer": "The internet and DNS were stable; the router doesn't answer pings, so it couldn't be timed",
    "offline": "No connection",
    "too_short": "The test stopped before any ping was answered or timed out",
}


def describe(summary: dict, found: dict) -> str:
    """The verdict and numbers in plain words, for the assistant."""
    mild = found["level"] == "mild" and found["code"] in ("wifi", "isp", "dns")
    lines = [_VERDICTS[found["code"] + ("_mild" if mild else "")] + f". (Level: {found['level']}.)"]
    if found["reasons"]:
        words = "; ".join(_REASONS[r["code"]].format(**r) for r in found["reasons"])
        lines.append(("Noted, normal on Wi-Fi now and then: " if found["level"] == "ok" else "Why: ") + words + ".")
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
