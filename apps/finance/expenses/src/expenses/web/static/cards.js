// The pages' cards, moved and resized as lo9i's Home's (its docs/page-cards.md): each grid names its layout (data-layout),
// and the months of the Bills page share one, so an asset's card is in the same place in all of them.
(() => {
  const laid = new Set();
  function lay() {
    for (const grid of document.querySelectorAll("[data-layout]")) {
      if (laid.has(grid.id)) continue;
      laid.add(grid.id);
      window.lo9i?.cards?.({ grid: `#${grid.id}`, key: grid.dataset.layout });
    }
  }
  lay();
  // Another filter may bring other months.
  document.addEventListener("htmx:load", lay);

  // Opened at one bill (bills/<id>), it's in view once the cards are in the user's places.
  const focused = document.querySelector(".row.focused");
  const grid = focused?.closest("[data-layout]");
  if (!grid) return;
  const show = () => requestAnimationFrame(() => focused.scrollIntoView({ block: "center" }));
  if (grid.dataset.lo9iCards !== "waiting") return show();
  new MutationObserver((_, watch) => {
    if (grid.dataset.lo9iCards === "waiting") return;
    watch.disconnect();
    show();
  }).observe(grid, { attributes: true, attributeFilter: ["data-lo9i-cards"] });
})();
