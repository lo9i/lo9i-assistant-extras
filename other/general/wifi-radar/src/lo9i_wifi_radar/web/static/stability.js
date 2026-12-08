// The stability test on the Wi-Fi page: starts one (web/app.py's /api/stability), follows its events live as
// Server-Sent Events, which lo9i passes through as they come, and draws them: each second's ping times to the router
// and the internet, losses, DNS and the Wi-Fi signal, then the verdict. Scans pause while it runs (app.js). A page
// opened during a run, or after one, picks it up from the start: the server replays its events.
(() => {
  const { language, el, svg, bone, number, showTip, hideTip, say, post } = window.radar;
  const DURATIONS = [15, 30, 60, 120];
  const DEFAULT = 30;
  // Each target keeps its color: the router first, the internet addresses after it (app.css's series).
  const COLORS = { gateway: "var(--series-1)", "1.1.1.1": "var(--series-2)", "8.8.8.8": "var(--series-3)" };
  const SIGNAL_COLOR = "var(--series-4)";

  const TEXT = {
    en: {
      title: "Stability test",
      start: "Start",
      stop: "Stop",
      stopping: "Stopping…",
      idle: "Pings the router and the internet, times DNS and reads the signal, once a second.",
      progress: (s, total) => `${s} of ${total} s · scans paused`,
      seconds: (s) => (s < 60 ? `${s} s` : `${s / 60} min`),
      router: "Router",
      internet: "Internet",
      dns: "DNS",
      signal: "Signal",
      lost: (lost, sent) => `${lost}/${sent} lost`,
      failed: (failed, n) => `${failed}/${n} failed`,
      ms: (v) => `${number(v)} ms`,
      timeout: "no answer",
      second: (s) => `Second ${s}`,
      signalLabel: "Wi-Fi signal, dBm",
      latencyLabel: "Answer time, ms",
      lastRun: (time) => `Last run ${time}`,
      failedRun: "The test failed:",
      normal: "now and then, normal on Wi-Fi",
      verdicts: {
        ok: "Stable connection: the Wi-Fi, the router, the internet and DNS answered well.",
        wifi_mild: "Some latency spikes on the Wi-Fi (mild), between the Mac and the router. The connection works.",
        isp_mild: "Some latency spikes on the internet side (mild), beyond the router. The connection works.",
        dns_mild: "DNS (name lookups) was somewhat slow or missed a lookup (mild). The connection works.",
        wifi: "The problem is on the Wi-Fi/router side, between the Mac and the router.",
        isp: "The problem is on the internet/ISP side: the router answers well, but beyond it doesn't.",
        dns: "The connection is fine, but DNS (name lookups) is failing or slow.",
        no_gateway_answer: "The internet and DNS were stable; the router doesn't answer pings, so it couldn't be timed.",
        offline: "No connection.",
        too_short: "The test stopped before there was anything to measure.",
      },
      reasons: {
        gateway_loss: (v) => `${number(v)}% of pings to the router were lost`,
        gateway_slow: (v) => `the router took ${number(v)} ms to answer (median), slow all along`,
        gateway_spikes: (v, r) => `${v} ${v === 1 ? "spike" : "spikes"} from the router over ${number(r.over)} ms (up to ${number(r.max)} ms)`,
        gateway_jitter: (v) => `the router's answer time varied by ${number(v)} ms (jitter)`,
        signal_drops: (v) => `the Wi-Fi signal dropped ${v} times`,
        weak_signal: (v) => `the signal is weak (${v} dBm on average)`,
        internet_loss: (v) => `${number(v)}% of pings to the internet were lost`,
        internet_slow: (v) => `the internet took ${number(v)} ms to answer (median), slow all along`,
        internet_spikes: (v, r) => `${v} ${v === 1 ? "spike" : "spikes"} from the internet over ${number(r.over)} ms (up to ${number(r.max)} ms)`,
        internet_jitter: (v) => `the internet's answer time varied by ${number(v)} ms (jitter)`,
        dns_failures: (v) => `${number(v)}% of DNS lookups failed`,
        dns_slow: (v) => `DNS lookups took ${number(v)} ms on average`,
        no_route: () => "the Mac has no default route: it isn't connected",
        nothing_answers: () => "neither the router nor the internet answered",
      },
    },
    es: {
      title: "Prueba de estabilidad",
      start: "Iniciar",
      stop: "Detener",
      stopping: "Deteniendo…",
      idle: "Hace ping al router y a internet, mide el DNS y lee la señal, una vez por segundo.",
      progress: (s, total) => `${s} de ${total} s · escaneos en pausa`,
      seconds: (s) => (s < 60 ? `${s} s` : `${s / 60} min`),
      router: "Router",
      internet: "Internet",
      dns: "DNS",
      signal: "Señal",
      lost: (lost, sent) => `${lost}/${sent} perdidos`,
      failed: (failed, n) => `${failed}/${n} fallidas`,
      ms: (v) => `${number(v)} ms`,
      timeout: "sin respuesta",
      second: (s) => `Segundo ${s}`,
      signalLabel: "Señal Wi-Fi, dBm",
      latencyLabel: "Tiempo de respuesta, ms",
      lastRun: (time) => `Última prueba ${time}`,
      failedRun: "La prueba falló:",
      normal: "algo aislado, normal en Wi-Fi",
      verdicts: {
        ok: "Conexión estable: el Wi-Fi, el router, internet y el DNS respondieron bien.",
        wifi_mild: "Algunos picos de latencia en el Wi-Fi (leve), entre la Mac y el router. La conexión funciona.",
        isp_mild: "Algunos picos de latencia del lado de internet (leve), más allá del router. La conexión funciona.",
        dns_mild: "El DNS (la resolución de nombres) estuvo algo lento o falló alguna consulta (leve). La conexión funciona.",
        wifi: "El problema está del lado del Wi-Fi/router, entre la Mac y el router.",
        isp: "El problema está del lado de internet/el proveedor: el router responde bien, pero más allá no.",
        dns: "La conexión está bien, pero el DNS (la resolución de nombres) falla o es lento.",
        no_gateway_answer: "Internet y el DNS estuvieron estables; el router no responde pings, así que no se pudo medir.",
        offline: "Sin conexión.",
        too_short: "La prueba se detuvo antes de tener algo que medir.",
      },
      reasons: {
        gateway_loss: (v) => `se perdió el ${number(v)}% de los pings al router`,
        gateway_slow: (v) => `el router tardó ${number(v)} ms en responder (mediana), lento todo el tiempo`,
        gateway_spikes: (v, r) => `${v} ${v === 1 ? "pico" : "picos"} del router por encima de ${number(r.over)} ms (hasta ${number(r.max)} ms)`,
        gateway_jitter: (v) => `el tiempo de respuesta del router varió ${number(v)} ms (jitter)`,
        signal_drops: (v) => `la señal Wi-Fi cayó ${v} veces`,
        weak_signal: (v) => `la señal es débil (${v} dBm de promedio)`,
        internet_loss: (v) => `se perdió el ${number(v)}% de los pings a internet`,
        internet_slow: (v) => `internet tardó ${number(v)} ms en responder (mediana), lento todo el tiempo`,
        internet_spikes: (v, r) => `${v} ${v === 1 ? "pico" : "picos"} de internet por encima de ${number(r.over)} ms (hasta ${number(r.max)} ms)`,
        internet_jitter: (v) => `el tiempo de respuesta de internet varió ${number(v)} ms (jitter)`,
        dns_failures: (v) => `falló el ${number(v)}% de las consultas DNS`,
        dns_slow: (v) => `las consultas DNS tardaron ${number(v)} ms de promedio`,
        no_route: () => "la Mac no tiene ruta por defecto: no está conectada",
        nothing_answers: () => "no respondieron ni el router ni internet",
      },
    },
  };
  const T = TEXT[language];
  const $ = (id) => document.getElementById(id);

  let seconds = DEFAULT;
  let events = [];
  let running = false;
  let source = null;
  let drawing = false;

  // The duration picker and the button.
  $("stability-title").textContent = T.title;
  $("stability-hint").textContent = T.idle;
  $("stability-seconds").replaceChildren(
    ...DURATIONS.map((s) =>
      el(
        "label",
        {},
        el("input", {
          type: "radio",
          name: "stability-seconds",
          value: s,
          ...(s === DEFAULT ? { checked: "" } : {}),
          onchange: () => (seconds = s),
        }),
        el("span", { text: T.seconds(s) }),
      ),
    ),
  );
  const button = $("stability-button");
  button.textContent = T.start;
  button.addEventListener("click", async () => {
    if (running) {
      button.disabled = true;
      button.textContent = T.stopping;
      await post("api/stability/stop", {}).catch((e) => say(e.message, true));
      return;
    }
    button.disabled = true;
    // Scans first stop (one on its way ends), so the test measures the Wi-Fi undisturbed.
    await window.radar.pauseScans(true);
    try {
      await post("api/stability", { seconds });
    } catch (error) {
      if (!/running/.test(error.message)) {
        say(error.message, true);
        button.disabled = false;
        window.radar.pauseScans(false);
        return;
      }
    }
    events = [];
    setRunning(true);
    draw();
    follow();
  });

  function setRunning(on) {
    running = on;
    button.disabled = false;
    button.textContent = on ? T.stop : T.start;
    button.classList.toggle("btn--neutral", !on);
    button.classList.toggle("btn--danger", on);
    for (const input of document.querySelectorAll("#stability-seconds input")) input.disabled = on;
    $("stability").classList.toggle("running", on);
  }

  // The run's events: all of it from the start, then each as it comes; the stream ends with the run.
  function follow() {
    source?.close();
    events = [];
    source = new EventSource("api/stability/events");
    source.addEventListener("hello", (e) => {
      if (JSON.parse(e.data).running && !running) {
        window.radar.pauseScans(true);
        setRunning(true);
      }
    });
    source.onmessage = (e) => {
      const event = JSON.parse(e.data);
      events.push(event);
      if (event.type === "result" || event.type === "failed") {
        if (running) {
          setRunning(false);
          window.radar.pauseScans(false);
        }
      }
      schedule();
    };
    source.addEventListener("end", () => {
      source.close();
      source = null;
      schedule();
    });
    source.onerror = () => {
      // lo9i restarting the page, or the network: try again in a moment while a run may still be going.
      source?.close();
      source = null;
      if (running) setTimeout(follow, 2000);
    };
  }

  function schedule() {
    if (drawing) return;
    drawing = true;
    requestAnimationFrame(() => {
      drawing = false;
      draw();
    });
  }

  // What the events add up to so far.
  function tally() {
    const start = events.find((e) => e.type === "start");
    const targets = new Map((start?.targets || []).map((t) => [t, { sent: 0, lost: 0, times: [], points: [] }]));
    let dnsN = 0,
      dnsFailed = 0;
    const dnsTimes = [];
    const signal = [];
    let last = 0;
    for (const e of events) {
      if (e.t) last = Math.max(last, e.t);
      if (e.type === "ping") {
        const t = targets.get(e.target) || { sent: 0, lost: 0, times: [], points: [] };
        targets.set(e.target, t);
        t.sent += 1;
        if (e.ms === null) t.lost += 1;
        else t.times.push(e.ms);
        t.points.push([e.t, e.ms]);
      } else if (e.type === "sample") {
        if (e.dns) {
          dnsN += 1;
          if (e.dns_ms === null) dnsFailed += 1;
          else dnsTimes.push(e.dns_ms);
        }
        if (e.wifi?.connected) signal.push([e.t, e.wifi.rssi]);
      }
    }
    return { start, targets, dnsN, dnsFailed, dnsTimes, signal, last };
  }

  // For the Ask card (ask.js): the last test's verdict, in English for the assistant.
  window.radar.context.stability = () => {
    if (running) return "A stability test is running now.";
    const result = events.find((e) => e.type === "result" || e.type === "failed");
    if (!result) return "No stability test was run on this page yet.";
    if (result.type === "failed") return `The last stability test failed: ${result.message}`;
    const { code, reasons = [], level = "problem" } = result.verdict;
    const E = TEXT.en;
    const key = level === "mild" && E.verdicts[`${code}_mild`] ? `${code}_mild` : code;
    const why = reasons.map((r) => E.reasons[r.code]?.(r.value, r) ?? r.code).join("; ");
    const at = new Date((result.at || Date.now() / 1000) * 1000).toLocaleString("en");
    return `Last stability test (${at}, ${level}): ${E.verdicts[key] || code}${why ? ` ${why}.` : ""}`;
  };

  const avg = (xs) => (xs.length ? Math.round(xs.reduce((a, b) => a + b, 0) / xs.length) : null);

  function draw() {
    const result = events.find((e) => e.type === "result" || e.type === "failed");
    const live = $("stability-live");
    const hasRun = running || events.length > 0;
    live.hidden = !hasRun;
    if (!hasRun) return;
    const data = tally();
    const total = data.start?.seconds || seconds;
    $("stability-hint").textContent = running
      ? T.progress(Math.min(total, Math.floor(data.last)), total)
      : result
        ? T.lastRun(new Intl.DateTimeFormat(language, { timeStyle: "short" }).format(new Date((result.at || Date.now() / 1000) * 1000)))
        : T.idle;
    if (!data.start) {
      // Started, nothing measured yet: the card's shape in skeletons.
      $("stability-counters").replaceChildren(...["7rem", "7rem", "6rem", "5rem"].map((w) => el("li", {}, bone(w))));
      $("stability-legend").replaceChildren();
      $("stability-latency").replaceChildren(el("div", { class: "skeleton skeleton-block", style: "height: 140px", "aria-hidden": "true" }));
      $("stability-signal-label").textContent = "";
      $("stability-signal").replaceChildren(el("div", { class: "skeleton skeleton-block", style: "height: 56px", "aria-hidden": "true" }));
      $("stability-verdict").hidden = true;
      return;
    }
    drawCounters(data);
    drawLatency(data, total);
    drawSignal(data, total);
    drawVerdict(result);
  }

  function drawCounters(data) {
    const router = data.targets.get("gateway");
    const internet = [...data.targets.entries()].filter(([name]) => name !== "gateway").map(([, t]) => t);
    const sum = (key) => internet.reduce((n, t) => n + t[key], 0);
    const counter = (label, main, sub, bad) =>
      el("li", { class: bad ? "bad" : "" }, el("span", { class: "micro-label", text: label }), el("b", { text: main }), sub ? el("span", { class: "text-meta", text: sub }) : null);
    const items = [];
    if (router)
      items.push(counter(T.router, T.lost(router.lost, router.sent), router.times.length ? T.ms(avg(router.times)) : "", router.lost > 0));
    items.push(
      counter(T.internet, T.lost(sum("lost"), sum("sent")), avg(internet.flatMap((t) => t.times)) !== null ? T.ms(avg(internet.flatMap((t) => t.times))) : "", sum("lost") > 0),
    );
    if (data.dnsN) items.push(counter(T.dns, T.failed(data.dnsFailed, data.dnsN), data.dnsTimes.length ? T.ms(avg(data.dnsTimes)) : "", data.dnsFailed > 0));
    const rssi = data.signal.at(-1)?.[1];
    if (rssi !== undefined) items.push(counter(T.signal, `${rssi} dBm`, "", rssi < -75));
    $("stability-counters").replaceChildren(...items);
  }

  const label = (name) => (name === "gateway" ? T.router : name);

  function frame(host, height, pad) {
    const width = Math.max(240, host.clientWidth - 32);
    const root = svg("svg", { viewBox: `0 0 ${width} ${height}`, height, role: "img" });
    host.replaceChildren(root);
    return { root, width, x: (t, total) => pad.left + (Math.min(t, total) / total) * (width - pad.left - pad.right) };
  }

  function axisY(root, width, pad, ticks, y, format = (v) => number(v)) {
    for (const v of ticks) {
      root.append(svg("line", { class: "grid", x1: pad.left, x2: width - pad.right, y1: y(v), y2: y(v) }));
      const text = svg("text", { x: pad.left - 6, y: y(v) + 3, "text-anchor": "end" });
      text.textContent = format(v);
      root.append(text);
    }
  }

  function niceMax(value) {
    for (const step of [20, 50, 100, 200, 500, 1000, 2000]) if (value <= step) return step;
    return Math.ceil(value / 1000) * 1000;
  }

  function drawLatency(data, total) {
    const host = $("stability-latency");
    const series = [...data.targets.entries()];
    $("stability-legend").replaceChildren(
      ...series.map(([name, t]) =>
        el("li", { style: `--swatch: ${COLORS[name] || "var(--series-1)"}` }, el("i"), `${label(name)} `, el("b", { text: t.times.length ? T.ms(avg(t.times)) : "–" })),
      ),
    );
    const height = 140;
    const pad = { left: 34, right: 8, top: 10, bottom: 18 };
    const { root, width, x } = frame(host, height, pad);
    root.setAttribute("aria-label", T.latencyLabel);
    const high = niceMax(Math.max(10, ...series.flatMap(([, t]) => t.times)));
    const y = (v) => pad.top + (1 - Math.min(v, high) / high) * (height - pad.top - pad.bottom);
    axisY(root, width, pad, [0, high / 2, high], y);
    for (const s of [0, total / 2, total]) {
      const text = svg("text", { x: x(s, total), y: height - 4, "text-anchor": s === 0 ? "start" : s === total ? "end" : "middle" });
      text.textContent = T.seconds(Math.round(s));
      root.append(text);
    }
    for (const [name, t] of series) {
      const color = COLORS[name] || "var(--series-1)";
      // A lost ping breaks the line, and shows as a mark along the top.
      let d = "";
      let open = false;
      for (const [time, ms] of t.points) {
        if (ms === null) {
          open = false;
          root.append(svg("path", { class: "loss", d: `M${x(time, total) - 3},${pad.top - 6}l6,6m0,-6l-6,6`, style: `stroke: ${color}` }));
          continue;
        }
        d += `${open ? "L" : "M"}${x(time, total).toFixed(1)},${y(ms).toFixed(1)}`;
        open = true;
      }
      root.append(svg("path", { class: "line", d, style: `stroke: ${color}` }));
      const last = t.points.findLast((p) => p[1] !== null);
      if (last) root.append(svg("circle", { class: "dot", cx: x(last[0], total), cy: y(last[1]), r: 4, style: `fill: ${color}` }));
    }
    hover(root, width, pad, height, total, x, (second) =>
      series.map(([name, t]) => {
        const point = t.points.find((p) => Math.floor(p[0]) === second);
        const text = point ? (point[1] === null ? T.timeout : T.ms(point[1])) : "–";
        return el("div", { class: "row", style: `--swatch: ${COLORS[name] || "var(--series-1)"}` }, el("i"), `${label(name)}: ${text}`);
      }),
    );
  }

  function drawSignal(data, total) {
    $("stability-signal-label").textContent = T.signalLabel;
    const host = $("stability-signal");
    const height = 56;
    const pad = { left: 34, right: 8, top: 6, bottom: 6 };
    const { root, width, x } = frame(host, height, pad);
    root.setAttribute("aria-label", T.signalLabel);
    const values = data.signal.map((p) => p[1]);
    const low = Math.floor((Math.min(...values, -60) - 5) / 10) * 10;
    const high = Math.ceil((Math.max(...values, -60) + 5) / 10) * 10;
    const y = (v) => pad.top + ((high - v) / (high - low)) * (height - pad.top - pad.bottom);
    axisY(root, width, pad, [high, low], y);
    if (!values.length) return;
    const d = data.signal.map(([t, v], i) => `${i ? "L" : "M"}${x(t, total).toFixed(1)},${y(v).toFixed(1)}`).join("");
    root.append(svg("path", { class: "line", d, style: `stroke: ${SIGNAL_COLOR}` }));
    const [t, v] = data.signal.at(-1);
    root.append(svg("circle", { class: "dot", cx: x(t, total), cy: y(v), r: 4, style: `fill: ${SIGNAL_COLOR}` }));
    hover(root, width, pad, height, total, x, (second) => {
      const point = data.signal.find((p) => Math.floor(p[0]) === second);
      return [el("div", { class: "row", style: `--swatch: ${SIGNAL_COLOR}` }, el("i"), `${T.signal}: ${point ? `${point[1]} dBm` : "–"}`)];
    });
  }

  // Hover: a crosshair at the second under the pointer, and what each line measured then.
  function hover(root, width, pad, height, total, x, rows) {
    const cross = svg("line", { class: "crosshair", y1: pad.top, y2: height - pad.bottom, visibility: "hidden" });
    const hit = svg("rect", { x: pad.left, y: 0, width: width - pad.left - pad.right, height, fill: "transparent" });
    root.append(cross, hit);
    hit.addEventListener("mousemove", (event) => {
      const box = root.getBoundingClientRect();
      const at = ((event.clientX - box.left) * (width / box.width) - pad.left) / (width - pad.left - pad.right);
      const second = Math.max(0, Math.min(total - 1, Math.floor(at * total)));
      cross.setAttribute("x1", x(second + 0.5, total));
      cross.setAttribute("x2", x(second + 0.5, total));
      cross.setAttribute("visibility", "visible");
      showTip(event, el("div", { class: "when", text: T.second(second + 1) }), ...rows(second));
    });
    hit.addEventListener("mouseleave", () => {
      cross.setAttribute("visibility", "hidden");
      hideTip();
    });
  }

  function drawVerdict(result) {
    const box = $("stability-verdict");
    box.hidden = !result;
    if (!result) return;
    if (result.type === "failed") {
      box.className = "verdict critical";
      box.replaceChildren(el("p", {}, el("b", { text: T.failedRun }), ` ${result.message}`));
      return;
    }
    // The level (stability.py) sets the color and the words: ok, mild (a warning) or a problem (an error).
    const { code, reasons, level = "problem" } = result.verdict;
    const tone = level === "ok" ? "good" : level === "mild" ? "warning" : "critical";
    box.className = `verdict ${tone}`;
    const key = level === "mild" && T.verdicts[`${code}_mild`] ? `${code}_mild` : code;
    const why = reasons.map((r) => T.reasons[r.code]?.(r.value, r) ?? r.code).join(" · ");
    const mark = tone === "good" ? "✓" : code === "offline" ? "✕" : "!";
    box.replaceChildren(
      el("span", { class: "verdict-mark", "aria-hidden": "true", text: mark }),
      el(
        "div",
        {},
        el("p", { class: "verdict-text", text: T.verdicts[key] || code }),
        why ? el("p", { class: "text-meta", text: level === "ok" ? `${why} (${T.normal})` : why }) : null,
      ),
    );
  }

  let resizing;
  new ResizeObserver(() => {
    clearTimeout(resizing);
    resizing = setTimeout(() => events.length && draw(), 100);
  }).observe($("stability"));

  // A run in progress (or the last one) shows from the start.
  follow();
})();
