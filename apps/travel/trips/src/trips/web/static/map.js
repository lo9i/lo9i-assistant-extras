// The picked trip's map (_overview.html): its destinations, stays, places and airports, and a line for each flight. The
// places come with the page; the ones never looked up are asked for after (app.py's look_up), a few at a time.
(() => {
  const TILES = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
  const CREDIT = '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a>';
  // Clear of the buttons over the map.
  const POPUP = { autoPanPaddingTopLeft: [56, 56], autoPanPaddingBottomRight: [10, 10] };
  let map = null;

  // The way a plane goes: the great circle between two airports, as points. Its longitudes go on past 180° instead of
  // jumping to -180°, so a flight over the Pacific isn't drawn around the world.
  function flightPath(from, to) {
    const rad = Math.PI / 180;
    const vector = ({ lat, lon }) => [
      Math.cos(lat * rad) * Math.cos(lon * rad),
      Math.cos(lat * rad) * Math.sin(lon * rad),
      Math.sin(lat * rad),
    ];
    const [a, b] = [vector(from), vector(to)];
    const angle = Math.acos(Math.min(1, Math.max(-1, a[0] * b[0] + a[1] * b[1] + a[2] * b[2])));
    if (angle < 1e-6) return [[from.lat, from.lon]];
    const path = [];
    for (let i = 0; i <= 64; i++) {
      const [p, q] = [Math.sin((1 - i / 64) * angle), Math.sin((i / 64) * angle)];
      const [x, y, z] = a.map((v, k) => (p * v + q * b[k]) / Math.sin(angle));
      let lon = Math.atan2(y, x) / rad;
      const last = path.at(-1)?.[1] ?? from.lon;
      lon += 360 * Math.round((last - lon) / 360);
      path.push([Math.atan2(z, Math.hypot(x, y)) / rad, lon]);
    }
    return path;
  }

  // What a point or a flight says when it's picked, with what's known of the place (about.py) and its form.
  function card({ key, kind, title, label: name, detail, lines, edit, about }) {
    const box = label({ title: title ?? name, detail: detail === title ? "" : detail });
    const { edit: change, details } = document.getElementById("map").dataset;
    const line = (text, className = "") => text && box.append(Object.assign(document.createElement("div"), { textContent: text, className }));
    line(about?.what);
    lines.forEach((text) => line(text));
    line(about?.hours);
    line(about?.summary, "summary-short");
    const opens = (text, url) => {
      const button = Object.assign(document.createElement("button"), { type: "button", className: "small", textContent: text });
      button.onclick = () => htmx.ajax("GET", url, { target: "#panel", swap: "innerHTML" });
      box.append(button);
    };
    const trip = document.getElementById("trip").dataset.trip;
    if (["destination", "place", "spot"].includes(kind)) {
      opens(details, `trips/${encodeURIComponent(trip)}/about?key=${encodeURIComponent(key)}`);
    }
    if (edit) opens(change, edit);
    return box;
  }

  function label({ title, detail }) {
    const box = document.createElement("div");
    box.append(Object.assign(document.createElement("strong"), { textContent: title }));
    if (detail) box.append(Object.assign(document.createElement("div"), { textContent: detail }));
    return box;
  }

  // The whole trip, or only what's at the destination: all but the flights. Until one is picked, the destination when it
  // has places, which from as far as the flights are one dot.
  const NAMED = ["airport", "spot", "place"];
  let asked = null;
  // The day picked under the map: its date, "none" for what's saved without one, or null for all.
  let day = null;
  const dayOf = (point) => (point.kind === "place" || point.kind === "spot" ? (point.day ?? "none") : null);
  // The one the pointer is on in the calendar, shown until it leaves.
  let glanced = null;
  const isAway = (point) => (glanced ?? day) !== null && dayOf(point) !== null && dayOf(point) !== (glanced ?? day);
  const hasDay = (data, date) => data.points.some((p) => dayOf(p) === date) || data.routes.some((r) => r.day === date);
  // What's on the map by its key (places.py's trip_map): `show` goes there and says what it is, `light` marks it.
  const on = new Map();
  function look(data) {
    const bounds = L.latLngBounds([]);
    const there = data.points.filter((p) => p.kind !== "airport");
    const tabs = document.getElementById("map-view");
    tabs.hidden = !(there.length && data.routes.length);
    const view = asked ?? (there.some((p) => NAMED.includes(p.kind)) ? "there" : "all");
    for (const tab of tabs.children) tab.classList.toggle("active", tab.dataset.view === view);
    if (day !== null) {
      data.points.filter((p) => dayOf(p) === day).forEach((p) => bounds.extend([p.lat, p.lon]));
      // A day with only a flight is its way.
      if (!bounds.isValid()) data.routes.forEach((r, n) => r.day === day && data.paths[n].forEach((at) => bounds.extend(at)));
    }
    else if (view === "all" || tabs.hidden) data.bounds.forEach((point) => bounds.extend(point));
    else there.forEach((p) => bounds.extend([p.lat, p.lon]));
    // Not animated: Leaflet fails when the map is removed halfway, as picking another trip does.
    if (bounds.isValid()) map.fitBounds(bounds, { paddingTopLeft: [100, 40], paddingBottomRight: [60, 40], maxZoom: 13, animate: false });
  }

  function draw(layer, data) {
    layer.clearLayers();
    on.clear();
    data.bounds = [];
    // Where each airport is drawn: where its routes end, which past 180° is a turn of the world away from its own place.
    const ends = new Map();
    const end = (code, at) => {
      const known = ends.get(code) ?? [];
      if (!known.some((k) => Math.abs(k[1] - at[1]) < 1)) ends.set(code, [...known, at]);
    };
    data.paths = [];
    names = [];
    dots = [];
    ways = [];
    for (const route of data.routes) {
      // It goes on from where the flight before left its airport.
      const path = flightPath({ ...route.from, lon: ends.get(route.from.code)?.at(-1)[1] ?? route.from.lon }, route.to);
      const name = { title: route.label, detail: `${route.from.code} → ${route.to.code}` };
      const line = L.polyline(path, { className: "route-line", weight: 2 }).addTo(layer);
      // A wider one, unseen, is what the pointer finds.
      const reach = L.polyline(path, { className: "route-reach", weight: 16 }).addTo(layer);
      reach.bindTooltip(label(name), { sticky: true }).bindPopup(() => card({ ...route, detail: name.detail }), POPUP);
      add(route.key, reach, line, () => {
        map.fitBounds(path, { padding: [60, 60], animate: false });
        reach.openPopup(path[Math.floor(path.length / 2)]);
      });
      data.bounds.push(...path);
      data.paths.push(path);
      ways.push({ route, line });
      end(route.from.code, path[0]);
      end(route.to.code, path.at(-1));
    }
    for (const point of data.points) {
      const airport = point.kind === "airport";
      for (const at of (airport && ends.get(point.title)) || [[point.lat, point.lon]]) drawPoint(layer, point, at, data);
    }
    data.bounds.push(...dots.map((dot) => dot.at));
    nameDays(data);
    now = data;
    const told = toldDay;
    pickDay(data, hasDay(data, day) ? day : null);
    if (day === null) tellDay(told);
    mark();
  }

  // The days with something on the map, each with its color, to leave only one's places; they say which is which too.
  function nameDays(data) {
    const box = document.getElementById("map-days");
    const there = new Set(data.points.map(dayOf));
    const days = data.days.filter((d) => there.has(d.date));
    if (there.has("none")) days.push({ date: "none", label: box.dataset.none });
    box.hidden = !days.some((d) => d.date !== "none");
    box.replaceChildren(...[{ date: "", label: box.dataset.all }, ...days].map(({ date, label: text, color }) => {
      const chip = Object.assign(document.createElement("button"), { type: "button", className: "small" });
      chip.dataset.day = date;
      if (date) chip.append(Object.assign(document.createElement("i"), { className: color === undefined ? "" : `on-day-${color}` }));
      chip.append(text);
      return chip;
    }));
  }

  function pickDay(data, picked) {
    day = picked;
    map.closePopup();
    glanced = null;
    for (const chip of document.getElementById("map-days").children) chip.setAttribute("aria-pressed", String(chip.dataset.day === (day ?? "")));
    look(data);
    paintDay(data);
    tellDay(day === "none" ? null : day);
  }

  // Only the day's places, and its flight thicker.
  function paintDay(data) {
    for (const { point, pin } of dots) pin.getElement().classList.toggle("is-away", isAway(point));
    for (const { route, line } of ways) line.getElement()?.classList.toggle("is-day", route.day === (glanced ?? day));
    placeNames(data.paths);
  }

  // The calendar (_timeline.html): the day picked, there or under the map, is marked and says what's on it. One with
  // nothing on the map (when a check-in opens) only says it.
  let now = null;
  let toldDay = null;
  function tellDay(date) {
    toldDay = date;
    for (const cell of document.querySelectorAll("[data-on]")) cell.setAttribute("aria-pressed", String(cell.dataset.on === date));
    for (const about of document.querySelectorAll("[data-about-day]")) about.hidden = about.dataset.aboutDay !== date;
  }

  // What's on the day the pointer is on, beside it, and its places on the map, which stays where it is.
  let pointed = null;
  function glance(cell) {
    const date = cell?.dataset.on ?? null;
    if (date === pointed) return;
    pointed = date;
    const tip = document.getElementById("day-tip");
    if (tip) tip.hidden = !cell || date === toldDay;
    if (tip && !tip.hidden) {
      const about = document.querySelector(`[data-about-day="${date}"]`).cloneNode(true);
      about.hidden = false;
      about.removeAttribute("data-about-day");
      tip.replaceChildren(about);
      const [box, at] = [tip.parentElement.getBoundingClientRect(), cell.getBoundingClientRect()];
      const left = at.left - box.left + at.width / 2 - tip.offsetWidth / 2;
      tip.style.left = `${Math.max(8, Math.min(left, box.width - tip.offsetWidth - 8))}px`;
      tip.style.top = `${at.bottom - box.top + 6}px`;
    }
    if (!map || !now) return;
    glanced = date && hasDay(now, date) ? date : null;
    paintDay(now);
  }

  // Lucide's map-pin (_macros.html's 'place'), filled, for the saved and planned places: its tip is the exact place, and
  // its head, which its name goes beside, is `up` from there (app.css has its size).
  const PIN = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M20 10c0 4.993-5.539 10.193-7.399 11.799a1 1 0 0 1-1.202 0C9.539 20.193 4 14.993 4 10a8 8 0 0 1 16 0"/><circle cx="12" cy="10" r="3"/></svg>';
  const HEAD = { up: 14, size: 19 };

  // A pin for a saved or planned place, with its name; for the rest a dot, its middle at the exact place, an airport's
  // with its code (placeNames).
  function drawPoint(layer, point, at, data) {
    const airport = point.kind === "airport";
    const named = NAMED.includes(point.kind);
    const name = Object.assign(document.createElement("span"), { className: "name", textContent: point.title });
    const pinned = named && !airport;
    const anchor = pinned ? [0, -HEAD.up - 8] : [0, 0];
    const color = data.days.find((d) => d.date === point.day)?.color;
    const className = `pin kind-${point.kind}${pinned ? " is-pin" : ""}${color === undefined ? "" : ` on-day-${color}`}`;
    const icon = L.divIcon({ className, iconSize: null, html: named ? name : "", popupAnchor: anchor, tooltipAnchor: anchor });
    const pin = L.marker(at, { icon, alt: point.title, zIndexOffset: airport ? 500 : 0 }).addTo(layer);
    if (pinned) pin.getElement().insertAdjacentHTML("afterbegin", PIN);
    pin.bindTooltip(label(point)).bindPopup(() => card(point), POPUP);
    const close = airport || point.kind === "destination" ? 11 : 15;
    const show = () => {
      if (isAway(point)) pickDay(data, null);
      map.setView(at, Math.max(map.getZoom(), close), { animate: false });
      pin.openPopup();
    };
    add(point.key, pin, pin, show);
    // A saved place put on a day: its own row shows the day's.
    if (point.also) on.set(point.also, on.get(point.key));
    const { up, size } = pinned ? HEAD : { up: 0, size: pin.getElement().offsetWidth };
    dots.push({ at, up, size, point, pin });
    if (named) names.push({ point, at, up, el: name, always: airport, gap: pinned ? 12 : 8 });
  }

  // Each name goes against its dot, on the side where it covers the least: another name, a dot, then a route. An airport's
  // is always there; a place's isn't where it'd cover another. Again at every zoom, since what's near changes.
  let names = [];
  let dots = [];
  // Each flight's line.
  let ways = [];
  function placeNames(paths) {
    const spot = (at, up = 0) => map.latLngToContainerPoint(at).subtract([0, up]);
    const size = map.getSize();
    const taken = [];
    const around = dots.filter((dot) => !isAway(dot.point)).map(({ at, up, size }) => ({ ...spot(at, up), r: size / 2 }));
    // The routes near the airports, a point every few pixels.
    const lines = [];
    for (const path of paths) {
      for (const [from, next] of [[path[0], path[1]], [path.at(-1), path.at(-2)]]) {
        if (!next) continue;
        const [a, b] = [spot(from), spot(next)];
        const long = a.distanceTo(b) || 1;
        for (let d = 8; d < 64; d += 4) lines.push({ x: a.x + ((b.x - a.x) * d) / long, y: a.y + ((b.y - a.y) * d) / long });
      }
    }
    for (const { at, up, gap: GAP, el, always } of names.filter((name) => !isAway(name.point)).sort((a, b) => b.always - a.always)) {
      const [p, w, h] = [spot(at, up), el.offsetWidth, el.offsetHeight];
      const sides = [
        [GAP, -h / 2], [-GAP - w, -h / 2], [-w / 2, GAP], [-w / 2, -GAP - h],
        [GAP - 2, GAP - 2], [GAP - 2, 2 - GAP - h], [2 - GAP - w, GAP - 2], [2 - GAP - w, 2 - GAP - h],
      ];
      let best = null;
      for (const [dx, dy] of sides) {
        const box = { x: p.x + dx, y: p.y + dy, w, h };
        const covers = ({ x, y, r = 0 }) => x + r > box.x && x - r < box.x + w && y + r > box.y && y - r < box.y + h;
        const over = taken.filter((o) => box.x < o.x + o.w + 2 && o.x < box.x + w + 2 && box.y < o.y + o.h + 2 && o.y < box.y + h + 2);
        const out = box.x < 0 || box.y < 0 || box.x + w > size.x || box.y + h > size.y;
        const cost = over.length * 1000 + around.filter(covers).length * 200 + out * 100 + lines.filter(covers).length;
        if (!best || cost < best.cost) best = { cost, box, dx, dy, over: over.length > 0 };
      }
      el.style.visibility = best.over && !always ? "hidden" : "";
      if (best.over && !always) continue;
      taken.push(best.box);
      el.style.transform = `translate(${best.dx}px, ${best.dy}px)`;
    }
  }

  // `picked` takes the pointer; `drawn` is what's seen. What's under the pointer lights up in the lists too.
  function add(key, picked, drawn, show) {
    const light = (lit) => drawn.getElement()?.classList.toggle("lit", lit);
    on.set(key, { show, light });
    picked.on("mouseover", () => lightAll(key));
    picked.on("mouseout", () => lightAll(null));
    picked.on("popupopen", () => picked.closeTooltip());
  }

  let lit = null;
  function lightAll(key) {
    if (key === lit) return;
    on.get(lit)?.light(false);
    on.get(key)?.light(true);
    lit = key;
    for (const el of document.querySelectorAll("[data-key]")) el.classList.toggle("lit", !!key && el.dataset.key === key);
  }

  // Only what's on the map offers to be shown there.
  function mark() {
    for (const el of document.querySelectorAll("[data-locate]")) el.classList.toggle("off-map", !on.has(el.dataset.locate));
  }

  // The time in each place, now.
  function tick() {
    for (const el of document.querySelectorAll("[data-clock]")) {
      const time = new Date().toLocaleTimeString("en-GB", { timeZone: el.dataset.clock, hour: "2-digit", minute: "2-digit" });
      el.textContent = ` · ${el.dataset.says.replace("{time}", time)}`;
    }
  }

  document.body.addEventListener("click", (e) => {
    const cell = e.target.closest?.("[data-on]");
    if (cell) {
      // Again on the one picked, all of them.
      const date = cell.dataset.on === toldDay ? null : cell.dataset.on;
      if (map && now) pickDay(now, date && hasDay(now, date) ? date : null);
      tellDay(date);
      document.getElementById("day-tip").hidden = true;
      return;
    }
    const key = e.target.closest?.("[data-locate]")?.dataset.locate;
    if (!on.has(key)) return;
    document.getElementById("map").scrollIntoView({ block: "nearest" });
    on.get(key).show();
  });
  const points = matchMedia("(hover: hover)");
  document.body.addEventListener("mouseover", (e) => {
    if (points.matches) glance(e.target.closest?.("[data-on]"));
    if (!e.target.closest?.("#map")) lightAll(e.target.closest?.("[data-key]")?.dataset.key || null);
  });

  function start() {
    tick();
    mark();
    const box = document.getElementById("map");
    if (!box || box.dataset.drawn) return;
    box.dataset.drawn = "1";
    map?.remove();
    map = now = pointed = glanced = null;
    tellDay(null);
    on.clear();
    lit = null;
    mark();
    const note = document.getElementById("map-note");
    const trip = document.getElementById("trip").dataset.trip;
    let data = JSON.parse(document.getElementById("map-data").textContent);
    const say = () => {
      if (data.pending) note.textContent = note.dataset.looking;
      else if (data.missing.length) note.textContent = note.dataset.missing.replace("{names}", data.missing.join(", "));
      else if (data.points.length) note.textContent = "";
    };
    say();
    if (box.hidden) return;
    // The page scrolls over it until it's clicked; its buttons, a double click and two fingers always zoom.
    map = L.map(box, { scrollWheelZoom: false, worldCopyJump: false, attributionControl: false }).setView([0, 0], 2);
    L.control.attribution({ prefix: false }).addTo(map);
    L.tileLayer(TILES, { maxZoom: 19, attribution: CREDIT }).addTo(map);
    map.on("click popupopen", () => map.scrollWheelZoom.enable());
    box.onmouseleave = () => map.scrollWheelZoom.disable();
    const layer = L.layerGroup().addTo(map);
    asked = day = null;
    document.getElementById("map-view").onclick = (e) => {
      if (!e.target.dataset.view) return;
      asked = e.target.dataset.view;
      pickDay(data, null);
    };
    document.getElementById("map-days").onclick = (e) => {
      const chip = e.target.closest("[data-day]");
      // Again on the one picked, all of them.
      if (chip) pickDay(data, chip.dataset.day === day ? null : chip.dataset.day || null);
    };
    document.getElementById("map-size").onclick = (e) => {
      e.currentTarget.setAttribute("aria-pressed", box.classList.toggle("tall"));
      map.invalidateSize({ animate: false });
      look(data);
    };
    map.on("zoomend", () => placeNames(data.paths ?? []));
    draw(layer, data);
    // Its box may take its size after it's drawn (the app's frame opening, a window resized).
    // One made wider or narrower (its card resized) shows the trip whole again.
    let width = box.clientWidth;
    new ResizeObserver(() => {
      if (!box.isConnected || !map) return;
      map.invalidateSize({ animate: false });
      if (box.clientWidth === width) return;
      width = box.clientWidth;
      look(data);
      placeNames(data.paths ?? []);
    }).observe(box);

    (async () => {
      const looked = data.pending;
      while (data.pending && box.isConnected) {
        try {
          const answer = await fetch(`trips/${encodeURIComponent(trip)}/map`, {
            headers: { "X-Trips-Language": document.documentElement.lang },
          });
          if (!answer.ok) throw new Error();
          data = await answer.json();
        } catch {
          note.textContent = note.dataset.offline;
          return;
        }
        if (!box.isConnected) return;
        draw(layer, data);
        say();
      }
      // The weather, the rates and the drive to the airport are read once the places are known (app.py's `fresh`), and
      // which place each night is in takes where they are too.
      const url = `trips/${encodeURIComponent(trip)}`;
      const ask = async (path) => {
        const answer = await fetch(`${url}/${path}`, { headers: { "X-Trips-Language": document.documentElement.lang } });
        if (!answer.ok) throw new Error();
        return answer.json();
      };
      let changed = false;
      try {
        ({ changed } = await ask("fresh"));
        if (changed) data = await ask("map");
      } catch {
        // It's shown as it was, and asked for again the next time.
      }
      // Nobody waits for it: what to visit in its towns is there when it's opened (sights.py).
      fetch(`${url}/prepare`, { method: "POST", headers: { "X-Trips-Language": document.documentElement.lang } }).catch(() => {});
      if (!box.isConnected || !(looked || changed)) return;
      if (changed) draw(layer, data);
      await htmx.ajax("GET", url, { target: "#stays", select: "#stays", swap: "outerHTML" });
      // Not under what's being typed or picked.
      const busy = document.getElementById("parts")?.contains(document.activeElement);
      if (box.isConnected && !busy) await drawOthers(url);
    })();
  }

  // The cards but the map's, which is drawn already, as they are now: one may have come or gone (the to-dos).
  async function drawOthers(url) {
    const answer = await fetch(url, { headers: { "X-Trips-Language": document.documentElement.lang } });
    if (!answer.ok) return;
    const page = new DOMParser().parseFromString(await answer.text(), "text/html");
    const parts = document.getElementById("parts");
    const drawn = page.getElementById("parts");
    if (!parts || !drawn || page.getElementById("trip").dataset.trip !== document.getElementById("trip").dataset.trip) return;
    for (const old of parts.querySelectorAll(":scope > [data-card]:not(#overview)")) old.remove();
    const cards = [...drawn.querySelectorAll(":scope > [data-card]:not(#overview)")].map((card) => document.adoptNode(card));
    parts.append(...cards);
    cards.forEach((card) => htmx.process(card));
    nameCountries();
    mark();
    tellDay(toldDay);
  }

  // Countries by their name in the page's language, sorted by it where they're picked from.
  const countries = new Intl.DisplayNames([document.documentElement.lang], { type: "region" });
  function nameCountries() {
    for (const el of document.querySelectorAll("[data-country]")) el.textContent = countries.of(el.dataset.country);
    for (const select of document.querySelectorAll("[data-countries]:not([data-named])")) {
      select.dataset.named = "1";
      const options = [...select.options].slice(1);
      for (const option of options) option.textContent = countries.of(option.value);
      select.append(...options.sort((a, b) => a.textContent.localeCompare(b.textContent)));
    }
  }

  // Where the place in the popup's form is (_itinerary_form.html), to see it's the one meant before it's saved.
  let small = null;
  function showPlace() {
    const box = document.getElementById("place-map");
    if (small && small.getContainer() !== box) {
      small.remove();
      small = null;
    }
    if (!box) return;
    const { lat, lon } = box.closest("form").elements;
    box.hidden = !lat.value;
    if (box.hidden) return;
    const at = [Number(lat.value), Number(lon.value)];
    if (!small) {
      small = L.map(box, { zoomControl: false, scrollWheelZoom: false, attributionControl: false });
      L.control.attribution({ prefix: false }).addTo(small);
      L.tileLayer(TILES, { maxZoom: 19, attribution: CREDIT }).addTo(small);
      small.pin = L.marker(at, { icon: L.divIcon({ className: "pin kind-place is-pin", iconSize: null, html: PIN }), interactive: false, keyboard: false }).addTo(small);
    }
    small.invalidateSize({ animate: false });
    small.pin.setLatLng(at);
    small.setView(at, 9, { animate: false });
  }
  document.body.addEventListener("trips:placed", showPlace);
  document.body.addEventListener("htmx:afterSettle", showPlace);

  document.body.addEventListener("htmx:afterSettle", nameCountries);
  nameCountries();
  document.body.addEventListener("htmx:afterSettle", start);
  setInterval(tick, 15000);
  start();
})();
