// lo9i's Ask card (its docs/ask-card.md), which lo9i draws at the page's edge: questions about a project go to the
// assistant, in this page's own conversation, with which project is picked (app.py's ask-context): the one in the
// details card, on the Projects page and on a project's own.
(() => {
  const picked = () => document.getElementById("detail")?.dataset.project;
  // A lo9i from before this has no offerAsk: the page goes on without the card.
  const ask = window.lo9i?.offerAsk?.({
    about: picked(),
    getContext: async () => {
      const project = picked();
      if (!project) return "The Projects page shows the list of projects, with none picked.";
      const answer = await fetch(`ask-context?${new URLSearchParams({ p: project })}`);
      return answer.ok ? answer.text() : `The project picked on the Projects page is ${project}.`;
    },
  });
  // Another project picked draws the details again.
  document.body.addEventListener("htmx:afterSettle", () => ask?.about(picked()));
})();
