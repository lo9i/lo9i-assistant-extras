// lo9i's Ask card (its docs/ask-card.md), which lo9i draws at the page's edge: questions about a host go to the assistant,
// in this page's own conversation, with what the page knows of the host picked: its address, its watch, and its last
// health check (app.py's ask-context). On the hosts page that's the host shown on the right, which changes as rows are
// clicked; on a terminal's page, that terminal's host.
(() => {
  const picked = () =>
    document.getElementById("terminal")?.dataset.host || document.querySelector("[data-details]")?.dataset.details || "";
  // A lo9i from before this has no offerAsk: the page goes on without the card. Nothing to ask about without hosts.
  if (!picked()) return;
  const ask = window.lo9i?.offerAsk?.({
    about: picked(),
    getContext: async () => {
      const host = picked();
      if (!host) return "No host is picked on the Hosts page.";
      const answer = await fetch(`hosts/${encodeURIComponent(host)}/ask-context`);
      return answer.ok ? answer.text() : `The host picked on the Hosts page is ${host}.`;
    },
  });
  // Another host picked draws the details again.
  document.body.addEventListener("htmx:afterSettle", () => ask?.about(picked()));
})();
