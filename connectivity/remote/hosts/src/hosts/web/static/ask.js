// lo9i's Ask card (its docs/ask-card.md): questions about a host, with what the page knows of it: its address, its watch,
// and its last health check (app.py's ask-context). On the hosts page that's the host shown on the right, which changes as
// rows are clicked; on a terminal's page, that terminal's host.
(() => {
  const picked = () =>
    document.getElementById("terminal")?.dataset.host || document.querySelector("[data-details]")?.dataset.details || "";
  // Nothing to ask about without hosts.
  if (!picked()) return;
  window.lo9i?.offerAsk?.({
    about: picked,
    getContext: () => (picked() ? fetch(`hosts/${encodeURIComponent(picked())}/ask-context`) : "No host is picked on the Hosts page."),
  });
})();
