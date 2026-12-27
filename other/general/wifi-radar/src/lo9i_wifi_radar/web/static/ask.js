// lo9i's Ask card (its docs/ask-card.md), which lo9i draws at the page's edge: a question about what the page shows goes to
// the assistant, in this page's own conversation, with what each part of the page says it shows (window.radar.context).
(() => {
  // A lo9i from before this has no offerAsk: the page goes on without the card.
  const ask = window.lo9i?.offerAsk?.({
    about: window.radar.connected(),
    getContext: () =>
      Object.values(window.radar.context)
        .map((describe) => describe())
        .filter(Boolean)
        .join("\n"),
  });
  document.addEventListener("radar:shown", () => ask?.about(window.radar.connected()));
})();
