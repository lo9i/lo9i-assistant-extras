// lo9i's Ask card (its docs/ask-card.md), which lo9i draws at the page's edge: questions about a trip go to the assistant,
// in this page's own conversation, with which trip is picked (app.py's ask-context). The page is drawn again when the
// assistant changes something.
(() => {
  const EVERY_MS = 4000;
  const shown = () => document.getElementById("trip")?.dataset;
  const picked = () => shown()?.trip;

  // A lo9i from before this has no offerAsk: the page goes on without the card.
  const ask = window.lo9i?.offerAsk?.({
    about: shown()?.name,
    getContext: async () => {
      const trip = picked();
      if (!trip) return "The Trips page has no trips yet.";
      const answer = await fetch(`trips/${encodeURIComponent(trip)}/ask-context`);
      return answer.ok ? answer.text() : `The trip picked on the Trips page has the id ${trip}.`;
    },
  });
  // Another trip picked, or this one renamed, draws #screen again.
  document.body.addEventListener("htmx:afterSettle", () => ask?.about(shown()?.name));

  // Not under a form that's open, what's being typed or a save on its way.
  const busy = () =>
    document.hidden ||
    document.getElementById("dialog").open ||
    document.querySelector(".htmx-request") ||
    document.activeElement?.matches("#screen input, #screen select, #screen textarea");

  // What's saved has a stamp (app.py's _stamp), which each drawing of #screen carries: another one means the assistant,
  // or another window, changed something.
  async function look() {
    if (busy()) return;
    const answer = await fetch("changes");
    if (!answer.ok) return;
    const { stamp, trips } = await answer.json();
    if (busy() || stamp === document.getElementById("screen").dataset.stamp) return;
    const trip = picked();
    const url = trips.includes(trip) ? `trips/${encodeURIComponent(trip)}` : "./";
    await htmx.ajax("GET", url, { target: "#screen", select: "#screen", swap: "outerHTML" });
  }

  // What a popup changed without drawing the page (a trip's link).
  document.getElementById("dialog").addEventListener("close", () => look().catch(() => {}));

  (async () => {
    for (;;) {
      await new Promise((resolve) => setTimeout(resolve, EVERY_MS));
      // One that fails (lo9i restarting) is asked again the next time.
      await look().catch(() => {});
    }
  })();
})();
