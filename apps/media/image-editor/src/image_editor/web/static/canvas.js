// The editor's canvas: the open image, drawn on by hand. One canvas has the image, in its own pixels; another over it
// shows what's being dragged until it's let go. What each step leaves is kept, to undo it.
//
//   const editor = new Editor({ picture, overlay, marquee, paper, stage, typing }, onchange, onzoom);
//   editor.load(image);          an <img> or another canvas
//   editor.tool = "arrow";       select, pencil, line, arrow, rectangle, ellipse, text, eraser, blur, pixelate
//   editor.color, editor.stroke, editor.fontSize
class Editor {
  // How many steps can be undone, and how many pixels they may take together (4 bytes each).
  static STEPS = 40;
  static KEPT_PIXELS = 150_000_000;
  static FONT = '"Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
  // How much of a region's shorter side the blur's or the squares' size is, as the tools' own (edits.py).
  static HIDDEN = 0.1;
  // The closest it's seen, in screen pixels for each of the image's, and how much closer each zoomIn gets.
  static CLOSEST = 16;
  // The farthest, and for an image so large that it nearly fits at that.
  static FARTHEST = 0.1;
  static FARTHEST_LARGE = 0.05;
  static ZOOM_STEP = 1.25;

  #parts;
  #onchange;
  #onzoom;
  // Screen pixels for each of the image's; null to fit the stage, whatever its size. How far the image's middle is from the stage's.
  #scale = null;
  #pan = { x: 0, y: 0 };
  // The fingers on the stage, and whether two of them are zooming.
  #fingers = new Map();
  #pinching = false;
  #steps = [];
  #at = -1;
  #saved = null;
  #tool = "pencil";
  #drag = null;
  #selection = null;

  color = "#0a84ff";
  stroke = 4;
  fontSize = 32;
  // What's left where the selection was taken from; null leaves it transparent.
  background = null;

