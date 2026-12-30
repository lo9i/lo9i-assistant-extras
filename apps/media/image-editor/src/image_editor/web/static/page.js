// The page: the last images, opening and saving one, and what the toolbar does with the canvas (canvas.js).
(() => {
  const $ = (id) => document.getElementById(id);
  const words = JSON.parse($("words").textContent);
  const lang = document.documentElement.lang;
  const say = (key, values = {}) => words[key].replace(/\{(\w+)\}/g, (_, name) => values[name]);
  const EVERY_MS = 4000;
  // How long after a change its draft is kept.
  const DRAFT_MS = 300;
  // The images the Recent menu shows.
  const RECENT = 10;

  let library = { stamp: null, images: [] };
  // The open image as the server has it (library.py's details), and which of its versions is on the canvas.
  let open = null;
  let version = null;
  let saving = false;

  // --- Words ---

  function toast(text, bad = false) {
    const el = $("toast");
    el.className = bad ? "banner" : "notice";
    el.textContent = text;
    el.hidden = false;
    clearTimeout(toast.timer);
    toast.timer = setTimeout(() => (el.hidden = true), 4000);
  }

  const weight = (bytes) => {
    const [amount, unit] = bytes < 1e6 ? [Math.max(1, bytes / 1e3), "kilobyte"] : [bytes / 1e6, "megabyte"];
    const digits = unit === "kilobyte" ? 0 : 1;
    return new Intl.NumberFormat(lang, { style: "unit", unit, maximumFractionDigits: digits }).format(amount);
  };
  const when = (iso) => {
    const date = new Date(iso);
    const today = date.toDateString() === new Date().toDateString();
    return new Intl.DateTimeFormat(lang, today ? { timeStyle: "short" } : { dateStyle: "medium" }).format(date);
  };

  function ask(title, text, yes) {
    $("ask-title").textContent = title;
    $("ask-text").textContent = text;
    $("ask-yes").textContent = yes;
    return answered($("ask"));
  }
  const answered = async (dialog) => (await answer(dialog)) === "yes";
  // The value of the button pressed; "" when it was cancelled.
  function answer(dialog) {
    dialog.returnValue = "";
    dialog.showModal();
    return new Promise((done) => dialog.addEventListener("close", () => done(dialog.returnValue), { once: true }));
  }
  for (const dialog of document.querySelectorAll("dialog")) {
    dialog.querySelector("[data-close]").addEventListener("click", () => dialog.close());
    dialog.addEventListener("mousedown", (e) => e.target === dialog && dialog.close());
  }

  // --- The server ---

  async function request(url, options = {}) {
    let answer;
    try {
      answer = await fetch(url, { ...options, headers: { "X-Image-Editor-Language": lang } });
    } catch {
      throw new Error(words.error);
    }
    const body = await answer.json().catch(() => ({}));
    if (!answer.ok) throw new Error(body.error ?? words.error);
    return body;
  }
  const send = (url, blob, name) => {
    const body = new FormData();
    body.append("file", blob, name);
    return request(url, { method: "POST", body });
  };
  // For what the user asked for: what went wrong is told.
  const doing = (work) => (...args) => work(...args).catch((e) => toast(e.message, true));

  // --- The library ---

  async function readLibrary() {
    const read = await request("library");
    if (read.stamp === library.stamp) return false;
    library = read;
    drawRecent();
    return true;
  }

  const recents = $("recents");

  function drawRecent() {
    $("no-images").hidden = library.images.length > 0;
    $("images").replaceChildren(
      ...library.images.slice(0, RECENT).map((image) => {
        const row = $("row").content.firstElementChild.cloneNode(true);
        row.classList.toggle("selected", image.id === open?.id);
        row.querySelector(".thumb").src = `images/${image.id}/thumb?v=${image.version}`;
        row.querySelector(".name").textContent = image.name;
        row.querySelector(".pixels").textContent = `${image.width} × ${image.height}`;
        row.querySelector(".pick").addEventListener("click", () => {
          recents.hidePopover();
          if (image.id !== open?.id) doing(pick)(image.id);
        });
        row.querySelector(".remove").addEventListener("click", async () => {
          await doing(remove)(image);
          // Asking closed it: it's back, for the next one.
          recents.showPopover();
        });
        return row;
      }),
    );
  }

  // The browser closes it on Esc and a click outside; one outside the page's frame only takes the focus away.
  recents.addEventListener("beforetoggle", (e) => {
    if (e.newState !== "open") return;
    const button = $("recent").getBoundingClientRect();
    recents.style.top = `${button.bottom + 6}px`;
    recents.style.left = `${button.left}px`;
    recents.style.maxHeight = `${innerHeight - button.bottom - 16}px`;
  });
  addEventListener("blur", () => recents.hidePopover());

  async function remove(image) {
    if (!(await ask(words.remove_title, say("remove_ask", { name: image.name }), words.remove))) return;
    await request(`images/${image.id}`, { method: "DELETE" });
    if (open?.id === image.id) close();
    toast(words.removed);
    await readLibrary();
  }

  async function upload(file) {
    if (!file || !(await leaving())) return;
    const added = await send("images", file, file.name || "image.png");
    await show(added);
    await readLibrary();
  }

  // --- The open image ---

  // What shows only with one.
  const WITH_IMAGE = ["which", "opened", "drawing", "stage"];

  // One at a time: what's sent of the open image, in its order.
  let sending = Promise.resolve();
  const queued = (work) => (sending = sending.catch(() => {}).then(work));

  // Changes not saved are kept in the server, as the image's draft, to go on with them later. `kept` is the step it
  // has, null for none.
  let kept = null;
  let timer;
  const unkept = () => Boolean(open) && (editor.dirty ? editor.step !== kept : kept !== null);

  function keepSoon() {
    clearTimeout(timer);
    if (unkept()) timer = setTimeout(() => keep().catch(() => {}), DRAFT_MS);
  }

  function keep() {
    clearTimeout(timer);
    return queued(async () => {
      if (!unkept()) return;
      const [id, step] = [open.id, editor.dirty ? editor.step : null];
      if (step) await send(`images/${id}/draft?base=${version}`, await encoded(step), "draft.png");
      else await request(`images/${id}/draft`, { method: "DELETE" });
      if (open?.id === id) kept = step;
    });
  }

  async function encoded(canvas, type = "image/png", quality = undefined) {
    const blob = await new Promise((done) => canvas.toBlob(done, type, quality));
    if (!blob) throw new Error(words.error_too_large);
    return blob;
  }

  // The user's yes to losing the changes; nothing to ask without any.
  async function discarded() {
    editor.cancel();
    if (!editor.dirty) return true;
    if (!(await ask(words.discard_title, words.discard_ask, words.discard))) return false;
    editor.discard();
    return true;
  }

  async function discard() {
    if (await discarded()) await closeSettled();
  }

  // To another image: this one's changes stay in its draft. When they can't be kept (it was removed), the user says.
  async function leaving() {
    editor.cancel();
    return keep().then(() => true, discarded);
  }

  async function pick(id) {
    if (await leaving()) await show(await request(`images/${id}/details`));
  }

  // Only the last image asked for is shown, when another is picked while one loads.
  let asked = 0;
  async function loaded(src) {
    const image = new Image();
    image.src = src;
    try {
      await image.decode();
    } catch {
      throw new Error(words.error);
    }
    return image;
  }

  // With its draft, or, given a version's `number`, that one as it's saved.
  async function show(details, number = null) {
    const turn = ++asked;
    const draft = number === null ? details.draft : null;
    number ??= draft?.base ?? details.version;
    const [image, drawn] = await Promise.all([
      loaded(`images/${details.id}/file?v=${number}`),
      draft && loaded(`images/${details.id}/draft?at=${encodeURIComponent(draft.updated_at)}`),
    ]);
    // What was drawn on the one before meanwhile.
    if (turn === asked) await keep();
    if (turn !== asked) return;
    [open, version, kept] = [details, number, null];
    for (const id of WITH_IMAGE) $(id).hidden = false;
    $("nothing").hidden = true;
    editor.load(image);
    drawOpen();
    if (drawn) {
      editor.restore(drawn);
      kept = editor.step;
    }
    place(details.page_path);
    request(`images/${details.id}/opened`, { method: "POST" }).catch(() => {});
  }

  function close() {
    asked++;
    open = version = kept = null;
    for (const id of WITH_IMAGE) $(id).hidden = true;
    $("nothing").hidden = false;
    $("name").textContent = words.title;
    drawState();
    place("");
  }

  // Closed by the user, so coming back doesn't open it again.
  async function closeImage() {
    editor.cancel();
    if (editor.dirty) {
      const said = await answer($("close-dialog"));
      if (!said) return;
      if (said === "save") await save();
      else editor.discard();
    }
    await closeSettled();
  }

  // With its changes saved or discarded: its draft goes too.
  async function closeSettled() {
    await keep();
    await request("opened", { method: "DELETE" });
    close();
  }

  // The page's address, so reading it again opens the same image. The app's theme and language stay in it.
  function place(path) {
    history.replaceState(null, "", new URL(path + location.search, document.baseURI));
    drawRecent();
    card?.about(open?.name ?? words.title);
  }

  function drawOpen() {
    $("name").textContent = open.name;
    $("version").replaceChildren(
      ...open.versions
        .map((v) => new Option(`${say("version_n", { n: v.number })} · ${words[`by_${v.made_by}`] ?? v.made_by}`, v.number))
        .reverse(),
    );
    $("version").value = version;
    // As Paint leaves it: white, unless the file can have nothing there.
    editor.background = ["PNG", "WEBP"].includes(shown().format) ? null : "#ffffff";
    drawState();
  }

  const shown = () => open.versions.find((v) => v.number === version);

  async function save() {
    editor.cancel();
    if (!open || saving || !editor.dirty) return;
    saving = true;
    drawState();
    const [image, base, step] = [open, version, editor.step];
    try {
      await queued(async () => {
        const saved = await send(`images/${image.id}/versions?base=${base}`, await encoded(step), "image.png");
        toast(say("saved", { n: saved.version }));
        if (open?.id !== saved.id) return;
        // Its draft went with it.
        [open, version, kept] = [saved, saved.version, null];
        editor.saved(step);
        drawOpen();
      });
      await readLibrary();
    } finally {
      saving = false;
      drawState();
    }
  }

  // The file as it's saved, or, with changes, what the canvas shows, in the same format when the browser writes it.
  async function download() {
    editor.cancel();
    const link = document.createElement("a");
    link.download = "";
    if (editor.dirty) {
      const format = shown().format;
      const type = format === "PNG" ? "image/png" : `image/${format.toLowerCase()}`;
      const blob = await encoded(editor.canvas, type, 0.92);
      link.download = `${open.name}.${blob.type.split("/")[1].replace("jpeg", "jpg")}`;
      link.href = URL.createObjectURL(blob);
      setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
    } else link.href = `images/${open.id}/file?v=${version}&download=true`;
    link.click();
  }

  // --- Copying and pasting ---

  // What was copied here last. The computer's clipboard gets a mark that says so, and the picture too where the
  // browser lets a framed page write one (lo9i's frame gives no permission for it), so pasting tells what was copied
  // last: this, or an image from another app.
  const MARK = "application/x-lo9i-image-editor";
  let clipboard = null;

  function copy() {
    const canvas = editor.copy();
    if (!canvas) return;
    const copied = (clipboard = { canvas, mark: crypto.randomUUID?.() ?? `${Date.now()}`, marked: false });
    // The mark is given to the browser's own copy, which needs something selected to happen everywhere.
    const field = Object.assign(document.createElement("textarea"), { value: " " });
    const focused = document.activeElement;
    document.body.append(field);
    field.select();
    field.addEventListener("copy", (e) => {
      e.preventDefault();
      e.stopPropagation();
      e.clipboardData.setData(MARK, copied.mark);
      copied.marked = true;
    });
    document.execCommand("copy");
    field.remove();
    focused?.focus?.({ preventScroll: true });
    try {
      const picture = new Promise((done, failed) => canvas.toBlob((blob) => (blob ? done(blob) : failed()), "image/png"));
      navigator.clipboard.write([new ClipboardItem({ "image/png": picture })]).catch(() => {});
    } catch {
      // Not in this browser: it's still pasted here.
    }
    drawState();
  }

  function cut() {
    copy();
    editor.remove();
  }

  // On the open image, to be moved; without one, it's added to the library.
  async function paste(e) {
    if (document.querySelector("dialog[open]") || e.target.matches?.("input[type=text]")) return;
    const file = [...(e.clipboardData?.files ?? [])].find((f) => f.type.startsWith("image/"));
    const own = clipboard && (!clipboard.marked || e.clipboardData?.getData(MARK) === clipboard.mark);
    if (!open) return file && upload(file);
    if (own) return editor.paste(clipboard.canvas);
    if (!file) return;
    const image = open;
    const picture = await createImageBitmap(file).catch(() => null);
    if (!picture) throw new Error(words.error_unreadable);
    if (open === image) editor.paste(picture);
    picture.close();
  }

  // --- The toolbar ---

  const editor = new Editor(
    { picture: $("picture"), overlay: $("overlay"), marquee: $("marquee"), paper: $("paper"), stage: $("stage"), typing: $("typing") },
    () => drawState(),
    ({ scale, farthest, closest }) => {
      $("zoom-fit").textContent = `${Math.round(scale * 100)}%`;
      action("zoom_out").disabled = farthest;
      action("zoom_in").disabled = closest;
    },
  );
  const tools = [...document.querySelectorAll("[data-tool]")];
  const action = (name) => document.querySelector(`[data-action=${name}]`);

  function drawState() {
    const dirty = Boolean(open) && editor.dirty;
    $("save").disabled = !dirty || saving;
    $("unsaved").hidden = $("discard").hidden = !dirty;
    $("discard").disabled = $("close").disabled = saving;
    keepSoon();
    if (!open) return;
    for (const button of tools) button.setAttribute("aria-pressed", String(button.dataset.tool === editor.tool));
    action("undo").disabled = !editor.canUndo;
    action("redo").disabled = !editor.canRedo;
    // What can be done with a selection is where the color and the width are, which selecting doesn't use. Its room is
    // kept until there's one, so the toolbar keeps its height and the image its place.
    const selecting = editor.tool === "select";
    $("options").hidden = selecting || ["blur", "pixelate"].includes(editor.tool);
    $("selecting").hidden = !selecting;
    $("selecting").classList.toggle("is-idle", !editor.selected);
    action("paste").hidden = !clipboard;
    const file = shown();
    const size = `${editor.width} × ${editor.height} px`;
    $("facts").textContent = [size, ...(dirty ? [] : [weight(file.bytes), when(file.created_at)])].join(" · ");
    // One slider: the text's size while writing, the line's width otherwise.
    const writing = editor.tool === "text";
    const side = Math.max(editor.width, editor.height);
    $("stroke-label").textContent = writing ? words.font_size : words.stroke;
    $("stroke").min = writing ? 8 : 1;
    $("stroke").max = writing ? Math.max(120, Math.round(side / 4)) : Math.max(40, Math.round(side / 20));
    $("stroke").value = writing ? editor.fontSize : editor.stroke;
    $("stroke-value").textContent = `${$("stroke").value} px`;
  }

  for (const button of tools) button.addEventListener("click", () => (editor.tool = button.dataset.tool));
  const actions = {
    rotate_left: () => editor.rotate(false),
    rotate_right: () => editor.rotate(true),
    flip_h: () => editor.flip(true),
    flip_v: () => editor.flip(false),
    resize: () => resize(),
    zoom_out: () => editor.zoomOut(),
    zoom_in: () => editor.zoomIn(),
    undo: () => editor.undo(),
    redo: () => editor.redo(),
    crop: () => editor.crop(),
    copy: () => copy(),
    cut: () => cut(),
    paste: () => editor.paste(clipboard.canvas),
    delete: () => editor.remove(),
  };
  for (const [name, run] of Object.entries(actions)) action(name).addEventListener("click", run);

  $("color").addEventListener("input", (e) => {
    editor.color = e.target.value;
  });
  $("stroke").addEventListener("input", (e) => {
    editor[editor.tool === "text" ? "fontSize" : "stroke"] = Number(e.target.value);
    $("stroke-value").textContent = `${e.target.value} px`;
  });

  async function resize() {
    editor.cancel();
    const { width, height, proportions } = $("resize-dialog").querySelector("form").elements;
    [width.value, height.value] = [editor.width, editor.height];
    const follow = (from, to, ratio) => () => {
      if (proportions.checked && from.value > 0) to.value = Math.max(1, Math.round(from.value * ratio));
    };
    width.oninput = follow(width, height, editor.height / editor.width);
    height.oninput = follow(height, width, editor.width / editor.height);
    proportions.onchange = width.oninput;
    if (await answered($("resize-dialog"))) editor.resize(Number(width.value), Number(height.value));
  }

  // --- The rest of the page ---

  $("save").addEventListener("click", doing(save));
  $("discard").addEventListener("click", doing(discard));
  $("close").addEventListener("click", doing(closeImage));
  $("zoom-fit").addEventListener("click", () => editor.zoomFit());
  $("download").addEventListener("click", doing(download));
  $("open").addEventListener("click", () => $("file").click());
  $("file").addEventListener("change", (e) => {
    doing(upload)(e.target.files[0]);
    e.target.value = "";
  });
  $("version").addEventListener(
    "change",
    doing(async (e) => {
      const number = Number(e.target.value);
      // The draft is of the version it was drawn on, so another one starts without it.
      if (await discarded()) await show(open, number);
      else $("version").value = version;
    }),
  );

  const dropping = (on) => $("editor").classList.toggle("is-over", on);
  addEventListener("dragover", (e) => {
    if (!e.dataTransfer?.types.includes("Files")) return;
    e.preventDefault();
    dropping(true);
  });
  addEventListener("dragleave", (e) => e.relatedTarget === null && dropping(false));
  addEventListener("drop", (e) => {
    dropping(false);
    if (!e.dataTransfer?.files.length) return;
    e.preventDefault();
    doing(upload)(e.dataTransfer.files[0]);
  });
  addEventListener("paste", doing(paste));

  addEventListener("keydown", (e) => {
    if (!open || document.querySelector("dialog[open], :popover-open")) return;
    const key = e.key.toLowerCase();
    const command = e.metaKey || e.ctrlKey;
    if (command && key === "s") doing(save)();
    else if (command && ["+", "="].includes(key)) editor.zoomIn();
    else if (command && ["-", "_"].includes(key)) editor.zoomOut();
    else if (command && key === "0") editor.zoomFit();
    else if (e.target.matches("input[type=text]")) return;
    else if (command && key === "z") e.shiftKey ? editor.redo() : editor.undo();
    else if (e.key === "Escape") editor.cancel();
    else if (command && key === "a") editor.selectAll();
    else if (!editor.selected) return;
    else if (command && key === "c") copy();
    else if (command && key === "x") cut();
    else if (e.key === "Delete" || e.key === "Backspace") editor.remove();
    else return;
    e.preventDefault();
  });
  // Leaving for the rest of the app takes the focus first: what was just drawn is kept without waiting.
  for (const event of ["blur", "pagehide"]) addEventListener(event, () => keep().catch(() => {}));

  // lo9i's Ask card (its docs/ask-card.md): questions about the open image go to the assistant with where it is. Only
  // its path and size, never its name, which whoever sent the file gave it (server.yaml's own_data).
  const card = window.lo9i?.offerAsk?.({
    about: words.title,
    getContext: () => {
      if (!open) return "The Image editor page has no image open.";
      const file = shown();
      const path = open.path.replace(/[^/]+$/, file.file);
      const said = [
        `Open on the Image editor page: image ${open.id} of the library (${open.page_path}), version ${version} of ${open.versions.length}.`,
        `Its file: ${path}, ${file.width}x${file.height} pixels, ${file.format}.`,
      ];
      if (editor.dirty) said.push(`It has changes drawn on the page that aren't saved, so they aren't in that file; it's now ${editor.width}x${editor.height} pixels.`);
      return said.join("\n");
    },
  });

  // What the assistant changes shows by itself: the library, and the open image when it had no changes of its own and
  // showed its latest version.
  async function look() {
    if (document.hidden || saving || !(await readLibrary()) || !open) return;
    const id = open.id;
    const now = library.images.find((image) => image.id === id);
    if (!now) return editor.dirty ? undefined : close();
    if (now.version === open.version) return;
    const wasLatest = version === open.version;
    const details = await request(`images/${id}/details`);
    if (open?.id !== id || saving) return;
    if (wasLatest && !editor.dirty && !editor.selected && $("typing").hidden) return show(details);
    open = details;
    drawOpen();
  }

  (async () => {
    const id = Number($("screen").dataset.open);
    await doing(readLibrary)();
    if (id) await doing(pick)(id);
    for (;;) {
      await new Promise((resolve) => setTimeout(resolve, EVERY_MS));
      // One that fails (lo9i restarting) is asked again the next time, a draft that couldn't be kept too.
      await look().catch(() => {});
      if (unkept()) await keep().catch(() => {});
    }
  })();
})();
