// lo9i's Ask card (its docs/ask-card.md): questions about a host go to the assistant, in this page's own
// conversation, with what the page knows of the host picked: its address, its watch, and its last health check
// (app.py's ask-context). On the hosts page that's the host shown on the right, which changes as rows are clicked;
// beside a terminal, that terminal's host (data-host).
(() => {
  // A lo9i from before the card has no /_lo9i/ask-card.js: the page goes on without it.
  if (!window.lo9i?.mountAskCard) return;
  const picked = (slot) => slot.dataset.host || document.querySelector("[data-details]")?.dataset.details || "";
  for (const slot of document.querySelectorAll("[data-ask]")) {
    window.lo9i.mountAskCard(slot, {
      getContext: async () => {
        const host = picked(slot);
        if (!host) return "No host is picked on the Hosts page.";
        const answer = await fetch(`hosts/${encodeURIComponent(host)}/ask-context`);
        return answer.ok ? answer.text() : `The host picked on the Hosts page is ${host}.`;
      },
    });
  }
})();
