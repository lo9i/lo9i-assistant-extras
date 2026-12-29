// A file on this Mac, opened in lo9i's own folder panel and code editor (its docs/page-folder.md) from the Files panel
// (files.js): openInLo9i(folder, name). The panel opens over this page when lo9i's web app is around it. A terminal's page
// is a tab of its own, with nobody to ask, so there the Hosts page opens inside lo9i in another tab and asks for it: what
// to open waits in the browser's storage, which both share.
(() => {
  const WAITING = "hosts.open-file";
  // One left by a tab that never opened isn't opened later.
  const FRESH_MS = 60_000;
  const framed = window.parent !== window;
  const ask = (folder, path) => window.parent.postMessage({ type: "lo9i:open-folder", folder, path }, "*");

  window.openInLo9i = (folder, path) => {
    if (framed) return ask(folder, path);
    localStorage.setItem(WAITING, JSON.stringify({ folder, path, at: Date.now() }));
    // The pages are served on the web app's port plus one, each under its plugin's name.
    const app = new URL(document.baseURI);
    app.port = Number(app.port || (app.protocol === "https:" ? 443 : 80)) - 1;
    app.pathname = `/app/pages${app.pathname.replace(/\/$/, "")}`;
    // The same tab for the next file; lo9i asks there about edits not saved.
    window.open(app.href, "lo9i-hosts-editor");
  };

  if (!framed) return;
  const waiting = JSON.parse(localStorage.getItem(WAITING) ?? "null");
  localStorage.removeItem(WAITING);
  if (waiting && Date.now() - waiting.at < FRESH_MS) ask(waiting.folder, waiting.path);
})();
