// Sending a trip's PDF by email (_share_form.html), which takes a while: it says what it's doing, and then how it went.
// The PDF is made first, which leaves the map's pieces read for the one that's sent; closed until then, nothing is sent.
document.body.addEventListener("submit", async (e) => {
  const form = e.target;
  if (form.id !== "share-send") return;
  e.preventDefault();
  const button = form.querySelector("[type=submit]");
  if (button.disabled) return;
  const state = form.querySelector(".share-state");
  const cancel = form.querySelector("[data-cancel]");
  const headers = { "X-Trips-Language": document.documentElement.lang };
  const body = new FormData(form);
  const { making, sending, noPdf, unsure, close } = form.dataset;
  const says = (text) => {
    state.hidden = !text;
    state.querySelector("[data-state]").textContent = text;
  };
  // In the popup, or over the page when it was closed meanwhile.
  const fail = (text, className = "error") => {
    if (!form.isConnected) {
      toastIs("banner");
      return toast(text);
    }
    says("");
    button.disabled = false;
    cancel.textContent = cancelled;
    state.before(Object.assign(document.createElement("p"), { className, textContent: text, role: "alert" }));
  };
  const cancelled = cancel.textContent;
  form.querySelectorAll(".error, .share-unsure").forEach((old) => old.remove());
  button.disabled = true;

  // Without anyone to send it to, the answer says so at once.
  if (body.getAll("to").length || body.get("typed").trim()) {
    says(making);
    try {
      const pdf = await fetch(form.dataset.pdf, { headers });
      if (!pdf.ok) throw new Error();
      await pdf.arrayBuffer();
    } catch {
      return fail(noPdf);
    }
    if (!form.isConnected) return;
    says(sending);
    // From here on it can't be taken back.
    cancel.textContent = close;
  }

  let html;
  try {
    const answer = await fetch(form.action, { method: "POST", headers, body: new URLSearchParams(body) });
    if (!answer.ok) return fail((await answer.text()) || unsure);
    html = await answer.text();
  } catch {
    return fail(unsure, "share-unsure");
  }
  if (form.isConnected) {
    panel.innerHTML = html;
    htmx.process(panel);
    panel.querySelector("[autofocus]")?.focus();
    return;
  }
  const answer = new DOMParser().parseFromString(html, "text/html");
  toastIs(answer.querySelector(".share-sent") ? "notice" : "banner");
  toast(answer.querySelector("[data-told]").textContent);
});
