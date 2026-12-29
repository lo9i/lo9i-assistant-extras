// The editor of a project's file (_editor.html), opened from the tree in its details (_files.html). CodeMirror
// (codemirror.js, built in codemirror/) is loaded with the first file. The server refuses to save over a file that
// changed since it was read (files.py), and unsaved changes are asked about before they're lost: here when another file
// is opened or this one closed, by the browser when the page is left, and by lo9i's web app, told of them, when the
// user goes to another of its pages (its clients/web lib/pages.ts, UNSAVED).
const editor = (() => {
  const card = document.getElementById("editor");
  if (!card) return null;
  const words = JSON.parse(card.dataset.words);
  const button = (name) => card.querySelector(`[name=${name}]`);
  const [title, note, code] = [".toolbar h2", ".note", ".code"].map((part) => card.querySelector(part));
  // The file shown: {project, path, version, view}; no view for one that can't be edited.
  let open = null;
  let asked = 0; // A file clicked while another loads wins.
  let saving = false;
  let unsaved = false;

  const isDark = () => document.documentElement.dataset.theme !== "light";
  new MutationObserver(() => open?.view?.setDark(isDark())).observe(document.documentElement, {
    attributeFilter: ["data-theme"],
  });

  function update() {
    const changed = open?.view?.changed() ?? false;
    button("save").disabled = !changed || saving;
    if (changed === unsaved) return;
    unsaved = changed;
    if (window.parent !== window) window.parent.postMessage({ type: "lo9i:unsaved", unsaved }, "*");
  }

  /** Says `text` above the file, with a button per answer: [label, what it does]. */
  function say(text, ...answers) {
    note.hidden = !text;
    note.querySelector("span").textContent = text;
    note.querySelector(".buttons").replaceChildren(
      ...answers.map(([label, act]) => {
        const answer = document.createElement("button");
        answer.className = "small";
        answer.textContent = label;
        answer.onclick = () => (say(""), act());
        return answer;
      }),
    );
  }

  /** Goes on with `act`, asking first when it would lose changes. */
  function leaving(act) {
    if (!unsaved) return act();
    say(words.unsaved, [words.keep, () => open.view.focus()], [words.discard, act]);
  }

  function mark() {
    for (const file of document.querySelectorAll(".files .file")) {
      const shown = open?.path === file.dataset.path && open.project === file.closest("[data-project]").dataset.project;
      file.toggleAttribute("aria-current", shown);
    }
  }

  function show(file, content) {
    open?.view?.destroy();
    open = file;
    say("");
    title.textContent = title.title = file?.path ?? "";
    code.replaceChildren(...(content ? [content] : []));
    card.hidden = !file;
    button("find").hidden = button("save").hidden = Boolean(content);
    update();
    mark();
  }

  async function load(project, path) {
    const turn = ++asked;
    try {
      const [answer, { createEditor }] = await Promise.all([
        fetch(`file?${new URLSearchParams({ p: project, path })}`, { cache: "no-store" }),
        import(new URL(card.dataset.bundle, document.baseURI)),
      ]);
      const found = answer.ok ? await answer.json() : await answer.text();
      if (turn !== asked) return;
      if (!answer.ok) {
        // Too large or not text: said in its place. Anything else is an error.
        if (![413, 415].includes(answer.status)) return toast(found || words.error);
        const why = document.createElement("p");
        why.className = "empty pad";
        why.textContent = found;
        show({ project, path }, why);
        return card.scrollIntoView({ block: "nearest" });
      }
      show({ project, path, version: found.version });
      open.view = createEditor({
        parent: code,
        name: path.split("/").pop(),
        text: found.text,
        dark: isDark(),
        label: path,
        phrases: words.find,
        onChange: update,
        onSave: save,
      });
      open.view.focus();
      // Stacked on a narrow page the editor sits above the tree the file was clicked in: bring it into sight.
      card.scrollIntoView({ block: "nearest" });
    } catch {
      if (turn === asked) toast(words.error);
    }
  }

  async function save() {
    if (saving || !unsaved) return;
    const file = open;
    const { text, done } = file.view.toSave();
    saving = true;
    update();
    try {
      const answer = await fetch("file", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ p: file.project, path: file.path, text, version: file.version }),
      });
      if (answer.ok) {
        file.version = (await answer.json()).version;
        if (file === open) {
          say("");
          done();
        }
      } else if (answer.status === 409) {
        const why = await answer.text();
        if (file === open) say(why, [words.reload, () => load(file.project, file.path)]);
      } else toast((await answer.text()) || words.error);
    } catch {
      toast(words.error);
    } finally {
      saving = false;
      update();
    }
  }

  button("save").onclick = save;
  button("find").onclick = () => open.view.find();
  button("close").onclick = () => leaving(() => (asked++, show(null)));
  addEventListener("beforeunload", (e) => unsaved && e.preventDefault());
  document.body.addEventListener("htmx:afterSettle", mark);
  // Back to a page htmx kept draws it from its HTML: this card, with its file, takes the drawn one's place.
  document.body.addEventListener("htmx:historyRestore", () => {
    document.getElementById("editor")?.replaceWith(card);
    mark();
  });

  return {
    /** The file of a row of the tree. */
    open(row) {
      const { path } = row.dataset;
      const { project } = row.closest("[data-project]").dataset;
      if (open?.view && open.path === path && open.project === project) return open.view.focus();
      leaving(() => load(project, path));
    },
  };
})();
