// Places suggested under a saved place's name (_spots_form.html) or an itinerary item's title or place (_itinerary_form.html) while
// it's typed (suggestions.py). The one picked, with the mouse or the arrows and Enter, fills in the form's fields and the
// exact place, until its address or place is changed by hand. `trips:placed` says it changed, for its map (map.js).
(() => {
  const SHORTEST = 3;
  // The field typed in last, while its form is there.
  let typed = null;
  const input = () => (typed?.isConnected ? typed : null);
  const list = () => document.getElementById("suggested");
  let found = [];
  let at = -1;
  let timer;
  let asking;

  function close() {
    clearTimeout(timer);
    asking?.abort();
    found = [];
    at = -1;
    if (!list() || !input()) return;
    list().hidden = true;
    list().replaceChildren();
    input().setAttribute("aria-expanded", "false");
    input().removeAttribute("aria-activedescendant");
  }

  function choose(n) {
    at = n;
    [...list().children].forEach((row, i) => {
      row.setAttribute("aria-selected", i === at);
      if (i === at) row.scrollIntoView({ block: "nearest" });
    });
    if (at < 0) input().removeAttribute("aria-activedescendant");
    else input().setAttribute("aria-activedescendant", `suggested-${at}`);
  }

  function show(places) {
    found = places;
    list().replaceChildren(
      ...places.map(({ name, address }, i) => {
        const row = Object.assign(document.createElement("li"), { id: `suggested-${i}` });
        row.setAttribute("role", "option");
        row.append(Object.assign(document.createElement("strong"), { textContent: name }));
        row.append(Object.assign(document.createElement("span"), { className: "text-caption", textContent: address }));
        row.onmousemove = () => at !== i && choose(i);
        // Before the field loses the focus, which closes the list.
        row.onmousedown = (e) => {
          e.preventDefault();
          pick(places[i]);
        };
        return row;
      }),
    );
    list().hidden = !places.length;
    input().setAttribute("aria-expanded", String(!!places.length));
    choose(-1);
  }

  function pick(place) {
    const { form } = input();
    const { title, wikidata } = form.elements;
    for (const field of ["name", "address", "place", "lat", "lon", "osm"]) {
      if (form.elements[field] && field in place) form.elements[field].value = place[field];
    }
    if (wikidata) wikidata.value = "";
    if (title && (input() === title || !title.value.trim())) title.value = place.name;
    form.querySelector("button[type=submit]").disabled = false;
    close();
    form.dispatchEvent(new Event("trips:placed", { bubbles: true }));
  }

  async function look(field) {
    asking = new AbortController();
    const { signal } = asking;
    try {
      const url = `${field.dataset.suggest}?q=${encodeURIComponent(field.value.trim())}`;
      const answer = await fetch(url, { signal });
      const places = answer.ok ? await answer.json() : [];
      if (!signal.aborted && field.isConnected && document.activeElement === field) show(places);
    } catch {
      // Typed on, or offline: the place can still be written by hand.
    }
  }

  document.body.addEventListener("input", (e) => {
    const { form, name } = e.target;
    if (!form?.querySelector("#panel [data-suggest]")) return;
    // The exact place is the address's; without one, the name's.
    if (name === "address" || name === "place" || (name === "name" && !form.elements.address?.value.trim())) {
      form.elements.lat.value = form.elements.lon.value = "";
      form.dispatchEvent(new Event("trips:placed", { bubbles: true }));
    }
    if (!e.target.matches("[data-suggest]")) return;
    close();
    typed = e.target;
    // Under the one typed in, when the form has two.
    typed.closest(".place-field")?.append(list());
    if (e.target.value.trim().length >= SHORTEST) timer = setTimeout(look, 300, e.target);
  });
  document.body.addEventListener("focusout", (e) => e.target === input() && close());
  // Before the popup hears Escape, and the form Enter.
  document.addEventListener(
    "keydown",
    (e) => {
      if (e.target !== input() || !found.length || e.isComposing) return;
      if (e.key === "ArrowDown") choose((at + 1) % found.length);
      else if (e.key === "ArrowUp") choose((at <= 0 ? found.length : at) - 1);
      else if (e.key === "Enter" && at >= 0) pick(found[at]);
      else if (e.key === "Escape") close();
      else return;
      e.preventDefault();
      e.stopPropagation();
    },
    true,
  );
})();
