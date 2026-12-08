// The devices on the network, on the Wi-Fi page. As the page opens, those kept for the network the Mac is on show at
// once (web/app.py's /api/devices/cached, devices_cache.py), with when they were listed; a listing then runs in the
// background (/api/devices/stream), with a bar and a line saying how far it is, and updates the rows in place: new
// devices appear as they answer, and at the end those that didn't answer stay, dimmed as offline with when they were
// last seen (until unseen for 7 days). Skeletons only for a network never listed. When the Mac moves to another
// network, that network's devices show, and a listing starts. A listing also runs on Refresh, never on a timer (a
// sweep of the subnet is heavier than a scan), and never while a stability test runs, whose numbers it would skew.
(() => {
  const { language, el, bone, say } = window.radar;
  const TEXT = {
    en: {
      title: "Devices",
      refresh: "Refresh",
      count: (n) => (n === 1 ? "1 device" : `${n} devices`),
      offlineCount: (n) => `${n} offline`,
      router: "Router",
      thisMac: "This Mac",
      private: "Private address",
      unnamed: "No name",
      capped: "The subnet is larger than a /24: only the /24 around this Mac was checked.",
      note: "Devices asleep or off show as offline, for 7 days after they were last seen.",
      testing: "Paused during the stability test.",
      failed: "The devices couldn't be listed.",
      starting: "Starting…",
      pinging: (done, total) => `Pinging ${done}/${total}`,
      names: "Reading names…",
      soFar: (n) => (n === 1 ? "1 so far" : `${n} so far`),
      asOf: (when) => `as of ${when}`,
      offline: "Offline",
      seen: (ago) => `last seen ${ago}`,
      ago: (minutes) =>
        minutes < 60 ? `${Math.max(1, minutes)} min ago` : minutes < 2880 ? `${Math.round(minutes / 60)} h ago` : `${Math.round(minutes / 1440)} days ago`,
    },
    es: {
      title: "Dispositivos",
      refresh: "Actualizar",
      count: (n) => (n === 1 ? "1 dispositivo" : `${n} dispositivos`),
      offlineCount: (n) => (n === 1 ? "1 desconectado" : `${n} desconectados`),
      router: "Router",
      thisMac: "Esta Mac",
      private: "Dirección privada",
      unnamed: "Sin nombre",
      capped: "La subred es mayor que una /24: solo se revisó la /24 alrededor de esta Mac.",
      note: "Los dispositivos dormidos o apagados figuran como desconectados durante 7 días desde que se vieron por última vez.",
      testing: "En pausa durante la prueba de estabilidad.",
      failed: "No se pudieron listar los dispositivos.",
      starting: "Iniciando…",
      pinging: (done, total) => `Haciendo ping ${done}/${total}`,
      names: "Leyendo nombres…",
      soFar: (n) => `${n} por ahora`,
      asOf: (when) => `al ${when}`,
      offline: "Desconectado",
      seen: (ago) => `visto ${ago}`,
      ago: (minutes) =>
        minutes < 60 ? `hace ${Math.max(1, minutes)} min` : minutes < 2880 ? `hace ${Math.round(minutes / 60)} h` : `hace ${Math.round(minutes / 1440)} días`,
    },
  };
  const T = TEXT[language];
  const $ = (id) => document.getElementById(id);
  const card = $("devices");
  const button = $("devices-button");
  $("devices-title").textContent = T.title;
  button.textContent = T.refresh;

  // The rows shown, by device (its MAC, else its IP, as devices_cache.py knows them), and what's known of the list.
  let rows = null;
  let meta = {};
  // While a listing runs: those that answered so far, and whether the rows came from a listing before (cached).
  let running = false;
  let fromBefore = false;
  let testing = false;
  // The network shown, by the SSID the Mac is on (app.js's scans): another one shows that network's devices.
  let ssid;

  // For the Ask card (ask.js): the devices listed, in English for the assistant.
  window.radar.context.devices = () => {
    if (!rows) return "";
    const devices = [...rows.values()].sort(order);
    const online = devices.filter((d) => d.online !== false);
    const offline = devices.length - online.length;
    const listed = online.slice(0, 30).map((d) =>
      [d.name || "unnamed", d.ip, d.private_mac ? "private address" : d.vendor, d.router ? "router" : "", d.this_mac ? "this Mac" : ""]
        .filter(Boolean)
        .join(" "),
    );
    const still = running ? " (a listing is still running)" : "";
    return `${online.length} devices on the network${offline ? `, ${offline} seen before but offline` : ""}${still}: ${listed.join("; ")}.`;
  };

  const key = (d) => d.mac || `ip:${d.ip}`;
  const order = (a, b) =>
    !a.router - !b.router || !a.this_mac - !b.this_mac || a.ip.split(".").map(Number).reduce((n, p) => n * 256 + p, 0) - b.ip.split(".").map(Number).reduce((n, p) => n * 256 + p, 0);

  const skeletonRows = (widths) =>
    widths.map((w) =>
      el("li", {}, el("div", { class: "device" }, el("div", { class: "device-name" }, bone(w)), bone("6rem"), bone("5rem"), bone("7.5rem"))),
    );

  function skeletons() {
    $("devices-count").replaceChildren(bone("4.5rem"));
    $("devices-list").replaceChildren(...skeletonRows(["40%", "28%", "52%", "34%", "46%", "30%"]));
    $("devices-note").textContent = "";
  }

  const when = (seconds) => {
    const date = new Date(seconds * 1000);
    const today = date.toDateString() === new Date().toDateString();
    return new Intl.DateTimeFormat(language, today ? { timeStyle: "short" } : { dateStyle: "medium", timeStyle: "short" }).format(date);
  };

  function render() {
    if (!rows) return;
    const devices = [...rows.values()].sort(order);
    const offline = devices.filter((d) => d.online === false).length;
    const counted = running && !fromBefore ? T.soFar(devices.length) : T.count(devices.length - offline) + (offline ? ` · ${T.offlineCount(offline)}` : "");
    // A list from before, while the new one comes: said with when it was made.
    const stamp = running && fromBefore && meta.updated ? ` · ${T.asOf(when(meta.updated))}` : "";
    $("devices-count").textContent = counted + stamp;
    // The list scrolls inside its card (app.css): a refresh keeps where the user scrolled to.
    const list = $("devices-list");
    const scrolled = list.scrollTop;
    list.replaceChildren(
      ...devices.map((d) => {
        const badges = [];
        if (d.router) badges.push(el("span", { class: "pill pill--accent", text: T.router }));
        if (d.this_mac) badges.push(el("span", { class: "pill pill--accent", text: T.thisMac }));
        const away = d.online === false;
        if (away) badges.push(el("span", { class: "pill", text: T.offline }));
        const ago = away && d.last_seen ? T.seen(T.ago(Math.round((Date.now() / 1000 - d.last_seen) / 60))) : "";
        const title = [d.name, ...(d.other_names || []), ago].filter(Boolean).join(" · ");
        // A first listing's names may still come: a placeholder rather than "No name" while it runs.
        const waiting = running && !fromBefore && !d.name;
        return el(
          "li",
          { class: away ? "offline" : "" },
          el(
            "div",
            { class: "device", title },
            el(
              "div",
              { class: "device-name" },
              waiting ? bone("40%") : el("span", { class: `label${d.name ? "" : " unnamed"}`, text: d.name || T.unnamed }),
              ...badges,
            ),
            el("span", { class: "device-ip", text: d.ip }),
            el("span", {
              class: `device-vendor${d.private_mac || away ? " private" : ""}`,
              text: away && ago ? ago : d.private_mac ? T.private : d.vendor || "–",
            }),
            el("span", { class: "device-mac", text: d.mac || "–" }),
          ),
        );
      }),
      ...(running && !fromBefore ? skeletonRows(["36%", "48%"]) : []),
    );
    list.scrollTop = scrolled;
    $("devices-note").textContent = running ? "" : testing ? T.testing : meta.capped ? `${T.capped} ${T.note}` : T.note;
  }

  function showProgress(event) {
    const box = $("devices-progress");
    box.hidden = !event;
    if (!event) return;
    const ping = event.phase === "ping" && event.total;
    // The pings are most of the wait; names the rest.
    const share = event.phase === "names" ? 0.9 : ping ? 0.85 * (event.done / event.total) : 0.02;
    $("devices-bar").style.width = `${Math.round(Math.max(0.02, share) * 100)}%`;
    $("devices-progress-text").textContent = event.phase === "names" ? T.names : ping ? T.pinging(event.done, event.total) : T.starting;
  }

  // Those that answered so far, into the rows in place: a new device appears; a known one gets what's new of it,
  // keeping its name until the listing's names come.
  function upsert(devices) {
    for (const d of devices) {
      const old = rows.get(key(d));
      rows.set(key(d), { ...old, ...d, name: d.name || old?.name || null, online: true });
    }
  }

  function load() {
    if (running || testing) return;
    running = true;
    fromBefore = !!rows;
    if (rows) render();
    else skeletons();
    button.disabled = true;
    card.classList.add("loading");
    showProgress({ phase: "start" });
    const source = new EventSource("api/devices/stream");
    const finish = (message) => {
      source.close();
      running = false;
      card.classList.remove("loading");
      showProgress(null);
      button.disabled = testing;
      if (message) {
        say(message, true);
        if (!rows) {
          $("devices-list").replaceChildren();
          $("devices-count").textContent = "";
        }
      }
      render();
    };
    source.onmessage = (e) => {
      const event = JSON.parse(e.data);
      if (event.type === "progress") showProgress(event);
      else if (event.type === "devices") {
        rows = rows || new Map();
        if (event.partial) {
          upsert(event.devices);
          render();
          return;
        }
        // The whole list, merged with this network's earlier ones: those not answering now come offline.
        rows = new Map(event.devices.map((d) => [key(d), d]));
        meta = { updated: event.updated, capped: event.capped, network: event.network_key };
        finish();
      } else if (event.type === "error") finish(event.message || T.failed);
    };
    source.onerror = () => running && finish(T.failed);
  }

  // The devices kept for the network the Mac is on, at once; then a listing.
  async function open() {
    try {
      const response = await fetch("api/devices/cached", { cache: "no-store" });
      const answer = await response.json();
      if (response.ok && answer.devices) {
        rows = new Map(answer.devices.map((d) => [key(d), d]));
        meta = { updated: answer.updated, network: answer.network_key };
      } else rows = null;
    } catch {
      rows = null;
    }
    if (!rows) skeletons();
    load();
  }

  button.addEventListener("click", load);
  document.addEventListener("radar:testing", (e) => {
    testing = e.detail;
    button.disabled = testing || running;
    render();
    if (testing && !rows) $("devices-note").textContent = T.testing;
    // Opened during a test: the listing comes after it.
    if (!testing && !meta.updated) load();
  });
  // Another network: its devices, then a listing. (The same router's other SSIDs keep the same devices: the cache
  // knows networks by their router.)
  document.addEventListener("radar:state", (e) => {
    const now = e.detail?.interface?.ssid;
    if (ssid !== undefined && now && now !== ssid && !running && !testing) open();
    if (now) ssid = now;
  });
  open();
})();
