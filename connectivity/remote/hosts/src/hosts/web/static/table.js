// The hosts table, as the app's list-and-details pages: the search box keeps the rows that have its words, a
// column's header sorts by it (again to reverse it), clicking a row shows its host on the right (its details,
// from app.py's details, and its name in the address, so a reload keeps it), and double-clicking it opens its
// terminal in a new tab. Once the page shows, every host is checked again: each row comes over one WebSocket as
// its check ends (app.py's statuses), the search and the order are applied again to it, and the details read
// again when it's the host shown. Cells also come in again from htmx (a tunnel switched).
(() => {
  const table = document.getElementById("hosts");
  if (!table) return;
  const body = table.tBodies[0];
  const search = document.getElementById("filter");
  const none = body.querySelector(".no-match");
  let order = null; // { column, direction }
  let picked = document.querySelector("[data-details]")?.dataset.details ?? null;

  const rows = () => [...body.rows].filter((row) => row !== none);
  const value = (row, column) => row.cells[column]?.dataset.value ?? row.cells[column]?.textContent.trim() ?? "";

  function filter() {
    const words = search.value.toLowerCase().split(/\s+/).filter(Boolean);
    let shown = 0;
    for (const row of rows()) {
      const text = row.textContent.toLowerCase();
      row.hidden = !words.every((word) => text.includes(word));
      if (!row.hidden) shown++;
    }
    none.hidden = shown > 0;
  }

  function sort() {
    if (!order) return;
    const { column, direction } = order;
    const sorted = rows().sort(
      (a, b) => direction * value(a, column).localeCompare(value(b, column), undefined, { numeric: true }),
    );
    for (const row of sorted) body.insertBefore(row, none);
  }

  for (const header of table.querySelectorAll("th[data-sort]")) {
    header.addEventListener("click", () => {
      const column = header.cellIndex;
      order = { column, direction: order?.column === column ? -order.direction : 1 };
      for (const other of table.tHead.rows[0].cells) other.removeAttribute("aria-sort");
      header.setAttribute("aria-sort", order.direction > 0 ? "ascending" : "descending");
      sort();
    });
  }

  function mark() {
    for (const row of rows()) row.classList.toggle("selected", row.dataset.host === picked);
  }

  function show(host) {
    const path = `hosts/${encodeURIComponent(host)}/details`;
    // Its cards say themselves whose place they take (hx-swap-oob).
    htmx.ajax("GET", path, { target: document.body, swap: "none" });
  }

  function pick(host) {
    picked = host;
    mark();
    show(host);
    showsHost(host, true);
    const url = new URL(location.href);
    url.searchParams.set("host", host);
    history.replaceState(null, "", url);
  }

  // The row clicked, unless it was something of its own (a link, a field).
  const clicked = (event) => (event.target.closest("a, input") ? null : event.target.closest("tr[data-host]"));

  // The first click of a double-click picks the host, the second doesn't read it again (detail counts the clicks),
  // and the double-click opens its terminal as the details' Terminal does, unless it's offline (_row.html).
  body.addEventListener("click", (event) => {
    const row = clicked(event);
    if (row && event.detail < 2) pick(row.dataset.host);
  });
  body.addEventListener("mousedown", (event) => {
    if (event.detail > 1 && clicked(event)) event.preventDefault(); // Not selecting the word double-clicked.
  });
  body.addEventListener("dblclick", (event) => {
    const terminal = clicked(event)?.dataset.terminal;
    if (terminal) window.open(terminal, "_blank", "noopener");
  });

  function replace(host, html) {
    const row = body.querySelector(`tr[data-host="${CSS.escape(host)}"]`);
    const template = document.createElement("template");
    template.innerHTML = html.trim();
    const fresh = template.content.firstElementChild;
    if (!row || !fresh) return;
    row.replaceWith(fresh);
    htmx.process(fresh);
    mark();
    filter();
    sort();
    if (host === picked) show(host);
  }

  let socket = null;
  function check() {
    socket?.close();
    const url = new URL(`statuses${location.search}`, document.baseURI);
    url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
    const current = (socket = new WebSocket(url));
    current.addEventListener("message", (event) => {
      const { host, html } = JSON.parse(event.data);
      replace(host, html);
    });
    // Without the socket (it couldn't open, or closed early), a row still checking asks for itself.
    current.addEventListener("close", () => {
      if (current !== socket) return;
      for (const row of body.querySelectorAll("tr[data-checking]")) {
        const path = `hosts/${encodeURIComponent(row.dataset.host)}/row`;
        htmx.ajax("GET", path, { target: row, swap: "outerHTML" });
      }
    });
  }

  // Check again: every row says it's checking, and comes again as its check ends.
  function recheck() {
    for (const row of rows()) {
      row.setAttribute("data-checking", "");
      row.cells[2].innerHTML = '<span class="faint">Checking…</span>';
      row.cells[2].dataset.value = "2";
      if (row.cells[3]) row.cells[3].innerHTML = '<span class="faint">…</span>';
    }
    check();
  }
  document.getElementById("recheck")?.addEventListener("click", recheck);

  search.addEventListener("input", filter);
  mark();
  // One the address names was opened; the first, picked with none named, only shows.
  showsHost(picked, picked !== null && picked === new URLSearchParams(location.search).get("host"));
  check();
  document.body.addEventListener("htmx:afterSettle", () => {
    filter();
    sort();
  });
})();
