// lo9i's Ask card (its docs/ask-card.md): questions about the project in the details card, on the Projects page and on a
// project's own (app.py's ask-context).
(() => {
  const picked = () => document.getElementById("detail")?.dataset.project;
  window.lo9i?.offerAsk?.({
    about: picked,
    getContext: () =>
      picked()
        ? fetch(`ask-context?${new URLSearchParams({ p: picked() })}`)
        : "The Projects page shows the list of projects, with none picked.",
  });
})();
