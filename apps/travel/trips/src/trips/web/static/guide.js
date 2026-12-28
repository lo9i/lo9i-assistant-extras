// What to visit in a town (_sights.html): the chips leave a category's cards, and a click on a card opens it whole.
document.body.addEventListener("click", (e) => {
  const chip = e.target.closest?.("[data-show]");
  if (chip) {
    const { show } = chip.dataset;
    for (const other of chip.parentElement.children) other.setAttribute("aria-pressed", String(other === chip));
    const list = chip.closest(".guide").querySelector(".sights");
    for (const card of list.children) {
      card.hidden = !!show && (show === "top" ? !("top" in card.dataset) : card.dataset.category !== show);
    }
    list.scrollTop = 0;
    return;
  }
  const card = e.target.closest?.(".sight");
  // Its links and its plus do their own; text being selected isn't a click.
  if (!card || e.target.closest("a, .add") || String(getSelection())) return;
  card.querySelector(".open").setAttribute("aria-expanded", String(card.classList.toggle("is-open")));
});
