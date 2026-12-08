// The devices on the network, on the Wi-Fi page (web/app.py's /api/devices): listed once the first scan is done and
// on Refresh, never on a timer (a sweep of the subnet is heavier than a scan), and not while a stability test runs,
// whose numbers it would skew. Skeletons the first time; a refresh keeps the list under a sweep, as a scan does.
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
    },
  };
  const T = TEXT[language];
  const $ = (id) => document.getElementById(id);
  const card = $("devices");
  const button = $("devices-button");
  $("devices-title").textContent = T.title;
  button.textContent = T.refresh;

  let found = null;
  let loading = false;
  let testing = false;

  function skeletons() {
    $("devices-count").replaceChildren(bone("4.5rem"));
    $("devices-list").replaceChildren(
      ...["40%", "28%", "52%", "34%", "46%", "30%"].map((w) =>
        el(
          "li",
          {},
          el("div", { class: "device" }, el("div", { class: "device-name" }, bone(w)), bone("6rem"), bone("5rem"), bone("7.5rem")),
        ),
      ),
    );
  }

  function render() {
    if (!found) return;
    $("devices-count").textContent = T.count(found.devices.length);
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
            el("div", { class: "device-name" }, el("span", { class: `label${d.name ? "" : " unnamed"}`, text: d.name || T.unnamed }), ...badges),
            el("span", { class: "device-ip", text: d.ip }),
            el("span", { class: `device-vendor${d.private_mac ? " private" : ""}`, text: d.private_mac ? T.private : d.vendor || "–" }),
            el("span", { class: "device-mac", text: d.mac || "–" }),
          ),
        );
      }),
    );
    $("devices-note").textContent = testing ? T.testing : found.capped ? `${T.capped} ${T.note}` : T.note;
  }

  async function load() {
    if (loading || testing) return;
    loading = true;
    button.disabled = true;
    if (!found) skeletons();
    card.classList.add("loading");
    try {
      const response = await fetch("api/devices", { cache: "no-store" });
      const answer = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(answer.error || T.failed);
      found = answer;
    } catch (error) {
      say(error.message || T.failed, true);
      if (!found) {
        $("devices-list").replaceChildren();
        $("devices-count").textContent = "";
      }
    }
    loading = false;
    card.classList.remove("loading");
    button.disabled = testing;
    render();
  }

  button.addEventListener("click", load);
  document.addEventListener("radar:testing", (e) => {
    testing = e.detail;
    button.disabled = testing || loading;
    render();
    if (testing && !found) $("devices-note").textContent = T.testing;
    // Opened during a test: the list comes after it.
    if (!testing && !found && started) load();
  });
  // On opening: once the first scan is done, so the two don't run at once; a little later if it never comes.
  skeletons();
  let started = false;
  const start = () => !started && ((started = true), load());
  document.addEventListener("radar:ready", start, { once: true });
  setTimeout(start, 15000);
})();
