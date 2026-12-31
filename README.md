# lo9i-assistant-extras

Optional features for the [lo9i assistant](https://github.com/lo9i). Each one is a plugin that the
assistant installs from this repository, so its core stays small.

Plugins live in their category's folder, `<group>/<category>/<name>/`, which groups them in the app's
Plugins page. The categories are a fixed list in lo9i (`core/repositories/categories.py`):
`apps/finance`, `apps/media`, `apps/travel`, `assistant/agents`, `assistant/modes`, `communications/chat`, `communications/contacts`, `communications/email`, `communications/phone`, `connectivity/remote`, `media/news`, `media/video`, `productivity/calendar`, `productivity/documents`, `productivity/issues`, `productivity/maps`, `software/factory`, `web/browser` and `other/general`.

A plugin folder holds one of:

- `server.yaml`: a plugin lo9i installs and, depending on its sections, runs: tools (an MCP server),
  a chat channel (`channel:`), mail provider presets (`email:`, runs nothing), a web page (`page:`).
  A `SKILL.md` next to it (how to use its tools) comes and goes with it.
- `SKILL.md` alone (optionally `scripts/`): a skill, for features that need no server.

A plugin that works only on some systems says so with `platforms:` (`linux`, `macos`) in its `server.yaml` or
`SKILL.md` header; lo9i doesn't list it anywhere else.

A plugin's icon, shown beside it in the apps, is `icon:` in its `server.yaml` or `SKILL.md` header: a Lucide icon's
name (lucide.dev), or an SVG file in its folder that only draws (lo9i's `core/repositories/icons.py` says what it
checks; one in `currentColor` takes the theme's colour). Without one, its category's icon. The brands' logos here come
from Simple Icons (CC0).

Plugins share no code: each one is complete in its folder. What lo9i does for them (running a chat, a
coding agent's tasks) is in lo9i, and they talk to it through the protocols in lo9i's `docs/`, whose `index.md` lists
everything it already offers: read it before writing a plugin or changing one. The code a
protocol needs is copied into each plugin that speaks it (the channels' `daemon.py` and `runner.py`, the
agents' `task_folder.py`); `tests/test_shared_code.py` fails when the copies differ, so a change made in
one is made in all, and lists the differences that are meant to be there. The pre-commit hook runs it;
by hand: `uv run --no-project --with pytest pytest tests`.

Install from the app: Plugins in the web app, `/plugins` in the terminal app. **Update** downloads a
newer version later.

## What's here

- **expenses** (`apps/finance/expenses`): assets, recurring obligations and bills, each in
  your main currency or another, with a total per currency and nothing converted. Its tools, an **Expenses** page in the web app whose sidebar item counts the bills due today
  and unpaid, with cards you move and resize as Home's and your categories and asset types in its settings, and a skill that tells the assistant how to use them.
- **billing** (`apps/finance/billing`): Argentine electronic invoices authorized by ARCA (ex AFIP): Factura A
  for services, 21% IVA, in pesos, with its CAE and a PDF in ARCA's layout with the RG 4291 QR. Customers have a
  monthly net amount that can change from a given month; each month is billed in two halves (1st to 15th, 16th to
  the end), previewed first and issued one by one, each asking you, and never twice for the same period. It signs in
  to ARCA's web services (WSAA, WSFEv1) with your certificate, homologación (tests) or producción: pick the certificate and key with Browse on
  its page, which keeps a copy only you can read, or give their paths; from the key, it makes the request ARCA
  issues the certificate for. A **Billing** page in the web app shows each month's invoices (issue one, open
  its PDF), the customers and their monthly amounts, and the setup, which it checks with ARCA. The skill tells the
  assistant how to email the PDF to each customer's addresses with its own text (asking you first) and how to schedule the monthly run, approved on Telegram. It
  needs an ARCA certificate for web services, authorized for `wsfe` (invoices) and `ws_sr_padron_a5`: with that, a
  customer's CUIT fills in its name, address and IVA condition from ARCA's padrón, on the page as you type it or when
  you ask the assistant to add a customer by its CUIT. Needs lo9i with `approve` (plugin format 7).
- **watchlist** (`apps/media/watchlist`): the movies and TV shows you want to watch or are watching,
  and the YouTube channels you follow. Movies and shows come from TMDB, with posters, release dates
  and episodes; for each show it keeps the last episode you watched and counts the ones aired since.
  Channels are added from an @handle or a link, and their latest uploads are read from YouTube when
  asked. Its tools, a **Watchlist** page in the web app, and a skill. It asks for a free
  [TMDB](https://www.themoviedb.org/settings/api) API key.
- **image-editor** (`apps/media/image-editor`): edits images: crop, resize, rotate, flip, change the format, compress,
  draw circles, rectangles, arrows and text on them, blur or pixelate a part, and take the background away. Send the
  assistant an image and ask; the result comes back in the conversation and is kept in a library, a version for each
  edit, without changing your file. An **Image editor** page in the web app, in English and Spanish, opens
  an image, or one of the last ones, to do it by hand (select to crop, move, copy and paste; pencil, shapes, text, eraser, blur, undo), with
  lo9i's Ask card to ask about the open image, and a skill. The background is taken away on your computer by
  [U²-Net](https://github.com/xuebinqin/U-2-Net) (Apache-2.0), downloaded the first time (176 MB, counted in lo9i's Disk
  use); that tool doesn't work on Macs with an Intel processor. Its text is drawn in [Inter](https://rsms.me/inter/)
  (OFL, included).
- **trips** (`apps/travel/trips`): your trips and vacations: a day-by-day itinerary with its weather, bookings (flights,
  buses, trains, transfers and rentals; hotels, museums, tours, restaurants and shows) with their confirmation codes and costs, and a budget in ARS or USD against what they and other
  expenses add up to, each in the currency it was paid in and converted at that day's rate. Send the assistant a
  confirmation (an email, a PDF, a screenshot) and it files the booking; it never searches your email for them. It
  tells you on your chat when a flight's web check-in opens, when to leave for the airport (your home and the hours you
  want there are in its settings), and in the morning of a hotel or rental; and, with a free
  [AeroDataBox](https://rapidapi.com/aedbx-aedbx/api/aerodatabox) key, when a flight is delayed, canceled or changes
  gate. Its tools, a **Trips** page in the web app, in English and Spanish, with a map of each trip, a calendar of its days, the nights in each
  place, saved places, a packing list with templates, what each traveler may need to enter (a hint to confirm), each
  airline's baggage limits (the assistant reads them on its site, and keeps the link and the date), and a summary once it's over, in cards you move and resize as Home's, with lo9i's Ask card to ask about the picked trip, and a skill. It uses the maps plugin for addresses and travel times, and the calendar plugin
  to keep a trip in your calendar when you turn that on for it. A trip can be shared read-only, without costs or
  documents: as a PDF to travel with (its photos, map, boarding passes with their codes, days and useful facts), emailed from its Share button to people of the contacts plugin, or the same as a web page in a file; or, without the codes, as a link, which needs a public address: `tailscale funnel --bg 8790` gives one (that port
  serves only the shared trips), to enter in the plugin's settings. The weather is
  [Open-Meteo](https://open-meteo.com)'s, the rates
  [currency-api](https://github.com/fawazahmed0/exchange-api)'s and the entry hints the
  [Passport Index dataset](https://github.com/ilyankou/passport-index-dataset)'s. The map is
  [Leaflet](https://leafletjs.com) (BSD-2-Clause, included) over OpenStreetMap's tiles; the destinations and addresses
  on it are looked up once in OpenStreetMap's Nominatim and kept, and the places suggested as you type one to save, or the towns for a day, are
  [Photon](https://photon.komoot.io)'s, from OpenStreetMap too. Each place says what it is, with a summary from
  Wikipedia or Wikivoyage and its hours and website from OpenStreetMap, and each town of the trip has a guide of what to
  visit there, from Wikivoyage and OpenStreetMap (through the Overpass API), with photos and summaries from Wikipedia and
  Wikimedia Commons, saved with a click; its tours are those Wikivoyage lists and, in Santiago and Valparaíso, the free
  walking tours on [Tours4Tips](https://tours4tips.com)' own pages. It shares nothing with expenses. Needs lo9i with the
  `apps/travel` category.
- **telegram** (`communications/chat/telegram`): chat with the assistant on Telegram, with voice
  notes, photos and documents. It asks for a bot token from [@BotFather](https://t.me/BotFather); pair
  your account by sending the bot the code the app shows.
- **slack** (`communications/chat/slack`): chat with the assistant in a Slack DM, and tools to search,
  read and post in your workspace as you (every post asks you first). Create the Slack app from
  [`manifest.json`](communications/chat/slack/manifest.json) and enter its three tokens.
- **whatsapp** (`communications/chat/whatsapp`): chat with the assistant in your own WhatsApp, in your chat
  with yourself (Message yourself); it never reads, answers or marks read any other chat or group. It can also
  write to your contacts for you, as you: it finds them by name, and every message asks you first; it doesn't see
  their answers, and writes to at most 20 people an hour. It joins your number as a linked device, like WhatsApp
  Web, over WhatsApp Web's protocol ([whatsmeow](https://github.com/tulir/whatsmeow), through
  [neonize](https://github.com/krypton-byte/neonize), whose wheels bring it built for each system). Link it by
  scanning the QR code its setup in Plugins shows (web and terminal apps), or, with your number entered, with a
  code to type in WhatsApp. Its messages start with 🤖; approvals and questions are numbered options you answer
  with the number. Text, photos, documents and voice notes in, text out, written slowly. It's not an official
  API: use it at your own risk.
- **gmail**, **microsoft**, **icloud**, **yahoo**, **aol**, **fastmail** (`communications/email/<name>`):
  mail providers. Each one runs nothing: its `email:` section gives lo9i the provider's servers and how
  to get the password or sign in. Once one is installed, its accounts are added in its details in
  Plugins.
- **custom-email** (`communications/email/custom-email`): mail on any other server, such as your own
  domain or a work account. Its accounts take the servers you enter (SMTP host and port, IMAP host).
  Installing it also takes the accounts that were connected by hand before it existed.
- **contacts** (`communications/contacts/contacts`): the assistant looks people up in your contacts, by
  name, email or phone number: their numbers, emails, birthday and addresses. It only reads. Given a CardDAV
  account (iCloud with an app-specific password, Fastmail, Nextcloud), it reads that, on any computer; signed
  in with Google in its setup (an OAuth app of your own, with the CardDAV API on), Google Contacts; without
  either, the Contacts on your Mac, while the assistant runs in your login session. A CardDAV account is
  checked when it's installed, so a wrong password shows there.
- **phone** (`communications/phone/phone`): the assistant calls people with the Phone app on your Mac,
  through your iPhone, with their numbers from the contacts plugin. macOS asks you to confirm each call,
  and you do the talking. Mac only, while the assistant runs in your login session.
- **claude-code** (`assistant/agents/claude-code`): hand coding tasks to Claude Code, which works on
  them on its own in the repository you name and reports back. While the assistant's model is GitHub
  Copilot it runs on your Copilot plan, with nothing to enter; otherwise it takes a Claude token (from a
  Pro or Max plan, `claude setup-token`) or an Anthropic API key, which is checked when it's installed. The
  Claude Code CLI comes with the plugin.
  While it works in a conversation handed to it, what you write there reaches it between its steps, and
  Interrupt stops what it's doing and waits for your next message.
- **copilot** (`assistant/agents/copilot`): the same with GitHub Copilot. It asks for a fine-grained
  GitHub token with the Copilot Requests permission, and downloads the Copilot CLI on its first task.
- **researcher**, **coder** (`assistant/agents/<name>`): named subagents the assistant hands tasks to with
  `delegate`, each with its own instructions, model and tools; they run nothing of their own. researcher reads many
  web pages (and what the assistant remembers about you) and answers with its sources, on your worker model. coder
  does a small programming task in a folder with the shell and reports what it changed and how it checked it, on
  your main model; commands that could do damage ask you first. Needs lo9i with named subagents (plugin format 6).
- **hosts** (`connectivity/remote/hosts`): your Linux hosts, kept by the plugin itself, encrypted with a key
  lo9i gives it. The first time, it imports every `Host` of your `~/.ssh/config`, which it never changes; after
  that you add, edit and delete hosts on the page (an address, a user, a key file's path, other ssh options,
  or a password), and **Re-import from SSH config** adds the ones it doesn't have yet. A **Hosts** page in
  the web app lists them (search, sort, show or hide each one) with whether each answers and runs its
  session, and opens a terminal on one in the browser. The terminal runs in [Herdr](https://herdr.dev) on the
  host, in a session named `lo9i`, so it keeps running when the connection drops and the page reconnects to
  it on its own; when the host has no Herdr, the page offers to install it in `~/.local/bin`. The assistant's
  tools list the hosts, read that terminal's screen and run commands in a tab of their own there (`assistant`),
  where you see them; a command asks you first. They also list your SSH tunnels, switch them on and off, and add
  or delete one when you ask, asking you first. Keys held only by your ssh agent work too.
  A **Files** panel beside each host's terminal shows this Mac (from your home folder) and the host (from its user's
  home) side by side, to copy files and folders either way over SFTP, with the host's own connection settings, and to
  make, rename and delete them; the assistant's `list_files` and `copy_files` do the same, asking you before a copy.
  It also watches the health of the hosts whose **Monitoring** switch you turn on (off for each host until you do):
  every few minutes (5 by default), over its own SSH connections, only reading, that the host is up (and whether it
  answers ping when ssh fails), CPU load per core, memory, disk use per mount, Apache (running and answering) and
  MySQL (running, `mysqladmin ping`, connections against its maximum, slow queries for information); and, from your
  computer, as a visitor, each site's HTTP status, response time and certificate chain, for the sites in its settings
  or else the ones each watched host's Apache serves by name. And when each HTTPS site's certificate and each site's
  domain registration expire (once per registrable domain, from RDAP, NIC Argentina's for .ar, or whois): a saved
  date counts down without being looked up again until it's inside the warning window (30 days by default; 7 is
  critical) or past, then it's looked up once a day so a renewal shows as recovered; new ones are looked up at once,
  and one it can't read shows as unknown, is retried once a day and never alerted on. It tells you only when
  something changes, once when a problem appears and once when it's back to normal, through lo9i (its plugin
  notices): by Telegram, in your chat with the bot, and by email from your default account to your own address,
  each on its own, so one failing doesn't stop the other, and each channel's delivery shows with the last alert. Each host's
  health is a card under its details and a Health panel beside its terminal (red only for what's critical), and the
  assistant checks it now (`check_health`) or reads the last check (`health_status`). lo9i's Ask card, on the page
  and beside a terminal, sends a question to the assistant with that host and its last check. The interval, thresholds,
  sites, the alerts' channels and email address are its settings in Plugins, each with a default. Needs lo9i with plugin data keys
  (plugin format 4).
- **hackernews** (`media/news/hackernews`): read Hacker News: the front page, Show HN, Ask HN and newest
  stories, search, and mentions of a word (your project's name) in stories and comments. Read-only; no account
  needed. Good for a Home section.
- **youtube** (`media/video/youtube`): ask the assistant to summarize a YouTube video ("summarize
  this video" and its link), or anything about what it says: it reads the transcript, a long one in
  parts, and gives the main points with the time each starts at. It also downloads a video (MP4, up to
  1080p unless you ask for more), its audio as an MP3 with tags and cover, or its transcript as a text
  file. Files go to the
  folder you enter, your Downloads folder by default. ffmpeg and the JavaScript runtime yt-dlp needs
  come with the plugin.
- **calendar** (`productivity/calendar/calendar`): the assistant reads and manages your calendars: what's on
  a day or a week, when you're free, and adding, moving or cancelling events (each change asks you
  first), one occurrence of a repeating event or the whole series. On a Mac it uses the Calendar app's
  calendars, from every account it has (iCloud, Google, Exchange), while the assistant runs in your login
  session; anywhere, a CalDAV account (iCloud, Fastmail, Nextcloud) whose server, username and app
  password you enter when installing it. Its tools and a skill.
- **google-drive** (`productivity/documents/google-drive`): the assistant searches and reads your Google Drive
  (Docs as Markdown, Sheets' cells, Slides, PDFs, text files) and creates and edits Google Docs (from Markdown,
  adding text, replacing text, rewriting one) and Sheets (writing cells, adding rows and tabs); each change asks
  you first. It signs in with a Google OAuth app of your own, as Gmail's sign-in with Google does: enable the Drive,
  Docs and Sheets APIs in a Google Cloud project, publish its consent screen, create a Web application client with
  the redirect URI its setup shows, and sign in there. The steps:
  [its README](productivity/documents/google-drive/README.md). Needs lo9i with plugin sign-ins (plugin format 5).
- **jira** (`productivity/issues/jira`): your Jira Cloud issues from chat: the ones assigned to you (unresolved, or
  by project and status), one issue with its description, latest comments and the statuses it can move to, and any
  JQL search; and, asking you first, moving an issue to another status, commenting on it and assigning it (to you, to
  someone found by name or email, or to nobody). It signs in to your site (`https://your-site.atlassian.net`) with
  your account's email and an [API token](https://id.atlassian.com/manage-profile/security/api-tokens), entered when
  it's installed and checked with Jira then. Jira Cloud only.
- **github** (`productivity/issues/github`): your GitHub issues and pull requests from chat: the issues assigned to
  you, your pull requests and those waiting for your review, one issue or pull request with its latest comments (and
  a pull request's reviews, checks and whether it can be merged), and any GitHub search; and, asking you first,
  closing and reopening them, commenting and adding or removing assignees. It uses the
  [GitHub CLI](https://cli.github.com)'s login on this computer (`gh auth login`), or a
  [personal access token](https://github.com/settings/tokens) entered when it's installed, used instead when given;
  either is checked with GitHub then. github.com only.
- **maps** (`productivity/maps/maps`): find places and addresses, what's near a place (nearest first), the address
  at a point, and routes with distance, travel time and steps by car, on foot or by bike, or the next trips by
  public transport where [Transitous](https://transitous.org) has the timetables. Each answer links to
  OpenStreetMap and Google Maps. It uses OpenStreetMap's Nominatim and the FOSSGIS OSRM servers, and Buenos Aires'
  USIG for street addresses there, which OpenStreetMap mostly lacks. Read-only; no account needed.
- **programmer** (`assistant/modes/programmer`): a skill for coding in your repositories: read the
  project's rules first, find a bug's cause before fixing it, tests first, review the diff, report what
  was verified. Pin it to a coding conversation with `/pin programmer`. Its debugging, testing and
  review steps (adapted from Hermes Agent's skills) are in `references/`, read when needed.
- **factory** (`software/factory/factory`): a software factory for a task in one of your local git
  repositories, or a new project in an empty folder. A team of models, each on the one you pick (Anthropic, OpenAI or your GitHub Copilot
  plan), debates the spec and then the plan, and a judge decides; you approve or reject each with a
  comment. Claude Code or Codex then builds it in a worktree of its own, the change's tests and your
  test command run, the team reviews the diff and sends fixes back, and you approve the final diff,
  which stays as the branch `factory/<id>-<slug>`: it never merges or pushes. The agent runs in Docker
  with only its worktree, or on your computer asking you before each command. Every task has a spending
  limit. You're told at each checkpoint in the web app and on your chat channel (Telegram), and answer
  there. Its tools, a **Factory** page in the web app (the tasks as a board, each debate as a chat, the
  diff, the costs, and Settings), and a skill. It asks for an Anthropic or an OpenAI API key, or uses
  the assistant's Copilot sign-in. How it's built: [`software/factory/SPEC.md`](software/factory/SPEC.md).
- **projects** (`software/factory/projects`): your code projects, each with its folder, its git remote (read from
  `origin` when you don't give one), a description and the host it deploys to. The assistant adds, lists, finds,
  edits and removes them (removing one only forgets it; its files stay), and reads a project's git state: its branch,
  how far ahead or behind its upstream, uncommitted changes and the last commit. "Work on <project>" shows that state
  and hands the coding to Claude Code in the project's folder, in a conversation of its own. Its tools and a skill. On
  its **Projects** page, a project's details have buttons that show its files in lo9i's own folder panel, to browse and edit,
  and open its folder in VS Code.
- **browser** (`web/browser/browser`): a browser of the assistant's own, with a profile apart from yours that keeps
  what you sign in to, so it reads pages only your account sees (your YouTube home, a site's account page), scheduled
  jobs too. It runs without a window; to sign in to a site, ask the assistant to show its window, sign in there and
  close it. On a computer without a screen (a Linux server), the browser shows live in the web app instead (Browser in
  the sidebar), where you click and type in it, sign in and press Done. It opens pages and reads them as text with
  their links, scrolls feeds, takes screenshots and lists its tabs without asking; clicking, typing and pressing keys
  ask you every time. It's Google Chrome when it's installed, else the system's Chromium on Linux
  (`/usr/bin/chromium`), else a Chromium it downloads the first time (Playwright), never your own browser's profile.
  On a Mac the window needs lo9i running in your login session (not started at boot). Needs lo9i with `approve`
  (plugin format 7).
- **wifi-radar** (`other/general/wifi-radar`): the Wi-Fi networks around your Mac (name, signal and noise, channel
  and band, security, whether it's saved, which one it's on), the one it's on with its transmit rate, joining a
  network (a saved one with the password the Mac keeps), and switching to the best saved or open network, preferring
  5 or 6 GHz within 5 dB of the strongest. macOS shows Wi-Fi names only to apps allowed Location Services, so it
  reads them with a small helper app of its own, WiFi Radar, which it builds with the Mac's Swift compiler (Xcode's
  command line tools) the first time; macOS then asks whether it may use your location (it never reads it). Joining
  is `networksetup`'s. A **Wi-Fi radar** page in the web app lists the networks around with their signal bars
  (Connect on each, asking for the password of a new secured one), draws their signal over the last 10 minutes and how
  crowded each channel is (2.4 and 5 GHz), and has Switch to best, saying which it would pick and why. It scans every
  15 seconds while it's open. A stability test, as a tool and on the page with live charts, pings the router and the
  internet (1.1.1.1, 8.8.8.8) and times DNS once a second while reading the signal, and says where a problem is: the
  Wi-Fi/router side, the internet/ISP side, DNS, or none. It lists the devices on the network too (a tool, and a card
  on the page): a ping of every address of the subnet fills the ARP table, which the helper app reads (macOS shows it
  only to a process with local network access), with each one's Bonjour or DHCP name and its maker from a bundled copy
  of the IEEE registry (from netaddr, BSD), never online. The devices seen on each network (known by its router) are
  kept in the plugin's data folder: the page shows them at once and refreshes them in the background, and devices
  that stop answering show as offline with when they were last seen, for 7 days. Mac only, while lo9i runs in your
  login session. No speed tests. You move and resize the page's cards as Home's. lo9i's Ask card takes a question about what the page shows
  (the networks, the devices, the last stability test) and answers it in the page's own conversation.

## Versions

Each plugin declares `version:` in its `server.yaml` (or a standalone skill in its `SKILL.md` header). The Plugins page shows the installed version and the newer one when there is one. Raise it with every change worth updating to.

## Developing a plugin

Each plugin folder with code, and each library, is its own uv project:

```
cd apps/finance/expenses
uv run pytest
```

Before committing, every plugin is checked the way lo9i reads it: a `server.yaml` lo9i can't read hides
the whole repository from Plugins, and a plugin outside the category folders is never listed. The
`.githooks/pre-commit` hook runs the check with a lo9i checkout next to this one (or `LO9I_DIR`); turn
it on once per clone:

```
git config core.hooksPath .githooks
```

A chat channel (`channel:` in `server.yaml`) is a process lo9i runs that talks to it over HTTP; the
protocol is in lo9i's `docs/channel-plugins.md`. A coding agent (`agent:`) is a worker lo9i runs for
each task, which reads the task from a folder and writes its steps and result there; the protocol is in
lo9i's `docs/agent-plugins.md`.

lo9i's apps are in English and Spanish (the user picks in Settings → General). A plugin's description, steps and
fields' labels can come in Spanish too, under `translations: es:` in its `server.yaml` (lo9i's
`core/mcp/install.py`); the apps show them in the language they show. A chat channel's own text (its setup in the
apps, its replies in the chat) follows the language lo9i gives on its stream (`hello`, then `language`): telegram
and slack keep it in `i18n.py`, with a table per language in `locales/` whose keys are the English text, and a test
that fails on a text the table lacks. whatsapp's is still only in English. A check gets the language in
`LO9I_LANGUAGE`.

A plugin that asks for a token or a password can check it when it's installed (`check:` in `server.yaml`: a
command, or a tool of its MCP server), so a wrong one shows in the install dialog instead of on first use; what
it writes is in lo9i's `docs/plugin-checks.md`. claude-code, telegram and contacts do.

A plugin's page can offer lo9i's Ask card, whose questions go to the assistant in that page's own conversation with a
short text of what the page shows: include `/_lo9i/ask-card.js` and call `lo9i.offerAsk({ about, getContext })`, as in
lo9i's `docs/ask-card.md`. lo9i draws it, a tab at the page's edge, the same on every page. trips, hosts,
wifi-radar and projects do.

Its cards are lo9i's own, the same as on its Home, moved, resized and collapsed by the user with the layout kept in lo9i:
include `/_lo9i/card.js` and write them as `<lo9i-card>` in a `<lo9i-cards>`, as in lo9i's `docs/page-cards.md`. trips,
expenses and wifi-radar do.

Every page has lo9i's look and theme from lo9i itself: `/_lo9i/theme.js` and `/_lo9i/page.css`, as in lo9i's
`docs/page-assets.md`. A plugin's own styles hold only what's its own; `tests/test_shared_code.py` fails on a page
without them, or a copy of what lo9i serves.

## License

[MIT](LICENSE). The `programmer` skill's references adapt Hermes Agent's skills, also MIT, as each one says.
