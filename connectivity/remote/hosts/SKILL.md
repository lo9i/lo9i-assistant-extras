---
name: hosts
description: "Working on the user's Linux hosts (servers, a VPS, a Raspberry Pi, machines they keep on the Hosts page, such as sigsegv) with the hosts MCP server, in the same terminal the user sees on the Hosts page. Use it when the user names one of their servers or a site or URL hosted on one, or asks about a host (is it up, how is my server, disk space, a service, logs, updates, a site that's down, an error from Apache, a web app or a database on it, when a certificate or domain expires, a health alert they got), to run a command on one, or to copy files between this Mac and one."
---

The tools are in the `hosts` MCP server, named `mcp__hosts__<tool>`. If they aren't there, the server is turned off: the user turns it on in Plugins.

## The model

- **Hosts** are the ones the user keeps on the Hosts page (imported once from their SSH config; they add, change and delete them there, and only there); `list_hosts` gives their names, which the other tools take. A host the user hid isn't there.
- Each host has one terminal for lo9i: a Herdr session named `lo9i` on that host, which keeps running when a connection drops. The user sees it on the Hosts page in the web app (Terminal). `run_command` types into a tab of its own there, labeled `assistant` (opened the first time, with a POSIX `sh` whatever the user's shell is), so the user sees every command and its output there, beside their own tabs, and their focus doesn't matter.

## How to work

1. `list_hosts` first: which hosts there are, whether each one answers now, has Herdr, and runs the session.
2. Read before you change: `read_screen` shows what your tab shows (`user_pane` for the pane the user has in front, when they ask about what they're looking at), and read-only commands (`uptime`, `df -h`, `systemctl status x`, `journalctl -u x -n 50`) find out what's going on. They need no OK.
3. **A command that changes the host needs the user's OK first**: installing or removing software, editing files, starting, stopping or restarting services, rebooting, deleting anything. Say which command you'll run on which host and why, and run it only once they agree, unless they asked for exactly that command. lo9i also asks them before each `run_command`.
4. Commands that wait for input (editors, pagers like `less`, `sudo` asking for a password) don't fit `run_command`: use `--no-pager`, `-y` or `| cat` where they help. One still running after `timeout_seconds` comes back with `still_running` and the screen so far; `read_screen` later shows how it went. When it asks for a password, ask the user to type it in the terminal on the Hosts page.
5. "Still running": a command of yours runs in your tab. Wait for it (`read_screen` shows how it goes), or ask the user to stop it in that tab.
6. "Herdr isn't installed": the user installs it from the host's terminal on the Hosts page (one button). "Can't reach": say why in plain words; the host may be off or on another network, or its details (address, key, password) need changing on the Hosts page (Edit).

## Tunnels

The user sets up SSH tunnels on the Hosts page (New tunnel, or the host picked in the table, whose tunnels show on the right with their switches) or a host's terminal page (Tunnels, beside its terminal): ssh on this Mac forwards a port (local: a port on this Mac reaches one the host can reach; remote: a port on the host reaches one this Mac can reach; socks: a SOCKS proxy on this Mac through the host). Local and SOCKS ports listen on 127.0.0.1 only.

- `list_tunnels` says which there are and their state: running, starting, reconnecting (the connection dropped; it tries again on its own), failed (with a message saying what the user has to change), or stopped.
- `start_tunnel` / `stop_tunnel` switch one on or off, by host and tunnel name; lo9i asks the user first. A started tunnel takes a few seconds to come up: `list_tunnels` again to see.
- `create_tunnel` adds one when the user asks for it: `host`, `name` (one the host's other tunnels don't have), `type` (`local`, `remote` or `socks`), `listen_port` (from 1024 up for local and socks; no other tunnel may listen on it in the same place), and for local and remote `target_host` (`localhost` if left out) and `target_port`. It stays stopped unless `start` is true. It comes back as `list_tunnels` shows it, or with what to change (a name the host has already, a port in use, a missing target port). Say which port it opens, on which side, before you add it; lo9i asks the user too.
- `delete_tunnel` deletes one, by host and tunnel name, stopping it first; only when the user asks for exactly that.
- Changing a tunnel is the user's, on the pages. "The Hosts page isn't running": the tunnels run in it, so ask the user to turn the hosts plugin off and on in Plugins.

## Files

The user copies files and folders between this Mac and a host in the **Files** panel beside its terminal (Files in its top bar). A double click on one of this Mac's files there opens it in lo9i's editor. The tools do the same over SFTP, with the host's own connection settings:

- `list_files` lists a folder: `side` `local` (this Mac) or `host`, and a `path` (absolute, `~/...`, or relative to that side's home; empty for home). Read-only.
- `copy_files` copies `sources` (files and folders, with everything in them) into the `destination` folder on the other side, keeping their names: `direction` `upload` (Mac → host) or `download` (host → Mac). The destination must exist. When something with the same name is there, it stops and names it; `overwrite` replaces those files (folders are merged), and needs the user's OK first. lo9i asks the user before each copy.
- There's no tool to delete or rename files: use the panel, or `run_command` with the user's OK.

## Health

The plugin watches the hosts whose **Monitoring** switch is on (in each host's Health card on the Hosts page, and the Health panel beside its terminal; off until the user turns it on), every few minutes (5 by default), and tells the user, through lo9i, by Telegram (their chat with the bot) and email (to their own address) only when something changes; the channels and the address are its settings. Each channel goes on its own: one failing doesn't stop the other: once when a problem appears, once when it's back to normal. A problem that stays is never repeated.

- **On each host**, over the plugin's own SSH, only reading: online (and whether it answers ping when ssh fails), CPU load (the 5-minute average per core), memory, disk use per mount, Apache (its service, and that it answers on port 80) and MySQL (its service, `mysqladmin ping`, connections against `max_connections`, and its slow queries for information; it signs in as the SSH user, so that user needs MySQL access without a password, as root has on Debian and Ubuntu).
- **Sites**: the URLs in its settings, or else the ones each watched host's Apache serves by name, asked for from this computer as a visitor would: an HTTP status from 200 to 399 is fine, 400 and up is a problem, and a slow answer or a certificate that doesn't verify (an incomplete chain) is a warning.
- **Expiry**: each HTTPS site's certificate (days left until its notAfter) and each site's domain registration, once per registrable domain (admin.propadmin.com.ar counts as propadmin.com.ar), from RDAP (NIC Argentina's for .ar) or whois. A saved date isn't looked up again while its days left are above the warning threshold (the rounds count down from it); inside the warning window, or past expiry, it's looked up again once a day, so a renewal shows as recovered. New ones are looked up at once, failed ones retried once a day. A date no registry gives is ❔ unknown: shown, never alerted on.
- Each check is ✅ ok, ⚠️ warn or 🔴 crit, against the thresholds in its settings (disk 80/90%, memory 90%, load 2.0 per core, sites 3000 ms, MySQL connections 80%, certificates and domains 30/7 days left).

How to work with it:

1. "How is my server?", "is the site up?": `check_health` (a host's name to check only it, even one not watched; empty for every watched host). It looks everything up fresh and takes up to a minute. Answer with the problems first, with their values (for an expiry, the days left and the date), then a line on the rest ("everything else is fine: disk 45%, memory 45%..."). Don't paste the whole report unless asked.
2. About an alert they got, or what it has been seeing: `health_status`, the last automatic check, the problems it follows and the last alert with how each channel took it (or why it couldn't be sent there), without checking again.
3. To look into a problem (logs, which process eats memory, why a site answers 500), use `run_command` on the same host with read-only commands (`journalctl`, `tail` of Apache's error log, `df -h`, `top -bn1`). Fixing it changes the host: say what you'd run and get the user's OK first.
4. Which hosts are watched is the user's switch on the Hosts page; the interval, thresholds, sites and who gets the alerts are the plugin's settings in Plugins. There are no tools to change them.
5. Questions asked from the Hosts page's **Ask the assistant** card (under the picked host, and in the Health panel beside a terminal) come with the host picked and its last health check as the page's context: answer about that host, and use `check_health` or `run_command` (read-only) when the context isn't enough.
6. "not sent on telegram" or "on email" in the last alert, with why: that channel is off or not connected, or no email account is set up in lo9i. When no channel took an alert, it's tried again on the next round; when one did, it isn't sent again on the one that failed.
