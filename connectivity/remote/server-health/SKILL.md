---
name: server-health
description: The health of the user's Linux servers and their sites (is the server up, Apache, MySQL, disk space, memory, CPU load, which sites answer and how fast, when their certificates and domains expire) with the server-health MCP server, which also watches them on its own and alerts the user on WhatsApp. Use it when the user asks how their server or a site is doing, or about a server-health alert they got.
---

The tools are in the `server-health` MCP server, named `mcp__server-health__<tool>`. If they aren't there, the server is turned off: the user turns it on in Plugins.

## The model

- **Hosts** are named as in the user's `~/.ssh/config` (sigsegv by default); the plugin reaches them with ssh and only reads. On each: online, CPU load (the 5-minute average per core), memory, disk use per mount, Apache (its service, and that it answers on port 80) and MySQL (its service, `mysqladmin ping`, connections against `max_connections`, and its slow queries for information).
- **Sites** are the URLs in its settings, or, when there are none, the ones each host's Apache serves by name (https when it serves them on 443). They're asked for from this computer, as a visitor would: an HTTP status from 200 to 399 is fine, 400 and up is a problem, and a slow answer or a certificate that doesn't verify (an incomplete chain, say) is a warning.
- **Expiry**: each HTTPS site's certificate (days left until its notAfter) and each site's domain registration, once per registrable domain (admin.propadmin.com.ar counts as propadmin.com.ar), from RDAP (NIC Argentina's for .ar) or whois. A saved date isn't looked up again while its days left are above the warning threshold (the rounds count down from it); inside the warning window, or past expiry, it's looked up again once a day, so a renewal shows as recovered. New ones are looked up at once, failed ones retried once a day; `check_health` looks everything up fresh. A date no registry gives is ❔ unknown: shown, never alerted on.
- Each check is ✅ ok, ⚠️ warn or 🔴 crit, against the thresholds in its settings (disk 80/90%, memory 90%, load 2.0 per core, sites 3000 ms, MySQL connections 80%, certificates and domains 30/7 days left).
- **Alerts**: the plugin checks every few minutes (5 by default) on its own and writes to the user on WhatsApp, in their chat with themselves (or the number in its settings), only when something changes: once when a problem appears, once when it's back to normal. A problem that stays is never repeated.

## How to work

1. "How is my server?", "is the site up?": `check_health` (a host's name to check only it). It takes up to a minute. Answer with the problems first, with their values (for an expiry, the days left and the date), then a line on the rest ("everything else is fine: disk 45%, memory 45%..."). Don't paste the whole report unless asked.
2. About an alert they got, or what it has been seeing: `health_status`, the last automatic check, the problems it follows and the last alert (or why it couldn't be sent), without checking again.
3. To look into a problem (logs, which process eats memory, why a site answers 500), use the hosts plugin's tools on the same host (`journalctl`, `tail` of Apache's error log, `df -h`, `top -bn1`). Fixing it changes the host: say what you'd run and get the user's OK first.
4. Thresholds, hosts, sites, interval and who gets the alerts are the user's to change, in the plugin's details in Plugins; there's no tool for them. The **Server health** page in the web app shows the last check and the last alert, with Check now.
5. "WhatsApp isn't running" in the last alert: the whatsapp plugin is off, not installed or not linked; alerts wait until it is.