  constructor(parts, onchange, onzoom = () => {}) {
    this.#parts = parts;
    this.#onchange = onchange;
    this.#onzoom = onzoom;
    const { overlay, marquee, stage, typing } = parts;
    overlay.addEventListener("pointerdown", (e) => this.#down(e));
    marquee.addEventListener("pointerdown", (e) => this.#grab(e));
    for (const each of [overlay, marquee]) {
      each.addEventListener("pointermove", (e) => this.#move(e));
      each.addEventListener("pointerup", (e) => this.#up(e));
      each.addEventListener("pointercancel", () => this.cancel());
    }
    // Around the image, a click takes the selection off too.
    stage.addEventListener("pointerdown", (e) => e.target === stage && this.cancel());
    typing.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.isComposing) this.write();
      else if (e.key === "Escape") this.#stopTyping();
      else return;
      e.preventDefault();
      e.stopPropagation();
    });
    typing.addEventListener("blur", () => this.write());
    new ResizeObserver(() => this.#fit()).observe(stage);
    this.#listenToZoom(stage);
  }

  // --- What it has ---

  get canvas() {
    return this.#parts.picture;
  }
  get width() {
    return this.canvas.width;
  }
  get height() {
    return this.canvas.height;
  }
  get dirty() {
    return this.#at >= 0 && this.#steps[this.#at] !== this.#saved;
  }
  get canUndo() {
    return this.#at > 0;
  }
  get canRedo() {
    return this.#at < this.#steps.length - 1;
  }
  get selected() {
    return this.#selection !== null;
  }
  get tool() {
    return this.#tool;
  }
  set tool(name) {
    this.cancel();
    this.#tool = name;
    this.#onchange();
  }
  // What it holds now, for `saved` to be told what a save on its way took.
  get step() {
    return this.#steps[this.#at];
  }

  load(image) {
    this.cancel();
    this.#scale = null;
    this.#replace(Editor.copy(image, image.naturalWidth || image.width, image.naturalHeight || image.height));
    this.#steps = [];
    this.#at = -1;
    // A line that shows on an image of this size without covering it.
    const side = Math.max(this.width, this.height);
    this.stroke = Math.max(2, Math.round(side / 200));
    this.fontSize = Math.max(14, Math.round(side / 30));
    this.#keep();
    this.#saved = this.step;
    this.#onchange();
  }

  // Another picture of it, as one more step: what was drawn before and not saved.
  restore(image) {
    this.cancel();
    this.#replace(image);
    this.#keep();
  }

  // Back to what's saved.
  discard() {
    this.load(this.#saved);
  }

  saved(step) {
    this.#saved = step;
    this.#onchange();
  }

  static copy(source, width = source.width, height = source.height) {
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext("2d");
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(source, 0, 0, width, height);
    return canvas;
  }

  // --- Steps ---

  #keep() {
    this.#steps.length = this.#at + 1;
    this.#steps.push(Editor.copy(this.canvas));
    const pixels = () => this.#steps.reduce((sum, step) => sum + step.width * step.height, 0);
    while (this.#steps.length > 2 && (this.#steps.length > Editor.STEPS || pixels() > Editor.KEPT_PIXELS)) this.#steps.shift();
    this.#at = this.#steps.length - 1;
    this.#onchange();
  }

  undo() {
    this.#go(-1);
  }
  redo() {
    this.#go(1);
  }
  #go(by) {
    this.cancel();
    if (!this.#steps[this.#at + by]) return;
    this.#at += by;
    this.#replace(this.step);
    this.#onchange();
  }

  // Puts another picture in the canvas, of its own size.
  #replace(source) {
    const { picture, overlay } = this.#parts;
    if (source.width !== this.width || source.height !== this.height) this.#scale = null;
    for (const canvas of [picture, overlay]) {
      canvas.width = source.width;
      canvas.height = source.height;
    }
    picture.getContext("2d").drawImage(source, 0, 0);
    this.#fit();
  }

  // --- Zoom ---

  // Every place is worked out from where the image shows (#point), so the tools work the same at any zoom.

  // The stage's room for the image, its middle on the screen, and the scale the image fits it at, never over its own size.
  #room() {
    const { stage } = this.#parts;
    const style = getComputedStyle(stage);
    const [left, right] = [parseFloat(style.paddingLeft), parseFloat(style.paddingRight)];
    const [top, bottom] = [parseFloat(style.paddingTop), parseFloat(style.paddingBottom)];
    const [wide, high] = [stage.clientWidth - left - right, stage.clientHeight - top - bottom];
    const box = stage.getBoundingClientRect();
    const middle = { x: box.left + stage.clientLeft + left + wide / 2, y: box.top + stage.clientTop + top + high / 2 };
    return { wide, high, middle, fit: Math.min(1, wide / this.width, high / this.height) };
  }

  #fit() {
    const { paper } = this.#parts;
    const { wide, high, fit } = this.#room();
    if (wide <= 0 || high <= 0) return;
    const scale = this.#scale ?? fit;
    const [width, height] = [Math.max(1, this.width * scale), Math.max(1, this.height * scale)];
    // Its edges go as far as the stage's middle, so what's under the pointer stays there at any zoom and some of it
    // always shows; as small as it fits, or smaller, it's in the middle.
    const centered = scale <= fit * 1.001;
    const within = (at, long) => (centered ? 0 : Math.min(Math.max(at, -long / 2), long / 2));
    this.#pan = { x: within(this.#pan.x, width), y: within(this.#pan.y, height) };
    paper.style.width = `${width}px`;
    paper.style.height = `${height}px`;
    paper.style.transform = `translate(${this.#pan.x}px, ${this.#pan.y}px)`;
    this.#mark();
    this.#placeTyping();
    this.#onzoom({ scale, farthest: scale <= Editor.#farthest(fit), closest: scale >= Editor.CLOSEST });
  }

