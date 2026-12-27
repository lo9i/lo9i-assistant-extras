// The picked trip's map (_overview.html): its destinations, stays, places and airports, and a line for each flight. The
// places come with the page; the ones never looked up are asked for after (app.py's look_up), a few at a time.
(() => {
  const TILES = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
  const CREDIT = '© <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a>';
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

  function label({ title, detail }) {
    const box = document.createElement("div");
    box.append(Object.assign(document.createElement("strong"), { textContent: title }));
    if (detail) box.append(Object.assign(document.createElement("div"), { textContent: detail }));
    return box;
  }

  // The whole trip, or only what's at the destination: all but the flights.
  let view = "all";
  function look(data) {
    const bounds = L.latLngBounds([]);
    const there = data.points.filter((p) => p.kind !== "airport");
    const tabs = document.getElementById("map-view");
    tabs.hidden = !(there.length && data.routes.length);
    for (const tab of tabs.children) tab.classList.toggle("active", tab.dataset.view === view);
    if (view === "all" || tabs.hidden) data.bounds.forEach((point) => bounds.extend(point));
    else there.forEach((p) => bounds.extend([p.lat, p.lon]));
    // Not animated: Leaflet fails when the map is removed halfway, as picking another trip does.
    if (bounds.isValid()) map.fitBounds(bounds, { padding: [40, 40], maxZoom: 13, animate: false });
  }

  function draw(layer, data) {
    layer.clearLayers();
    data.bounds = [];
    // Where a route past 180° ends, its airport is shown there too.
    const ends = new Map();
    for (const route of data.routes) {
      const path = flightPath(route.from, route.to);
      const name = { title: route.label, detail: `${route.from.code} → ${route.to.code}` };
      L.polyline(path, { className: "route-line", weight: 2 }).bindTooltip(label(name), { sticky: true }).addTo(layer);
      data.bounds.push(...path);
      ends.set(route.to.code, path.at(-1));
    }
    for (const point of data.points) {
      const at = (point.kind === "airport" && ends.get(point.title)) || [point.lat, point.lon];
      const airport = point.kind === "airport";
      const icon = L.divIcon({ className: `pin kind-${point.kind}`, iconSize: null, html: airport ? point.title : "" });
      L.marker(at, { icon, alt: point.title, zIndexOffset: airport ? 0 : 500 }).bindTooltip(label(point)).addTo(layer);
      data.bounds.push(at);
    }
    look(data);
  }

  function start() {
    const box = document.getElementById("map");
    if (!box || box.dataset.drawn) return;
    box.dataset.drawn = "1";
    map?.remove();
    map = null;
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
    // The page scrolls over it; its buttons, a double click and two fingers zoom.
    map = L.map(box, { scrollWheelZoom: false, worldCopyJump: false, attributionControl: false }).setView([0, 0], 2);
    L.control.attribution({ prefix: false }).addTo(map);
    L.tileLayer(TILES, { maxZoom: 19, attribution: CREDIT }).addTo(map);
    const layer = L.layerGroup().addTo(map);
    view = "all";
    document.getElementById("map-view").onclick = (e) => {
      view = e.target.dataset.view ?? view;
      look(data);
    };
    draw(layer, data);
    // Its box may take its size after it's drawn (the app's frame opening, a window resized).
    new ResizeObserver(() => box.isConnected && map?.invalidateSize()).observe(box);

    (async () => {
      while (data.pending && box.isConnected) {
        try {
          const answer = await fetch(`trips/${encodeURIComponent(trip)}/map`);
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
    })();
  }

  document.body.addEventListener("htmx:afterSettle", start);
  start();
})();
