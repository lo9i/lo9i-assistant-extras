// The devices on the network, on the Wi-Fi page (web/app.py's /api/devices/stream): listed as the page opens (beside
// its first scan, which doesn't disturb it) and on Refresh, never on a timer (a sweep of the subnet is heavier than a
// scan), and not while a stability test runs, whose numbers it would skew. While it runs, a bar and a line say how far
// it is (pings sent, then names), and the devices found so far show as they answer, their Bonjour names at the end.
(() => {
  const { language, el, bone, say } = window.radar;
  const TEXT = {
    en: {
      title: "Devices",
      refresh: "Refresh",
      count: (n) => (n === 1 ? "1 device" : `${n} devices`),
      router: "Router",
      thisMac: "This Mac",
      private: "Private address",
      unnamed: "No name",
      capped: "The subnet is larger than a /24: only the /24 around this Mac was checked.",
      note: "Devices asleep or offline may be missing.",
      testing: "Paused during the stability test.",
      failed: "The devices couldn't be listed.",
      starting: "Starting…",
      pinging: (done, total) => `Pinging ${done}/${total}`,
      names: "Reading names…",
      soFar: (n) => (n === 1 ? "1 so far" : `${n} so far`),
    },
    es: {
      title: "Dispositivos",
      refresh: "Actualizar",
      count: (n) => (n === 1 ? "1 dispositivo" : `${n} dispositivos`),
      router: "Router",
      thisMac: "Esta Mac",
      private: "Dirección privada",
      unnamed: "Sin nombre",
      capped: "La subred es mayor que una /24: solo se revisó la /24 alrededor de esta Mac.",
      note: "Pueden faltar dispositivos dormidos o apagados.",
      testing: "En pausa durante la prueba de estabilidad.",
      failed: "No se pudieron listar los dispositivos.",
      starting: "Iniciando…",
      pinging: (done, total) => `Haciendo ping ${done}/${total}`,
      names: "Leyendo nombres…",
      soFar: (n) => `${n} por ahora`,
    },
  };
  const T = TEXT[language];
  const $ = (id) => document.getElementById(id);
  const card = $("devices");
  const button = $("devices-button");
  $("devices-title").textContent = T.title;
  button.textContent = T.refresh;

  let found = null;
  // Found so far, while a listing runs: shown until the whole list comes.
  let partial = false;
  let loading = false;
  let testing = false;

  const skeletonRows = (widths) =>
    widths.map((w) =>
        el(
          "li",
          {},
          el("div", { class: "device" }, el("div", { class: "device-name" }, bone(w)), bone("6rem"), bone("5rem"), bone("7.5rem")),
        ),
    );

  function skeletons() {
    $("devices-count").replaceChildren(bone("4.5rem"));
    $("devices-list").replaceChildren(...skeletonRows(["40%", "28%", "52%", "34%", "46%", "30%"]));
  }

  function render() {
    if (!found) return;
    $("devices-count").textContent = partial ? T.soFar(found.devices.length) : T.count(found.devices.length);
    $("devices-list").replaceChildren(
      ...found.devices.map((d) => {
        const badges = [];
        if (d.router) badges.push(el("span", { class: "pill pill--accent", text: T.router }));
        if (d.this_mac) badges.push(el("span", { class: "pill pill--accent", text: T.thisMac }));
        const title = [d.name, ...(d.other_names || [])].filter(Boolean).join(" · ");
        return el(
          "li",
          {},
          el(
            "div",
            { class: "device", title },
            el(
              "div",
              { class: "device-name" },
              // Its Bonjour name may still come: a placeholder rather than "No name" while the listing runs.
              d.name || !partial ? el("span", { class: `label${d.name ? "" : " unnamed"}`, text: d.name || T.unnamed }) : bone("40%"),
              ...badges,
            ),
            el("span", { class: "device-ip", text: d.ip }),
            el("span", { class: `device-vendor${d.private_mac ? " private" : ""}`, text: d.private_mac ? T.private : d.vendor || "–" }),
            el("span", { class: "device-mac", text: d.mac || "–" }),
          ),
        );
      }),
      ...(partial ? skeletonRows(["36%", "48%"]) : []),
    );
    $("devices-note").textContent = partial ? "" : testing ? T.testing : found.capped ? `${T.capped} ${T.note}` : T.note;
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

  function load() {
    if (loading || testing) return;
    loading = true;
    button.disabled = true;
    if (!found) skeletons();
    card.classList.add("loading");
    showProgress({ phase: "start" });
    const source = new EventSource("api/devices/stream");
    const finish = (message) => {
      source.close();
      if (message) {
        say(message, true);
        if (!found) {
          $("devices-list").replaceChildren();
          $("devices-count").textContent = "";
        }
      }
      loading = false;
      partial = false;
      card.classList.remove("loading");
      showProgress(null);
      button.disabled = testing;
      render();
    };
    source.onmessage = (e) => {
      const event = JSON.parse(e.data);
      if (event.type === "progress") showProgress(event);
      else if (event.type === "devices") {
        // A refresh keeps the full list until the new one is complete; the first listing fills in as it goes.
        if (event.partial && found && !partial) return;
        found = event;
        partial = event.partial;
        if (!event.partial) finish();
        else render();
      } else if (event.type === "error") finish(event.message || T.failed);
    };
    source.onerror = () => loading && finish(T.failed);
  }

  button.addEventListener("click", load);
  document.addEventListener("radar:testing", (e) => {
    testing = e.detail;
    button.disabled = testing || loading;
    render();
    if (testing && !found) $("devices-note").textContent = T.testing;
    // Opened during a test: the list comes after it.
    if (!testing && !found) load();
  });
  // On opening, at once: beside the first scan, which doesn't disturb it (both found everything they find alone).
  skeletons();
  load();
})();
