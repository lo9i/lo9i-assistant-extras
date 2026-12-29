// The Files panel beside a host's terminal (terminal.html, app.py's files routes): this Mac on the left, the host on
// the right, each a folder at a time. A folder's row opens it; a file's row, or any row's box, picks it (⌘/ctrl and
// shift pick more). A file on this Mac opens in lo9i's editor (editor.js) with a double click or its button; a host's
// can't, since lo9i's editor reads only this Mac's folders. Copy sends what's picked to the folder the other side shows. New folder and rename are typed in
// the list itself, and delete asks in the pane, so nothing opens over the page. Names only ever go in as text.
(() => {
  const panel = document.getElementById("files");
  if (!panel) return;
  const host = panel.dataset.host;
  const base = `hosts/${encodeURIComponent(host)}/files`;
  const HIDDEN_KEY = "hosts.files.hidden";
  let showHidden = localStorage.getItem(HIDDEN_KEY) === "show";
  let started = false;
  // A copy is going: copy buttons wait for it.
  let busy = false;

  const el = (tag, props = {}, ...children) => {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(props)) {
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = v;
      else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
      else if (v !== undefined && v !== null && v !== false) node.setAttribute(k, v === true ? "" : v);
    }
    for (const c of children) if (c) node.append(c);
    return node;
  };
  const ICONS = {
    up: "M12 19V5M5 12l7-7 7 7",
    refresh: "M21 12a9 9 0 1 1-3-6.7L21 8M21 3v5h-5",
    folderPlus: "M12 10v6M9 13h6M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.7-.9l-.8-1.2A2 2 0 0 0 7.9 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z",
    edit: "M15 3h6v6M10 14 21 3M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6",
    rename: "M12 20h9M16.4 3.6a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z",
    trash: "M3 6h18M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2",
    folder: "M20 20a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.9a2 2 0 0 1-1.7-.9l-.8-1.2A2 2 0 0 0 7.9 3H4a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2Z",
    file: "M15 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7ZM14 2v5h6",
  };
  const icon = (name) => {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("class", "icon");
    svg.setAttribute("aria-hidden", "true");
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    path.setAttribute("d", ICONS[name]);
    svg.append(path);
    return svg;
  };
  const iconButton = (name, label, onclick) =>
    el("button", { class: "btn btn--sm btn--ghost icon-btn", type: "button", title: label, "aria-label": label, onclick }, icon(name));

  const size = (n) => {
    if (n === null || n === undefined) return "";
    const units = ["B", "KB", "MB", "GB", "TB"];
    let i = 0;
    while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
    return `${i === 0 ? n : n.toFixed(n < 10 ? 1 : 0)} ${units[i]}`;
  };
  const when = (seconds) => {
    if (!seconds) return "";
    const d = new Date(seconds * 1000);
    const sameYear = d.getFullYear() === new Date().getFullYear();
    const day = d.toLocaleDateString(undefined, sameYear ? { month: "short", day: "numeric" } : { year: "numeric", month: "short", day: "numeric" });
    return sameYear ? `${day} ${d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })}` : day;
  };

  async function call(method, path, body) {
    const answer = await fetch(path, {
      method,
      headers: body ? { "Content-Type": "application/json" } : {},
      body: body ? JSON.stringify(body) : undefined,
    });
    if (answer.status === 409) {
      const found = await answer.json();
      const e = new Error(found.error);
      e.names = found.names;
      throw e;
    }
    if (!answer.ok) throw new Error((await answer.text()) || `That didn't work (${answer.status}).`);
    return answer.json();
  }

  // The panel's line at the bottom: how a copy goes, or what something did. Red only for a real problem.
  const status = el("div", { class: "files-status", "aria-live": "polite" });
  const say = (text, tone = "", ...actions) => {
    status.replaceChildren();
    if (!text) return;
    status.append(el("span", { class: `files-status-text ${tone}`, text }));
    if (actions.length) status.append(el("span", { class: "files-status-actions" }, ...actions));
  };

  class Pane {
    constructor(side, label, copyLabel) {
      this.side = side;
      this.path = "";
      this.entries = [];
      this.picked = new Set();
      this.last = null;
      this.crumbs = el("div", { class: "crumbs", title: "Click to type a path", onclick: (e) => { if (e.target === this.crumbs) this.editPath(); } });
      this.pathInput = el("input", {
        class: "input mono-input path-input", hidden: true, spellcheck: "false", "aria-label": `${label} path`,
        onkeydown: (e) => {
          if (e.key === "Enter") { e.preventDefault(); this.open(this.pathInput.value); }
          if (e.key === "Escape") this.showCrumbs();
        },
        onblur: () => this.showCrumbs(),
      });
      this.copyButton = el("button", { class: "btn btn--sm btn--primary copy-btn", type: "button", disabled: true, onclick: () => copy(this) }, copyLabel);
      this.editButton = side === "local" ? iconButton("edit", "Open in lo9i's editor", () => this.edit()) : null;
      this.renameButton = iconButton("rename", "Rename", () => this.startRename());
      this.deleteButton = iconButton("trash", "Delete", () => this.askDelete());
      this.list = el("div", { class: "file-list", role: "listbox", "aria-multiselectable": "true", "aria-label": label, tabindex: "0" });
      this.ask = el("div", { class: "pane-ask", hidden: true });
      this.foot = el("div", { class: "pane-foot text-meta" });
      this.node = el("section", { class: "pane", "data-side": side },
        el("header", { class: "pane-head" },
          el("div", { class: "pane-title" },
            el("span", { class: "micro-label", text: label }),
            el("span", { class: "pane-tools" },
              iconButton("refresh", "Refresh", () => this.open(this.path)),
              iconButton("folderPlus", "New folder", () => this.startNewFolder()),
              this.editButton, this.renameButton, this.deleteButton)),
          el("div", { class: "pane-path" }, iconButton("up", "Up a folder", () => this.up()), this.crumbs, this.pathInput)),
        el("div", { class: "file-head micro-label" }, el("span"), el("span", { text: "Name" }), el("span", { class: "right", text: "Size" }), el("span", { class: "right", text: "Modified" })),
        this.list, this.ask,
        el("footer", { class: "pane-bar" }, this.foot, this.copyButton));
      this.list.addEventListener("keydown", (e) => {
        if ((e.key === "Delete" || e.key === "Backspace") && this.picked.size) this.askDelete();
        if (e.key === "a" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); this.visible().forEach((x) => this.picked.add(x.path)); this.render(); }
      });
    }

    visible() { return this.entries.filter((e) => showHidden || !e.name.startsWith(".")); }

    async open(path) {
      this.list.classList.add("loading");
      try {
        const found = await call("GET", `${base}?side=${this.side}&path=${encodeURIComponent(path)}`);
        if (found.path !== this.path) this.picked.clear();
        Object.assign(this, { path: found.path, parent: found.parent, entries: found.entries });
        for (const p of [...this.picked]) if (!this.entries.some((e) => e.path === p)) this.picked.delete(p);
        this.showCrumbs();
        this.render();
      } catch (e) {
        say(e.message, "danger");
        this.showCrumbs();
      } finally {
        this.list.classList.remove("loading");
      }
    }

    up() { if (this.parent) this.open(this.parent); }

    showCrumbs() {
      this.pathInput.hidden = true;
      this.crumbs.hidden = false;
      this.crumbs.replaceChildren();
      const parts = this.path.split("/").filter(Boolean);
      const go = (p) => el("button", { class: "crumb", type: "button", onclick: () => this.open(p) });
      const root = go("/");
      root.textContent = "/";
      this.crumbs.append(root);
      parts.forEach((part, i) => {
        const b = go("/" + parts.slice(0, i + 1).join("/"));
        b.textContent = part;
        if (i) this.crumbs.append(el("span", { class: "crumb-sep", text: "/" }));
        this.crumbs.append(b);
      });
      this.crumbs.scrollLeft = this.crumbs.scrollWidth;
    }

    editPath() {
      this.crumbs.hidden = true;
      this.pathInput.hidden = false;
      this.pathInput.value = this.path;
      this.pathInput.focus();
      this.pathInput.select();
    }

    render() {
      const rows = this.visible();
      this.list.replaceChildren();
      if (!rows.length) this.list.append(el("div", { class: "file-empty text-meta", text: this.entries.length ? "Only hidden files here." : "Empty folder." }));
      rows.forEach((entry, index) => {
        const picked = this.picked.has(entry.path);
        const box = el("input", { type: "checkbox", "aria-label": `Pick ${entry.name}`, tabindex: "-1" });
        box.checked = picked;
        const name = el("span", { class: "file-name", title: entry.name + (entry.link ? " (link)" : "") }, icon(entry.folder ? "folder" : "file"), el("span", { text: entry.name }));
        if (entry.link) name.append(el("span", { class: "faint", text: " ↪" }));
        const row = el("div", { class: `file-row${picked ? " picked" : ""}${entry.folder ? " is-folder" : ""}`, role: "option", "aria-selected": String(picked) },
          box, name, el("span", { class: "right faint", text: size(entry.size) }), el("span", { class: "right faint", text: when(entry.modified) }));
        row.dataset.path = entry.path;
        row.addEventListener("click", (e) => {
          if (e.target === box || e.metaKey || e.ctrlKey) this.toggle(entry.path, index);
          else if (e.shiftKey && this.last !== null) this.range(index);
          else if (entry.folder) this.open(entry.path);
          else {
            this.picked.clear();
            this.toggle(entry.path, index);
            // The second click of a double one: the first drew the rows again, so the browser sends no dblclick.
            if (e.detail === 2) this.edit();
          }
        });
        this.list.append(row);
      });
      const files = this.visible().filter((e) => !e.folder).length;
      const folders = this.visible().length - files;
      this.foot.textContent = this.picked.size
        ? `${this.picked.size} picked`
        : `${folders} folder${folders === 1 ? "" : "s"}, ${files} file${files === 1 ? "" : "s"}`;
      this.copyButton.disabled = !this.picked.size || busy;
      if (this.editButton) this.editButton.disabled = !this.editable();
      this.renameButton.disabled = this.picked.size !== 1;
      this.deleteButton.disabled = !this.picked.size;
    }

    // The one file picked on this Mac, if it's just one.
    editable() {
      const [path] = this.picked.size === 1 ? this.picked : [];
      const entry = this.entries.find((e) => e.path === path);
      return this.side === "local" && entry && !entry.folder ? entry : null;
    }

    edit() {
      const entry = this.editable();
      if (!entry) return;
      window.openInLo9i(this.path, entry.name);
      // Its size and date, once the user is back.
      addEventListener("focus", () => this.open(this.path), { once: true });
    }

    toggle(path, index) {
      if (this.picked.has(path)) this.picked.delete(path);
      else this.picked.add(path);
      this.last = index;
      this.render();
    }

    range(index) {
      const rows = this.visible();
      const [a, b] = [Math.min(this.last, index), Math.max(this.last, index)];
      for (let i = a; i <= b; i++) this.picked.add(rows[i].path);
      this.render();
    }

    // A name typed in the list: a new folder's in a row at the top, or the picked one's in place of its name.
    nameField(initial, done) {
      const input = el("input", { class: "input mono-input name-input", value: initial, spellcheck: "false" });
      let finished = false;
      const finish = (keep) => {
        if (finished) return;
        finished = true;
        const value = input.value.trim();
        if (keep && value && value !== initial) done(value);
        else this.render();
      };
      input.addEventListener("keydown", (e) => {
        if (e.key === "Enter") { e.preventDefault(); finish(true); }
        if (e.key === "Escape") finish(false);
        e.stopPropagation();
      });
      input.addEventListener("blur", () => finish(false));
      return input;
    }

    startNewFolder() {
      const input = this.nameField("", async (name) => {
        try {
          await call("POST", `${base}/folder`, { side: this.side, path: `${this.path.replace(/\/$/, "")}/${name}` });
          await this.open(this.path);
          say(`Made ${name}.`, "muted");
        } catch (e) { say(e.message, "danger"); this.render(); }
      });
      this.list.prepend(el("div", { class: "file-row editing" }, el("span"), el("span", { class: "file-name" }, icon("folder"), input)));
      this.list.scrollTop = 0;
      input.focus();
    }

    startRename() {
      const [path] = this.picked;
      const row = [...this.list.children].find((r) => r.dataset.path === path);
      if (!row) return;
      const entry = this.entries.find((e) => e.path === path);
      const input = this.nameField(entry.name, async (name) => {
        try {
          const done = await call("POST", `${base}/rename`, { side: this.side, path, name });
          this.picked = new Set([done.path]);
          await this.open(this.path);
        } catch (e) { say(e.message, "danger"); this.render(); }
      });
      row.querySelector(".file-name").replaceChildren(icon(entry.folder ? "folder" : "file"), input);
      input.focus();
      const dot = entry.folder ? -1 : entry.name.lastIndexOf(".");
      input.setSelectionRange(0, dot > 0 ? dot : entry.name.length);
    }

    askDelete() {
      const paths = [...this.picked];
      if (!paths.length) return;
      const names = paths.map((p) => p.split("/").pop());
      const what = names.length === 1 ? names[0] : `${names.length} items`;
      const where = this.side === "host" ? host : "this Mac";
      const hide = () => { this.ask.hidden = true; this.ask.replaceChildren(); this.list.focus(); };
      const yes = el("button", { class: "btn btn--sm btn--danger", type: "button", onclick: async () => {
        yes.disabled = true;
        try {
          await call("POST", `${base}/delete`, { side: this.side, paths });
          hide();
          this.picked.clear();
          await this.open(this.path);
          say(`Deleted ${what} from ${where}.`, "muted");
        } catch (e) { hide(); say(e.message, "danger"); await this.open(this.path); }
      } }, "Delete");
      this.ask.replaceChildren(
        el("span", { text: `Delete ${what} from ${where}, with everything in ${names.length === 1 ? "it" : "them"}?` }),
        el("span", { class: "pane-ask-actions" }, el("button", { class: "btn btn--sm btn--ghost", type: "button", onclick: hide }, "Cancel"), yes));
      this.ask.hidden = false;
      yes.focus();
    }
  }

  const local = new Pane("local", "This Mac", "Copy to host →");
  const remote = new Pane("host", host, "← Copy to Mac");
  local.other = remote;
  remote.other = local;

  async function copy(from, overwrite = false) {
    const to = from.other;
    const direction = from.side === "local" ? "upload" : "download";
    const paths = [...from.picked];
    try {
      const job = await call("POST", `${base}/copy`, { direction, paths, destination: to.path, overwrite });
      follow(job, from, to);
    } catch (e) {
      if (e.names) {
        say(`${e.message} Replace files with the same names? Folders are merged.`, "warn-text",
          el("button", { class: "btn btn--sm btn--neutral", type: "button", onclick: () => copy(from, true) }, "Replace"),
          el("button", { class: "btn btn--sm btn--ghost", type: "button", onclick: () => say("") }, "Cancel"));
      } else say(e.message, "danger");
    }
  }

  function follow(job, from, to) {
    busy = true;
    from.render();
    to.render();
    const where = to.side === "host" ? host : "this Mac";
    const bar = el("progress", { class: "files-progress", max: "1", value: "0" });
    const cancel = el("button", { class: "btn btn--sm btn--ghost", type: "button", onclick: async () => {
      cancel.disabled = true;
      try { await call("POST", `${base}/copies/${job.id}/cancel`); } catch {}
    } }, "Cancel");
    const text = el("span", { class: "files-status-text" });
    status.replaceChildren(text, bar, el("span", { class: "files-status-actions" }, cancel));
    const tick = async () => {
      try { job = await call("GET", `${base}/copies/${job.id}`); }
      catch (e) { busy = false; say(e.message, "danger"); return; }
      const total = job.total_bytes || 0;
      if (job.state === "running") {
        bar.value = total ? job.bytes / total : 0;
        text.textContent = job.total_files
          ? `Copying to ${where}: ${job.files} of ${job.total_files} files · ${size(job.bytes)} of ${size(total)}`
          : `Copying to ${where}…`;
        setTimeout(tick, 500);
        return;
      }
      busy = false;
      const folders = job.folders ? `, ${job.folders} folder${job.folders === 1 ? "" : "s"}` : "";
      const skipped = job.skipped.length ? ` Skipped ${job.skipped.length}: ${job.skipped.join("; ")}.` : "";
      if (job.state === "done") {
        from.picked.clear();
        say(`Copied ${job.files} file${job.files === 1 ? "" : "s"}${folders} (${size(job.bytes)}) to ${where}.${skipped}`, "success");
      } else if (job.state === "cancelled") say(`Cancelled: ${job.files} file${job.files === 1 ? "" : "s"} copied before it stopped.`, "muted");
      else say(job.error, "danger");
      await Promise.all([to.open(to.path), from.open(from.path)]);
    };
    tick();
  }

  const hiddenToggle = el("label", { class: "check files-hidden" }, el("input", { type: "checkbox" }), "Hidden files");
  const hiddenBox = hiddenToggle.querySelector("input");
  hiddenBox.checked = showHidden;
  hiddenBox.addEventListener("change", () => {
    showHidden = hiddenBox.checked;
    localStorage.setItem(HIDDEN_KEY, showHidden ? "show" : "hide");
    local.render();
    remote.render();
  });

  panel.replaceChildren(
    el("div", { class: "panel-head files-head" },
      el("div", {}, el("h2", { class: "text-heading", text: "Files" }), el("p", { class: "text-meta", text: `This Mac and ${host}, over SFTP` })),
      hiddenToggle),
    el("div", { class: "files-panes" }, local.node, remote.node),
    status);

  // Nothing connects until the panel is first open.
  const start = () => {
    if (started || panel.hidden) return;
    started = true;
    local.open("");
    remote.open("");
  };
  new MutationObserver(start).observe(panel, { attributes: true, attributeFilter: ["hidden"] });
  start();
})();
