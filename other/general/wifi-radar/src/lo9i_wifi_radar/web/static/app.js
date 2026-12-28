// The Wi-Fi page: asks the plugin (web/app.py) for the networks every REFRESH_MS, lists them, draws their signal over
// time and how crowded each channel is, and joins one when asked. In the web app's language: lo9i gives it in the
// page's first address (?lang=es), kept for the next loads, which come without it.
(() => {
  const REFRESH_MS = 15000;
  // The signal chart's series: the current network and the strongest others, up to this many in all.
  const MAX_SERIES = 4;
  const SLOTS = ["--series-1", "--series-2", "--series-3", "--series-4"];

  const TEXT = {
    en: {
      title: "Wi-Fi",
      switchBest: "Switch to best",
      switching: "Switching…",
      checkAgain: "Check again",
      networks: "Networks around",
      signal: "Signal",
      signalHint: "dBm, last 10 minutes",
      channels: "Channels",
      channelsHint: "access points on each channel",
      count: (n) => (n === 1 ? "1 network" : `${n} networks`),
      hidden: (n) => ` · ${n} hidden`,
      updated: (time) => `Updated ${time}`,
      scanning: "Scanning…",
      paused: "Scans paused during the stability test",
      connected: "Connected",
      saved: "Saved",
      open: "Open",
      connect: "Connect",
      join: "Join",
      cancel: "Cancel",
      password: "Password",
      joining: "Joining…",
      nowOn: (ssid) => `Now on ${ssid}.`,
      askedToJoin: (ssid) => `Asked the Mac to join ${ssid}; it isn't showing as connected yet.`,
      alreadyBest: (ssid) => `Already on the best network, ${ssid}.`,
      bestIs: "Best:",
      bestStrongest: "the strongest signal among saved and open networks.",
      bestFast: (band, margin, ssid, rssi) =>
        `within ${margin} dB of ${ssid} (${rssi} dBm, 2.4 GHz), and ${band} is faster.`,
      youreOn: "You're on it.",
      noBest: "None of the networks around is saved or open.",
      accessPoints: (n) => (n === 1 ? "1 access point" : `${n} access points`),
      channel: (c) => `Channel ${c}`,
      current: "current",
      yourChannel: "your channel",
      noData: "Collecting…",
      none: "None",
      problems: {
        location: "Allow Location Services for WiFi Radar",
        location_not_determined:
          "macOS shows Wi-Fi names only to apps allowed Location Services. It's asking on the Mac's screen: click Allow (or turn on WiFi Radar in System Settings → Privacy & Security → Location Services). It never reads your location.",
        location_denied:
          "macOS hides Wi-Fi names from WiFi Radar, this plugin's helper. Turn it on in System Settings → Privacy & Security → Location Services, then check again. It never reads your location.",
        location_off:
          "Location Services is off on this Mac, and macOS hides Wi-Fi names without it. Turn it on in System Settings → Privacy & Security → Location Services, and allow WiFi Radar.",
        location_restricted:
          "This Mac's management profile doesn't allow Location Services for WiFi Radar. Ask whoever manages the Mac.",
        off: "Wi-Fi is off",
        offText: "Turn Wi-Fi on in Control Center, then check again.",
        no_swift: "The helper can't be built",
        no_swiftText: "It needs the Mac's Swift compiler: run xcode-select --install in Terminal, then check again.",
        other: "The scan didn't work",
      },
      failed: "That didn't work. Try again in a moment.",
    },
    es: {
      title: "Wi-Fi",
      switchBest: "Cambiar a la mejor",
      switching: "Cambiando…",
      checkAgain: "Revisar de nuevo",
      networks: "Redes alrededor",
      signal: "Señal",
      signalHint: "dBm, últimos 10 minutos",
      channels: "Canales",
      channelsHint: "puntos de acceso en cada canal",
      count: (n) => (n === 1 ? "1 red" : `${n} redes`),
      hidden: (n) => ` · ${n} ocultas`,
      updated: (time) => `Actualizado ${time}`,
      scanning: "Escaneando…",
      paused: "Escaneos en pausa durante la prueba de estabilidad",
      connected: "Conectada",
      saved: "Guardada",
      open: "Abierta",
      connect: "Conectar",
      join: "Unirse",
      cancel: "Cancelar",
      password: "Contraseña",
      joining: "Uniéndose…",
      nowOn: (ssid) => `Ahora en ${ssid}.`,
      askedToJoin: (ssid) => `Se pidió a la Mac unirse a ${ssid}; todavía no figura conectada.`,
      alreadyBest: (ssid) => `Ya está en la mejor red, ${ssid}.`,
      bestIs: "Mejor:",
      bestStrongest: "la señal más fuerte entre las redes guardadas y abiertas.",
      bestFast: (band, margin, ssid, rssi) =>
        `a menos de ${margin} dB de ${ssid} (${rssi} dBm, 2,4 GHz), y ${band} es más rápida.`,
      youreOn: "Ya estás en ella.",
      noBest: "Ninguna de las redes alrededor está guardada o abierta.",
      accessPoints: (n) => (n === 1 ? "1 punto de acceso" : `${n} puntos de acceso`),
      channel: (c) => `Canal ${c}`,
      current: "actual",
      yourChannel: "tu canal",
      noData: "Recopilando…",
      none: "Ninguna",
      problems: {
        location: "Permite la Localización a WiFi Radar",
        location_not_determined:
          "macOS muestra los nombres de las redes Wi-Fi solo a las apps con permiso de Localización. Lo está preguntando en la pantalla de la Mac: haz clic en Permitir (o activa WiFi Radar en Ajustes del Sistema → Privacidad y seguridad → Localización). Nunca lee tu ubicación.",
        location_denied:
          "macOS oculta los nombres de las redes a WiFi Radar, la app auxiliar del plugin. Actívala en Ajustes del Sistema → Privacidad y seguridad → Localización, y revisa de nuevo. Nunca lee tu ubicación.",
        location_off:
          "La Localización está desactivada en esta Mac, y sin ella macOS oculta los nombres de las redes. Actívala en Ajustes del Sistema → Privacidad y seguridad → Localización, y permite WiFi Radar.",
        location_restricted:
          "El perfil de gestión de esta Mac no permite la Localización a WiFi Radar. Consulta a quien administra la Mac.",
        off: "El Wi-Fi está apagado",
        offText: "Enciende el Wi-Fi en el Centro de control y revisa de nuevo.",
        no_swift: "No se puede compilar la app auxiliar",
        no_swiftText: "Necesita el compilador de Swift de la Mac: ejecuta xcode-select --install en Terminal y revisa de nuevo.",
        other: "El escaneo no funcionó",
      },
      failed: "No funcionó. Prueba de nuevo en un momento.",
    },
  };

  const language = (() => {
    const KEY = "lo9i.page-language";
    let lang = new URLSearchParams(location.search).get("lang");
    try {
      if (lang) localStorage.setItem(KEY, lang);
      else lang = localStorage.getItem(KEY);
    } catch {
      // This load only.
    }
    lang = lang || (navigator.language || "en").slice(0, 2);
    return lang === "es" ? "es" : "en";
  })();
  const T = TEXT[language];
  document.documentElement.lang = language;
  const number = (value) => new Intl.NumberFormat(language).format(value);
  const band = (b) => (b ? b.replace("GHz", " GHz").replace("2.4", language === "es" ? "2,4" : "2.4") : "");

  const $ = (id) => document.getElementById(id);
  const el = (tag, attrs = {}, ...children) => {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = v;
      else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
      else node.setAttribute(k, v);
    }
    node.append(...children.filter((c) => c !== null && c !== undefined));
    return node;
  };
  const SVG = "http://www.w3.org/2000/svg";
  const svg = (tag, attrs = {}) => {
    const node = document.createElementNS(SVG, tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    return node;
  };

  for (const node of document.querySelectorAll("[data-t]")) node.textContent = T[node.dataset.t];

  let state = null;
  // What's being joined until the scan after it comes: a network's name, or BEST.
  let pending = null;
  const BEST = Symbol("best");
  const busy = () => pending !== null;
  // The row whose password field is open, kept across refreshes.
  let asking = null;
  let timer = null;

  // What the page has to say, in a note at the bottom.
  let toastTimer;
  const say = (message, problem = false) => {
    const toast = $("toast");
    toast.textContent = message;
    toast.classList.toggle("problem", problem);
    toast.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => (toast.hidden = true), 6000);
  };

  async function post(path, body) {
    const response = await fetch(path, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    });
    const answer = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(answer.error || T.failed);
    return answer;
  }

  // While a stability test runs, no scans: scanning disturbs the Wi-Fi and would skew its numbers (stability.js).
  let testing = false;
  let inflight = null;
  function refresh() {
    if (testing) return Promise.resolve();
    inflight = scan().finally(() => (inflight = null));
    return inflight;
  }
  async function scan() {
    clearTimeout(timer);
    showScanning(true);
    try {
      const response = await fetch("api/state", { cache: "no-store" });
      if (!response.ok) throw new Error(await response.text());
      state = await response.json();
      pending = null;
    } catch (error) {
      say(error.message || T.failed, true);
    }
    showScanning(false);
    if (state) render();
    schedule();
    // Each scan's state, for what follows the network the Mac is on (devices.js).
    if (state) document.dispatchEvent(new CustomEvent("radar:state", { detail: state }));
  }

  // While a scan is on its way, what's shown stays, under a quiet sign that it's scanning: a pill in the top bar,
  // and a sweep along the list's top edge (app.css).
  function showScanning(on) {
    document.body.classList.toggle("scanning", on && !!state);
    const status = $("status");
    if (on) {
      status.replaceChildren(el("span", { class: "pill scanning-pill" }, el("span", { class: "pulse", "aria-hidden": "true" }), T.scanning));
    } else if (state) {
      const time = new Intl.DateTimeFormat(language, { timeStyle: "medium" }).format(new Date(state.at * 1000));
      status.textContent = T.updated(time);
    } else status.textContent = "";
  }

  // Before the first scan answers (it takes several seconds): the page's shape in skeletons, not empty boxes.
  const bone = (width, cls = "skeleton-text") => el("span", { class: `skeleton ${cls}`, style: `width: ${width}`, "aria-hidden": "true" });
  function renderSkeletons() {
    $("content").hidden = false;
    $("best-line").replaceChildren(bone("min(30rem, 70%)"));
    $("networks-count").replaceChildren(bone("5rem"));
    const widths = ["38%", "52%", "30%", "46%", "34%", "56%", "42%", "28%"];
    $("networks").replaceChildren(
      ...widths.map((w, i) =>
        el(
          "li",
          { class: "skeleton-row" },
          el(
            "div",
            { class: "net" },
            bone("16px", "skeleton-bars"),
            el("div", { class: "net-name" }, bone(w), bone(`${18 + (i % 3) * 6}%`)),
            bone("3.5em"),
            el("div", { class: "net-action" }),
          ),
        ),
      ),
    );
    $("signal-legend").replaceChildren(...["7rem", "5rem", "6rem"].map((w) => el("li", {}, bone(w))));
    $("signal-chart").replaceChildren(el("div", { class: "skeleton skeleton-block", style: "height: 170px", "aria-hidden": "true" }));
    for (const [id, heights] of [
      ["channels-24", [70, 0, 0, 25, 0, 45, 0, 30, 20, 40, 85, 0, 0]],
      ["channels-5", [30, 60, 45, 80, 25]],
    ])
      $(id).replaceChildren(
        el("div", { class: "skeleton-columns", "aria-hidden": "true" }, ...heights.map((h) => el("span", { class: "skeleton", style: `height: ${Math.max(h, 6)}%; ${h ? "" : "opacity: 0.4"}` }))),
      );
  }

  function schedule() {
    clearTimeout(timer);
    if (!document.hidden && !testing) timer = setTimeout(refresh, REFRESH_MS);
  }
  document.addEventListener("visibilitychange", () => (document.hidden || testing ? clearTimeout(timer) : refresh()));

  // The page.

  function render() {
    document.dispatchEvent(new Event("radar:shown"));
    const problem = state.error;
    $("problem").hidden = !problem;
    $("content").hidden = !!problem;
    if (problem) {
      const code = problem.code || "";
      const location = code.startsWith("location_");
      $("problem-title").textContent = location ? T.problems.location : T.problems[code] || T.problems.other;
      $("problem-text").textContent = location
        ? T.problems[code] || problem.message
        : T.problems[`${code}Text`] || problem.message;
      $("best-line").textContent = "";
      $("best-button").disabled = true;
      return;
    }
    renderBest();
    renderNetworks();
    renderSignal();
    renderChannels("channels-24", "2.4GHz");
    renderChannels("channels-5", "5GHz");
  }

  function renderBest() {
    const best = state.best;
    const line = $("best-line");
    line.replaceChildren();
    $("best-button").disabled = busy() || !best || best.current;
    if (pending === BEST) {
      line.append(bone("min(30rem, 70%)"));
      return;
    }
    if (!best) {
      line.textContent = T.noBest;
      return;
    }
    const why = best.fast_band
      ? T.bestFast(band(best.band), best.margin_db, best.strongest.ssid, best.strongest.rssi)
      : T.bestStrongest;
    line.append(
      `${T.bestIs} `,
      el("strong", { text: best.ssid }),
      ` (${band(best.band)}, ${best.rssi} dBm): ${why}${best.current ? ` ${T.youreOn}` : ""}`,
    );
  }

  function bars(rssi) {
    const on = rssi >= -55 ? 4 : rssi >= -65 ? 3 : rssi >= -75 ? 2 : 1;
    return el("span", { class: "bars", "aria-hidden": "true" }, ...[1, 2, 3, 4].map((i) => el("i", { class: i <= on ? "on" : "" })));
  }

  function renderNetworks() {
    const list = $("networks");
    const networks = state.networks;
    $("networks-count").textContent = T.count(networks.length) + (state.hidden ? T.hidden(state.hidden) : "");
    // The list scrolls inside its card (app.css): a refresh keeps where the user scrolled to.
    const scrolled = list.scrollTop;
    list.replaceChildren(
      ...networks.map((network) => {
        const bands = [...new Set(network.points.map((p) => p.band).filter(Boolean))].map(band).join(" · ");
        const tags = [];
        if (network.current) tags.push(el("span", { class: "pill pill--accent", text: T.connected }));
        if (network.saved) tags.push(el("span", { class: "pill", text: T.saved }));
        else if (network.open) tags.push(el("span", { class: "pill", text: T.open }));
        const joining = pending === network.ssid || (pending === BEST && state.best?.ssid === network.ssid);
        const action = joining
          ? el("span", { class: "pill scanning-pill" }, el("span", { class: "pulse", "aria-hidden": "true" }), T.joining)
          : network.current
          ? null
          : el("button", {
              class: "btn btn--neutral btn--sm",
              type: "button",
              text: T.connect,
              onclick: () => {
                if (network.saved || network.open) join(network.ssid);
                else {
                  asking = asking === network.ssid ? null : network.ssid;
                  renderNetworks();
                  list.querySelector(".password input")?.focus();
                }
              },
            });
        if (action && !joining && busy()) action.disabled = true;
        const row = el(
          "li",
          { class: [asking === network.ssid ? "asking" : "", joining ? "pending" : ""].join(" ").trim() },
          el(
            "div",
            { class: `net${network.current ? " current" : ""}`, title: `${network.ssid} · ${T.accessPoints(network.points.length)}` },
            bars(network.rssi),
            el(
              "div",
              { class: "net-name" },
              el("span", { class: "ssid", text: network.ssid }),
              ...tags,
              el("span", { class: "net-meta", text: `${bands} · ${T.channel(network.channel)} · ${network.security}` }),
            ),
            el("span", { class: "net-rssi", text: `${network.rssi} dBm` }),
            el("div", { class: "net-action" }, action),
          ),
        );
        if (asking === network.ssid) {
          const input = el("input", { class: "input", type: "password", placeholder: T.password, autocomplete: "off" });
          const go = () => input.value && join(network.ssid, input.value);
          input.addEventListener("keydown", (e) => e.key === "Enter" && go());
          row.append(
            el(
              "div",
              { class: "password" },
              input,
              el("button", { class: "btn btn--primary btn--sm", type: "button", text: T.join, onclick: go }),
              el("button", { class: "btn btn--ghost btn--sm", type: "button", text: T.cancel, onclick: () => ((asking = null), renderNetworks()) }),
            ),
          );
        }
        return row;
      }),
    );
    list.scrollTop = scrolled;
  }

  // Joining shows on its row (and on the best line for Switch to best) until the scan after it comes.
  async function join(ssid, password = "") {
    pending = ssid;
    asking = null;
    render();
    try {
      const answer = await post("api/connect", { ssid, password });
      say(answer.connected ? T.nowOn(ssid) : T.askedToJoin(ssid));
    } catch (error) {
      say(error.message, true);
    }
    refresh();
  }

  $("best-button").addEventListener("click", async () => {
    pending = BEST;
    $("best-button").textContent = T.switching;
    render();
    try {
      const answer = await post("api/connect-best", {});
      say(answer.already ? T.alreadyBest(answer.ssid) : answer.connected ? T.nowOn(answer.ssid) : T.askedToJoin(answer.ssid));
    } catch (error) {
      say(error.message, true);
    }
    $("best-button").textContent = T.switchBest;
    refresh();
  });
  $("retry").addEventListener("click", refresh);

  // The tooltip shared by both charts.

  const tooltip = $("tooltip");
  function showTip(event, ...rows) {
    tooltip.replaceChildren(...rows);
    tooltip.hidden = false;
    const { innerWidth } = window;
    const box = tooltip.getBoundingClientRect();
    const x = event.clientX + 14 + box.width > innerWidth ? event.clientX - 14 - box.width : event.clientX + 14;
    tooltip.style.left = `${Math.max(4, x)}px`;
    tooltip.style.top = `${Math.max(4, event.clientY - box.height - 10)}px`;
  }
  const hideTip = () => (tooltip.hidden = true);

  // The signal over time. A network keeps its color while it's on the chart (color follows it, not its rank).

  const colors = new Map();
  function colorOf(ssid, shown) {
    for (const key of colors.keys()) if (!shown.includes(key)) colors.delete(key);
    if (!colors.has(ssid)) {
      const used = new Set(colors.values());
      colors.set(ssid, SLOTS.find((s) => !used.has(s)));
    }
    return `var(${colors.get(ssid)})`;
  }

  function signalSeries() {
    const current = state.networks.find((n) => n.current);
    const others = state.networks.filter((n) => !n.current && state.history[n.ssid]?.length);
    const shown = [current, ...others].filter(Boolean).slice(0, MAX_SERIES).map((n) => n.ssid);
    return shown.map((ssid) => ({ ssid, current: current?.ssid === ssid, points: state.history[ssid] || [], color: colorOf(ssid, shown) }));
  }

  function renderSignal() {
    const host = $("signal-chart");
    const series = signalSeries();
    $("signal-legend").replaceChildren(
      ...series.map((s) =>
        el(
          "li",
          { style: `--swatch: ${s.color}` },
          el("i"),
          `${s.ssid}${s.current ? ` (${T.current})` : ""} `,
          el("b", { text: `${s.points.at(-1)?.[1] ?? "–"} dBm` }),
        ),
      ),
    );
    const width = Math.max(260, host.clientWidth - 32);
    const height = 170;
    const pad = { left: 30, right: 10, top: 8, bottom: 18 };
    const root = svg("svg", { viewBox: `0 0 ${width} ${height}`, height, role: "img", "aria-label": T.signal });
    host.replaceChildren(root);
    const all = series.flatMap((s) => s.points);
    const end = state.at;
    const start = end - (state.history_seconds || 600);
    const low = Math.min(-90, ...all.map((p) => Math.floor(p[1] / 10) * 10));
    const high = Math.max(-30, ...all.map((p) => Math.ceil(p[1] / 10) * 10));
    const x = (t) => pad.left + ((t - start) / (end - start)) * (width - pad.left - pad.right);
    const y = (v) => pad.top + ((high - v) / (high - low)) * (height - pad.top - pad.bottom);
    for (let v = high; v >= low; v -= 10) {
      root.append(svg("line", { class: "grid", x1: pad.left, x2: width - pad.right, y1: y(v), y2: y(v) }));
      const label = svg("text", { x: pad.left - 6, y: y(v) + 3, "text-anchor": "end" });
      label.textContent = number(v);
      root.append(label);
    }
    const clock = new Intl.DateTimeFormat(language, { hour: "2-digit", minute: "2-digit" });
    for (let i = 0; i <= 4; i++) {
      const t = start + ((end - start) * i) / 4;
      const label = svg("text", { x: x(t), y: height - 4, "text-anchor": i === 0 ? "start" : i === 4 ? "end" : "middle" });
      label.textContent = clock.format(new Date(t * 1000));
      root.append(label);
    }
    if (!all.length) {
      const empty = svg("text", { class: "empty", x: width / 2, y: height / 2, "text-anchor": "middle" });
      empty.textContent = T.noData;
      root.append(empty);
      return;
    }
    for (const s of series) {
      const d = s.points.map(([t, v], i) => `${i ? "L" : "M"}${x(t).toFixed(1)},${y(v).toFixed(1)}`).join("");
      root.append(svg("path", { class: "line", d, style: `stroke: ${s.color}` }));
    }
    for (const s of series) {
      const [t, v] = s.points.at(-1) || [];
      if (t) root.append(svg("circle", { class: "dot", cx: x(t), cy: y(v), r: 4, style: `fill: ${s.color}` }));
    }
    // Hover: a crosshair at the nearest scan, and each network's signal then.
    const cross = svg("line", { class: "crosshair", y1: pad.top, y2: height - pad.bottom, visibility: "hidden" });
    const hit = svg("rect", { x: pad.left, y: 0, width: width - pad.left - pad.right, height, fill: "transparent" });
    root.append(cross, hit);
    const times = [...new Set(all.map((p) => p[0]))].sort((a, b) => a - b);
    hit.addEventListener("mousemove", (event) => {
      const box = root.getBoundingClientRect();
      const t = start + ((event.clientX - box.left) * (width / box.width) - pad.left) / (width - pad.left - pad.right) * (end - start);
      const near = times.reduce((a, b) => (Math.abs(b - t) < Math.abs(a - t) ? b : a));
      cross.setAttribute("x1", x(near));
      cross.setAttribute("x2", x(near));
      cross.setAttribute("visibility", "visible");
      const when = new Intl.DateTimeFormat(language, { timeStyle: "medium" }).format(new Date(near * 1000));
      showTip(
        event,
        el("div", { class: "when", text: when }),
        ...series.map((s) => {
          const point = s.points.find((p) => p[0] === near);
          return el("div", { class: "row", style: `--swatch: ${s.color}` }, el("i"), `${s.ssid}: ${point ? `${point[1]} dBm` : "–"}`);
        }),
      );
    });
    hit.addEventListener("mouseleave", () => {
      cross.setAttribute("visibility", "hidden");
      hideTip();
    });
  }

  // How crowded each channel is: the access points on it, the current network's channel marked.

  const CHANNELS_24 = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13];

  function renderChannels(id, wanted) {
    const host = $(id);
    const byChannel = new Map();
    for (const network of state.networks)
      for (const point of network.points)
        if (point.band === wanted && point.channel) {
          const entry = byChannel.get(point.channel) || { count: 0, ssids: new Set() };
          entry.count += 1;
          entry.ssids.add(network.ssid);
          byChannel.set(point.channel, entry);
        }
    const mine = state.interface?.band === wanted ? state.interface.channel : null;
    const channels = wanted === "2.4GHz" ? CHANNELS_24 : [...byChannel.keys()].sort((a, b) => a - b);
    const width = Math.max(260, host.clientWidth - 32);
    const height = 96;
    const pad = { top: 14, bottom: 16 };
    const root = svg("svg", { viewBox: `0 0 ${width} ${height}`, height, role: "img", "aria-label": `${T.channels} ${band(wanted)}` });
    host.replaceChildren(root);
    root.append(svg("line", { class: "grid", x1: 0, x2: width, y1: height - pad.bottom, y2: height - pad.bottom }));
    if (!channels.length) {
      const empty = svg("text", { class: "empty", x: width / 2, y: height / 2, "text-anchor": "middle" });
      empty.textContent = T.none;
      root.append(empty);
      return;
    }
    const most = Math.max(1, ...[...byChannel.values()].map((e) => e.count));
    const slot = width / channels.length;
    const barWidth = Math.min(24, slot - 4);
    const plot = height - pad.top - pad.bottom;
    channels.forEach((channel, i) => {
      const entry = byChannel.get(channel);
      const cx = slot * i + slot / 2;
      const label = svg("text", { x: cx, y: height - 3, "text-anchor": "middle" });
      label.textContent = channel;
      root.append(label);
      if (!entry) return;
      const h = Math.max(4, (entry.count / most) * plot);
      const top = height - pad.bottom - h;
      const r = Math.min(4, barWidth / 2);
      // Rounded at the top, square at the baseline.
      const left = cx - barWidth / 2;
      const d = `M${left},${height - pad.bottom}V${top + r}Q${left},${top} ${left + r},${top}H${left + barWidth - r}Q${left + barWidth},${top} ${left + barWidth},${top + r}V${height - pad.bottom}Z`;
      const bar = svg("path", { class: `bar${channel === mine ? " mine" : ""}`, d });
      root.append(bar);
      const value = svg("text", { class: "value", x: cx, y: top - 3, "text-anchor": "middle" });
      value.textContent = entry.count;
      root.append(value);
      const hit = svg("rect", { x: slot * i, y: 0, width: slot, height, fill: "transparent" });
      hit.addEventListener("mousemove", (event) =>
        showTip(
          event,
          el("div", { class: "when", text: `${T.channel(channel)} · ${T.accessPoints(entry.count)}${channel === mine ? ` · ${T.yourChannel}` : ""}` }),
          ...[...entry.ssids].map((ssid) => el("div", { class: "row", text: ssid })),
        ),
      );
      hit.addEventListener("mouseleave", hideTip);
      root.append(hit);
    });
  }

  // Charts follow their cards' width, which the user sets.
  let resizing;
  const charts = new ResizeObserver(() => {
    clearTimeout(resizing);
    resizing = setTimeout(() => state && !state.error && !$("content").hidden && (renderSignal(), renderChannels("channels-24", "2.4GHz"), renderChannels("channels-5", "5GHz")), 100);
  });
  for (const id of ["signal-chart", "channels-24"]) charts.observe($(id));

  // What the page shows, for the Ask card (ask.js), in a few lines of English for the assistant.
  function describeNetworks() {
    if (!state) return "";
    if (state.error) return `Wi-Fi problem: ${state.error.code || "unknown"}${state.error.message ? ` (${state.error.message})` : ""}`;
    const current = state.networks.find((n) => n.current);
    const on = current ? `Connected to ${current.ssid} (${current.rssi} dBm, ${current.band || "?"}, channel ${current.channel ?? "?"})` : "Not connected to any network";
    const around = state.networks
      .slice(0, 8)
      .map((n) => `${n.ssid} ${n.rssi} dBm ${n.band || ""} ch ${n.channel ?? "?"}${n.saved ? " saved" : n.open ? " open" : ""}`.trim());
    const best = state.best ? `Best: ${state.best.ssid} (${state.best.band || "?"}, ${state.best.rssi} dBm)${state.best.current ? ", already on it" : ""}` : "No saved or open network around";
    return [`${on}.`, `${state.networks.length} networks around${state.hidden ? ` (${state.hidden} hidden)` : ""}: ${around.join("; ")}.`, `${best}.`].join("\n");
  }

  // What stability.js shares with this page.
  window.radar = {
    // Each part of the page says what it shows (`name: () => text`), which the Ask card sends with a question.
    context: { networks: describeNetworks },
    // The network it's on, which names the page there; radar:shown says it may have changed.
    connected: () => state?.networks?.find((n) => n.current)?.ssid ?? "",
    language,
    el,
    svg,
    bone,
    number,
    showTip,
    hideTip,
    say,
    post,
    // Pauses the scans (waiting for one on its way) while a stability test runs; they start again after it.
    async pauseScans(on) {
      testing = on;
      document.dispatchEvent(new CustomEvent("radar:testing", { detail: on }));
      if (on) {
        clearTimeout(timer);
        await inflight;
        $("status").textContent = T.paused;
      } else refresh();
    },
  };

  renderSkeletons();
  refresh();
})();
