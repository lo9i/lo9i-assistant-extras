// Opened at one bill (bills/<id>), it's in view once lo9i put its card in the user's places (its /_lo9i/card.js, whose grid
// is `waiting` until then).
(() => {
  const focused = document.querySelector(".row.focused");
  const grid = focused?.closest("lo9i-cards");
  if (!grid) return;
  const show = () => requestAnimationFrame(() => focused.scrollIntoView({ block: "center" }));
  if (!grid.hasAttribute("waiting")) return show();
  new MutationObserver((_, watch) => {
    if (grid.hasAttribute("waiting")) return;
    watch.disconnect();
    show();
  }).observe(grid, { attributes: true, attributeFilter: ["waiting"] });
})();