  // Never closer than it fits.
  static #farthest(fit) {
    return fit < Editor.FARTHEST * 2 ? Math.min(Editor.FARTHEST_LARGE, fit) : Editor.FARTHEST;
  }

  zoomIn() {
    this.#zoomBy(Editor.ZOOM_STEP);
  }
  zoomOut() {
    this.#zoomBy(1 / Editor.ZOOM_STEP);
  }
  zoomFit() {
    this.#scale = null;
    this.#fit();
  }

  #zoomBy(factor, at = this.#room().middle, to = at) {
    this.#zoomTo((this.#scale ?? this.#room().fit) * factor, at, to);
  }

  // What's at `at` on the screen ends up at `to`.
  #zoomTo(scale, at, to = at) {
    const { middle, fit } = this.#room();
    const box = this.#parts.paper.getBoundingClientRect();
    this.#scale = Math.min(Math.max(scale, Editor.#farthest(fit)), Editor.CLOSEST);
    const moved = (point, start, long, size, target, center) => target - ((point - start) / long - 0.5) * size * this.#scale - center;
    this.#pan = {
      x: moved(at.x, box.left, box.width, this.width, to.x, middle.x),
      y: moved(at.y, box.top, box.height, this.height, to.y, middle.y),
    };
    this.#fit();
  }

  #listenToZoom(stage) {
    // Not passive, so the browser doesn't zoom or scroll its page.
    stage.addEventListener("wheel", (e) => this.#wheel(e), { passive: false });
    // Safari's trackpad pinch; other browsers give a wheel with Ctrl.
    let start = 1;
    stage.addEventListener("gesturestart", (e) => {
      e.preventDefault();
      start = this.#scale ?? this.#room().fit;
    });
    stage.addEventListener("gesturechange", (e) => {
      e.preventDefault();
      if (this.#fingers.size === 0) this.#zoomTo(start * e.scale, { x: e.clientX, y: e.clientY });
    });
    // Before the tools hear of them: a second finger isn't theirs.
    stage.addEventListener("pointerdown", (e) => this.#fingerDown(e), true);
    addEventListener("pointermove", (e) => this.#fingerMove(e), true);
    for (const event of ["pointerup", "pointercancel"]) addEventListener(event, (e) => this.#fingerUp(e), true);
  }

  #wheel(e) {
    const unit = e.deltaMode === WheelEvent.DOM_DELTA_LINE ? 16 : 1;
    if (e.ctrlKey || e.metaKey) {
      e.preventDefault();
      // A pinch comes in small steps, a mouse's wheel in large ones.
      const by = Math.min(Math.max(e.deltaY * unit, -25), 25);
      this.#zoomBy(Math.exp(-by * 0.01), { x: e.clientX, y: e.clientY });
    } else if (this.#scale !== null) {
      e.preventDefault();
      this.#pan = { x: this.#pan.x - e.deltaX * unit, y: this.#pan.y - e.deltaY * unit };
      this.#fit();
    }
  }

  // Between the first two fingers, and how far apart they are.
  #pinch() {
    const [a, b] = [...this.#fingers.values()];
    return { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, apart: Math.max(1, Math.hypot(a.x - b.x, a.y - b.y)) };
  }

  #fingerDown(e) {
    if (e.pointerType !== "touch") return;
    this.#fingers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (this.#fingers.size < 2) return;
    if (!this.#pinching) this.#takeBack();
    this.#pinching = true;
    e.stopImmediatePropagation();
    e.preventDefault();
  }

  #fingerMove(e) {
    if (!this.#fingers.has(e.pointerId)) return;
    const before = this.#fingers.size > 1 ? this.#pinch() : null;
    this.#fingers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (!this.#pinching) return;
    e.stopImmediatePropagation();
    if (!before) return;
    const now = this.#pinch();
    this.#zoomBy(now.apart / before.apart, before, now);
  }

  // The finger left after a pinch does nothing until it's lifted too.
  #fingerUp(e) {
    if (!this.#fingers.delete(e.pointerId) || !this.#pinching) return;
    e.stopImmediatePropagation();
    if (this.#fingers.size === 0) this.#pinching = false;
  }

  // What the first finger began, before the second said it was a pinch.
  #takeBack() {
    const drag = this.#drag;
    this.#drag = null;
    if (!drag) return;
    if (drag.painting) this.#show(this.step);
    else if (drag.grip) {
      Object.assign(this.#selection, drag.start);
      if (this.#selection.pixels) this.#place();
      else this.#mark();
    } else {
      this.#clear();
      this.#select(null);
    }
  }

  // --- The whole image ---

  // The selection, when there's one, or the whole image.
  rotate(right) {
    this.#turn(true, (ctx, width, height) => {
      ctx.translate(right ? height : 0, right ? 0 : width);
      ctx.rotate(right ? Math.PI / 2 : -Math.PI / 2);
    });
  }

  flip(horizontal) {
    this.#turn(false, (ctx, width, height) => {
      ctx.translate(horizontal ? width : 0, horizontal ? 0 : height);
      ctx.scale(horizontal ? -1 : 1, horizontal ? 1 : -1);
    });
  }

  #turn(sideways, transform) {
    this.write();
    const area = this.#selection;
    if (area) this.#lift();
    const source = area?.pixels ?? this.canvas;
    const turned = Editor.#blank(sideways ? source.height : source.width, sideways ? source.width : source.height);
    const ctx = turned.getContext("2d");
    transform(ctx, source.width, source.height);
    ctx.drawImage(source, 0, 0);
    if (area) {
      area.pixels = turned;
      // Around its own middle.
      if (sideways) {
        const { x, y, width, height } = area;
        Object.assign(area, { x: Math.round(x + (width - height) / 2), y: Math.round(y + (height - width) / 2), width: height, height: width });
        this.#reachable(area);
      }
      this.#place();
    } else this.#replace(turned);
    this.#keep();
  }

  resize(width, height) {
    this.cancel();
    if (width === this.width && height === this.height) return;
    // Halved while it's more than twice too large: browsers skip pixels in one large step.
    let source = this.canvas;
    while (source.width > width * 2 && source.height > height * 2)
      source = Editor.copy(source, Math.ceil(source.width / 2), Math.ceil(source.height / 2));
    this.#replace(Editor.copy(source, width, height));
    this.#keep();
  }

  // Whatever is half done: a drag, the text being typed (which is written), the selection (which stays where it is).
  cancel() {
    this.write();
    const drag = this.#drag;
    this.#drag = null;
    if (drag?.painting || drag?.grip) this.#show(this.step);
    this.#clear();
    this.#select(null);
  }

  #show(source) {
    const ctx = this.canvas.getContext("2d");
    ctx.clearRect(0, 0, this.width, this.height);
    ctx.drawImage(source, 0, 0);
    return ctx;
  }

  static #blank(width, height) {
    return Object.assign(document.createElement("canvas"), { width, height });
  }

  #part({ x, y, width, height }) {
    const part = Editor.#blank(width, height);
    part.getContext("2d").drawImage(this.canvas, -x, -y);
    return part;
  }

  // --- The selection ---
  //
  // Where it is, in the image's pixels: { x, y, width, height }. Once it's moved, turned or pasted it also has its own
  // `pixels`, and `under`, the image without them: each drop draws both again and is a step, so moving it again leaves
  // what it was dropped on as it was, and making it larger doesn't blur what was made smaller.

  selectAll() {
    this.tool = "select";
    this.#select({ x: 0, y: 0, width: this.width, height: this.height });
  }

  #select(area) {
    const had = this.#selection;
    this.#selection = area;
    this.#mark();
    if (had || area) this.#onchange();
  }

  // Its edge and handles, over the image and as thick at any size of it (editor.html's #marquee).
  #mark() {
    const { marquee, overlay } = this.#parts;
    const area = this.#selection;
    marquee.hidden = !area;
    if (!area) return;
    const percent = (value, of) => `${(value / of) * 100}%`;
    marquee.style.left = percent(area.x, this.width);
    marquee.style.top = percent(area.y, this.height);
    marquee.style.width = percent(area.width, this.width);
    marquee.style.height = percent(area.height, this.height);
    // A small one keeps room between its handles to be moved.
    marquee.classList.toggle("is-small", (Math.min(area.width, area.height) * overlay.clientWidth) / this.width < 48);
  }

  // Takes its pixels off the image.
  #lift() {
    const area = this.#selection;
    if (area.pixels) return;
    area.pixels = this.#part(area);
    area.under = Editor.copy(this.canvas);
    this.#empty(area.under, area);
  }

  // What's left where pixels were taken: nothing, or the background's color.
  #empty(canvas, { x, y, width, height }) {
    const ctx = canvas.getContext("2d");
    ctx.clearRect(x, y, width, height);
    if (!this.background) return;
    ctx.fillStyle = this.background;
    ctx.fillRect(x, y, width, height);
  }

  #place() {
    const { pixels, under, x, y, width, height } = this.#selection;
    const ctx = this.#show(under);
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(pixels, x, y, width, height);
    this.#mark();
  }

  // Never moved all the way out of the image, where it couldn't be picked again.
  #reachable(area) {
    const least = Math.ceil((16 * this.width) / this.#parts.overlay.clientWidth);
    const within = (at, long, most) => Math.min(Math.max(at, Math.min(least, long) - long), most - Math.min(least, long, most));
    area.x = within(area.x, area.width, this.width);
    area.y = within(area.y, area.height, this.height);
  }

  #grab(e) {
    if (e.button !== 0 || this.#drag || !this.#selection) return;
    e.preventDefault();
    this.#parts.marquee.setPointerCapture(e.pointerId);
    const { x, y, width, height } = this.#selection;
    this.#drag = { grip: e.target.dataset.grip ?? "move", from: this.#point(e), start: { x, y, width, height }, pointer: e.pointerId };
  }

  // Moved, or resized by a handle (n, se...): what's picked, or, once it has pixels of its own, their size.
  #pull({ grip, from, start }, point, shift) {
    const area = this.#selection;
    const [dx, dy] = [Math.round(point.x - from.x), Math.round(point.y - from.y)];
    if (grip === "move") {
      if (!area.pixels && !dx && !dy) return;
      this.#lift();
      Object.assign(area, { x: start.x + dx, y: start.y + dy });
      this.#reachable(area);
      return this.#place();
    }
    let [left, top, right, bottom] = [start.x, start.y, start.x + start.width, start.y + start.height];
    if (grip.includes("w")) left = Math.min(left + dx, right - 1);
    if (grip.includes("e")) right = Math.max(right + dx, left + 1);
    if (grip.includes("n")) top = Math.min(top + dy, bottom - 1);
    if (grip.includes("s")) bottom = Math.max(bottom + dy, top + 1);
    if (!area.pixels) {
      [left, top] = [Math.max(left, 0), Math.max(top, 0)];
      [right, bottom] = [Math.min(right, this.width), Math.min(bottom, this.height)];
    } else if (shift && grip.length === 2) {
      // In proportion, from the corner across.
      const by = Math.max((right - left) / start.width, (bottom - top) / start.height);
      const [width, height] = [Math.max(1, Math.round(start.width * by)), Math.max(1, Math.round(start.height * by))];
      if (grip.includes("w")) left = right - width;
      else right = left + width;
      if (grip.includes("n")) top = bottom - height;
      else bottom = top + height;
    }
    Object.assign(area, { x: left, y: top, width: right - left, height: bottom - top });
    if (!area.pixels) return this.#mark();
    this.#reachable(area);
    this.#place();
  }

  #drop({ start }) {
    const area = this.#selection;
    if (area.pixels && ["x", "y", "width", "height"].some((key) => area[key] !== start[key])) this.#keep();
  }

  // The image becomes what's selected of it.
  crop() {
    const area = this.#selection;
    if (!area) return;
    const part = this.#part(this.#area({ from: area, to: { x: area.x + area.width, y: area.y + area.height } }));
    this.cancel();
    this.#replace(part);
    this.#keep();
  }

  // A canvas with what's selected, as it shows; null without a selection.
  copy() {
    const area = this.#selection;
    if (!area) return null;
    return area.pixels ? Editor.copy(area.pixels, area.width, area.height) : this.#part(area);
  }

  // Empties what's selected; pixels that were moved or pasted are taken away, and what they were over stays.
  remove() {
    if (!this.#selection) return;
    this.#lift();
    const { under } = this.#selection;
    this.cancel();
    this.#show(under);
    this.#keep();
  }

  // An <img>, a canvas or an ImageBitmap, in the middle, selected to be moved. One larger than the image comes in
  // smaller, and its handles make it larger without losing anything.
  paste(image) {
    this.tool = "select";
    const pixels = Editor.copy(image);
    const scale = Math.min(1, this.width / pixels.width, this.height / pixels.height);
    const [width, height] = [Math.max(1, Math.round(pixels.width * scale)), Math.max(1, Math.round(pixels.height * scale))];
    const [x, y] = [Math.round((this.width - width) / 2), Math.round((this.height - height) / 2)];
    this.#selection = { x, y, width, height, pixels, under: Editor.copy(this.canvas) };
    this.#place();
    this.#keep();
  }

  // --- Drawing ---

  #point(e) {
    const { left, top, width, height } = this.#parts.overlay.getBoundingClientRect();
    return { x: ((e.clientX - left) * this.width) / width, y: ((e.clientY - top) * this.height) / height };
  }

  #clear() {
    const ctx = this.#parts.overlay.getContext("2d");
    ctx.clearRect(0, 0, this.width, this.height);
    return ctx;
  }

  #down(e) {
    if (e.button !== 0 || this.#drag || this.#at < 0) return;
    // Keeps the focus where it is: the text's field takes it below.
    e.preventDefault();
    const point = this.#point(e);
    if (!this.#parts.typing.hidden) return this.write();
    if (this.#tool === "text") return this.#type(point);
    this.cancel();
    this.#parts.overlay.setPointerCapture(e.pointerId);
    const painting = this.#tool === "pencil" || this.#tool === "eraser";
    this.#drag = { from: point, to: point, painting, pointer: e.pointerId };
    if (painting) this.#paint(point, point);
  }

  #move(e) {
    const drag = this.#drag;
    if (!drag || e.pointerId !== drag.pointer) return;
    if (drag.painting) {
      const events = e.getCoalescedEvents?.() ?? [];
      for (const each of events.length ? events : [e]) {
        const point = this.#point(each);
        this.#paint(drag.to, point);
        drag.to = point;
      }
      return;
    }
    if (drag.grip) return this.#pull(drag, this.#point(e), e.shiftKey);
    drag.to = this.#held(drag.from, this.#point(e), e.shiftKey);
    if (this.#tool === "select") {
      const area = this.#area(drag);
      this.#selection = area.width && area.height ? area : null;
      return this.#mark();
    }
    const ctx = this.#clear();
    if (this.#isRegion()) this.#showRegion(ctx, this.#area(drag));
    else this.#shape(ctx, drag.from, drag.to);
  }

  #up(e) {
    const drag = this.#drag;
    if (!drag || e.pointerId !== drag.pointer) return;
    this.#drag = null;
    if (drag.painting) return this.#keep();
    if (drag.grip) return this.#drop(drag);
    if (this.#tool === "select") return this.#onchange();
    this.#clear();
    // A click, not a drag.
    if (Math.hypot(drag.to.x - drag.from.x, drag.to.y - drag.from.y) < 1) return;
    if (!this.#isRegion()) {
      this.#shape(this.canvas.getContext("2d"), drag.from, drag.to);
      return this.#keep();
    }
    const area = this.#area(drag);
    if (area.width < 1 || area.height < 1) return;
    this.#hide(area, this.#tool === "blur");
    this.#keep();
  }

  #isRegion() {
    return this.#tool === "blur" || this.#tool === "pixelate";
  }

  // With Shift, a square or a circle, and lines at every 45 degrees.
  #held(from, to, shift) {
    if (!shift) return to;
    const [dx, dy] = [to.x - from.x, to.y - from.y];
    if (this.#tool === "line" || this.#tool === "arrow") {
      const angle = Math.round(Math.atan2(dy, dx) / (Math.PI / 4)) * (Math.PI / 4);
      const long = Math.hypot(dx, dy);
      return { x: from.x + long * Math.cos(angle), y: from.y + long * Math.sin(angle) };
    }
    const side = Math.max(Math.abs(dx), Math.abs(dy));
    return { x: from.x + side * (Math.sign(dx) || 1), y: from.y + side * (Math.sign(dy) || 1) };
  }

  // The whole pixels of a drag that are inside the image.
  #area({ from, to }) {
    const within = (value, most) => Math.min(Math.max(Math.round(value), 0), most);
    const x = within(Math.min(from.x, to.x), this.width);
    const y = within(Math.min(from.y, to.y), this.height);
    return {
      x,
      y,
      width: within(Math.max(from.x, to.x), this.width) - x,
      height: within(Math.max(from.y, to.y), this.height) - y,
    };
  }

  #paint(from, to) {
    const ctx = this.canvas.getContext("2d");
    ctx.save();
    // What's erased becomes transparent.
    if (this.#tool === "eraser") ctx.globalCompositeOperation = "destination-out";
    this.#pen(ctx);
    ctx.beginPath();
    ctx.moveTo(from.x, from.y);
    ctx.lineTo(to.x, to.y);
    ctx.stroke();
    ctx.restore();
  }

  #pen(ctx) {
    ctx.strokeStyle = ctx.fillStyle = this.color;
    ctx.lineWidth = this.stroke;
    ctx.lineCap = ctx.lineJoin = "round";
  }

  #shape(ctx, from, to) {
    ctx.save();
    this.#pen(ctx);
    ctx.beginPath();
    if (this.#tool === "rectangle") {
      ctx.lineJoin = "miter";
      ctx.strokeRect(Math.min(from.x, to.x), Math.min(from.y, to.y), Math.abs(to.x - from.x), Math.abs(to.y - from.y));
    } else if (this.#tool === "ellipse") {
      const [cx, cy] = [(from.x + to.x) / 2, (from.y + to.y) / 2];
      ctx.ellipse(cx, cy, Math.abs(to.x - from.x) / 2, Math.abs(to.y - from.y) / 2, 0, 0, Math.PI * 2);
      ctx.stroke();
    } else if (this.#tool === "arrow") this.#arrow(ctx, from, to);
    else {
      ctx.moveTo(from.x, from.y);
      ctx.lineTo(to.x, to.y);
      ctx.stroke();
    }
    ctx.restore();
  }

  // As the annotate tool draws it (edits.py).
  #arrow(ctx, from, to) {
    const angle = Math.atan2(to.y - from.y, to.x - from.x);
    const long = Math.min(this.stroke * 5, Math.hypot(to.x - from.x, to.y - from.y) / 2);
    const back = (length, turn = 0) => [to.x - length * Math.cos(angle + turn), to.y - length * Math.sin(angle + turn)];
    ctx.moveTo(from.x, from.y);
    ctx.lineTo(...back(long * 0.8));
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(to.x, to.y);
    ctx.lineTo(...back(long, 0.45));
    ctx.lineTo(...back(long, -0.45));
    ctx.fill();
  }

  // The region being picked: its edge in light and dark, to show on any image.
  #showRegion(ctx, { x, y, width, height }) {
    const thin = Math.max(1, this.width / this.#parts.overlay.clientWidth);
    ctx.save();
    ctx.lineWidth = thin;
    ctx.strokeStyle = "#000000";
    ctx.strokeRect(x, y, width, height);
    ctx.setLineDash([thin * 5, thin * 5]);
    ctx.strokeStyle = "#ffffff";
    ctx.strokeRect(x, y, width, height);
    ctx.restore();
  }

  // Scaled down, so what it had is lost, and up again: smoothly for a blur, in squares otherwise. Not the canvas's own
  // blur filter, which Safari lacks.
  #hide({ x, y, width, height }, blur) {
    const reach = Math.max(4, Math.min(width, height) * Editor.HIDDEN);
    let small = this.#part({ x, y, width, height });
    const [least, lowest] = [Math.max(1, Math.round(width / reach)), Math.max(1, Math.round(height / reach))];
    while (small.width > least || small.height > lowest)
      small = Editor.copy(small, Math.max(least, Math.ceil(small.width / 2)), Math.max(lowest, Math.ceil(small.height / 2)));
    if (blur)
      while (small.width * 2 < width && small.height * 2 < height) small = Editor.copy(small, small.width * 2, small.height * 2);
    const ctx = this.canvas.getContext("2d");
    ctx.save();
    ctx.imageSmoothingEnabled = blur;
    ctx.imageSmoothingQuality = "high";
    ctx.clearRect(x, y, width, height);
    ctx.drawImage(small, x, y, width, height);
    ctx.restore();
  }

  // --- Text ---

  // Typed in a field over the image, as large as it'll be, and drawn with Enter or by clicking elsewhere.
  #type(point) {
    const { typing } = this.#parts;
    this.#drag = null;
    typing.value = "";
    typing.hidden = false;
    typing.dataset.x = point.x;
    typing.dataset.y = point.y;
    this.#placeTyping();
    typing.focus({ preventScroll: true });
  }

  #placeTyping() {
    const { typing, overlay } = this.#parts;
    if (typing.hidden) return;
    const scale = overlay.clientWidth / this.width;
    Object.assign(typing.style, {
      left: `${Number(typing.dataset.x) * scale}px`,
      top: `${(Number(typing.dataset.y) - this.fontSize * 0.6) * scale}px`,
      fontSize: `${this.fontSize * scale}px`,
      color: this.color,
    });
  }

  write() {
    const { typing } = this.#parts;
    if (typing.hidden) return;
    const text = typing.value.trim();
    this.#stopTyping();
    if (!text) return;
    const ctx = this.canvas.getContext("2d");
    ctx.save();
    ctx.fillStyle = this.color;
    ctx.font = `500 ${this.fontSize}px ${Editor.FONT}`;
    ctx.textBaseline = "middle";
    ctx.fillText(text, Number(typing.dataset.x), Number(typing.dataset.y));
    ctx.restore();
    this.#keep();
  }

  #stopTyping() {
    this.#parts.typing.hidden = true;
  }
}
