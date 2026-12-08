// The Ask card (lo9i's docs/ask-card.md): a question about what the page shows goes to the assistant, in this page's
// own conversation, with what each part of the page says it shows (window.radar.context).
(() => {
  const slot = document.getElementById("ask");
  // A lo9i from before the card has no /_lo9i/ask-card.js: the page goes on without it.
  if (!slot || !window.lo9i?.mountAskCard) return;
  window.lo9i.mountAskCard(slot, {
    getContext: () =>
      Object.values(window.radar.context)
        .map((describe) => describe())
        .filter(Boolean)
        .join("\n"),
  });
})();
