// Opened at one bill (bills/<id>), it's in view once lo9i's cards.js put its card in the user's places.
(() => {
  const focused = document.querySelector(".row.focused");
  const grid = focused?.closest("[data-cards]");
  if (!grid) return;
  const show = () => requestAnimationFrame(() => focused.scrollIntoView({ block: "center" }));
  if (grid.dataset.lo9iCards !== "waiting") return show();
  new MutationObserver((_, watch) => {
    if (grid.dataset.lo9iCards === "waiting") return;
    watch.disconnect();
    show();
  }).observe(grid, { attributes: true, attributeFilter: ["data-lo9i-cards"] });
})();
