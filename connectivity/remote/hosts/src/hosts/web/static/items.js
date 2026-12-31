// The host the page shows, for lo9i's sidebar, which lists the hosts under Hosts, the last used first (lo9i's
// docs/page-items.md): the web app around the page marks it there, and one the user opened (`used`) is kept as used now,
// which has the sidebar list them again. No host shown: null.
function showsHost(host, used) {
  if (window.parent !== window) window.parent.postMessage({ type: "lo9i:item", id: host }, "*");
  if (host && used) fetch(`hosts/${encodeURIComponent(host)}/used`, { method: "POST", keepalive: true });
}
