// The editor's canvas: the open image, drawn on by hand. One canvas has the image, in its own pixels; another over it
// shows what's being dragged until it's let go. What each step leaves is kept, to undo it.
//
//   const editor = new Editor({ picture, overlay, paper, stage, typing }, onchange);
//   editor.load(image);          an <img> or another canvas
//   editor.tool = "arrow";       pencil, line, arrow, rectangle, ellipse, text, eraser, blur, pixelate, crop
//   editor.color, editor.stroke, editor.fontSize
class Editor {
  // How many steps can be undone, and how many pixels they may take together (4 bytes each).
  static STEPS = 40;
  static KEPT_PIXELS = 150_000_000;
  static FONT = '"Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
  // How much of a region's shorter side the blur's or the squares' size is, as the tools' own (edits.py).
  static HIDDEN = 0.1;

  #parts;
  #onchange;
  #steps = [];
  #at = -1;
  #saved = null;
  #tool = "pencil";
  #drag = null;
  #selection = null;

  color = "#0a84ff";
  stroke = 4;
  fontSize = 32;

  constructor(parts, onchange) {
    this.#parts = parts;
    this.#onchange = onchange;
    const { overlay, stage, typing } = parts;
    overlay.addEventListener("pointerdown", (e) => this.#down(e));
    overlay.addEventListener("pointermove", (e) => this.#move(e));
    overlay.addEventListener("pointerup", (e) => this.#up(e));
    overlay.addEventListener("pointercancel", () => this.cancel());
    typing.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.isComposing) this.write();
      else if (e.key === "Escape") this.#stopTyping();
      else return;
      e.preventDefault();
      e.stopPropagation();
    });
    typing.addEventListener("blur", () => this.write());
    new ResizeObserver(() => this.#fit()).observe(stage);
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
    for (const canvas of [picture, overlay]) {
      canvas.width = source.width;
      canvas.height = source.height;
    }
    picture.getContext("2d").drawImage(source, 0, 0);
    this.#fit();
  }

  // As large as the stage lets it, never over its own size.
  #fit() {
    const { stage, paper } = this.#parts;
    const style = getComputedStyle(stage);
    const wide = stage.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
    const high = stage.clientHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom);
    if (wide <= 0 || high <= 0) return;
    const scale = Math.min(1, wide / this.width, high / this.height);
    paper.style.width = `${Math.max(1, this.width * scale)}px`;
    paper.style.height = `${Math.max(1, this.height * scale)}px`;
  }

  // --- The whole image ---

  rotate(right) {
    this.#turn(this.height, this.width, (ctx) => {
      ctx.translate(right ? this.height : 0, right ? 0 : this.width);
      ctx.rotate(right ? Math.PI / 2 : -Math.PI / 2);
    });
  }

  flip(horizontal) {
    this.#turn(this.width, this.height, (ctx) => {
      ctx.translate(horizontal ? this.width : 0, horizontal ? 0 : this.height);
      ctx.scale(horizontal ? -1 : 1, horizontal ? 1 : -1);
    });
  }

  #turn(width, height, transform) {
    this.cancel();
    const turned = document.createElement("canvas");
    turned.width = width;
    turned.height = height;
    const ctx = turned.getContext("2d");
    transform(ctx);
    ctx.drawImage(this.canvas, 0, 0);
    this.#replace(turned);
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

  // The region picked with the crop tool.
  crop() {
    const area = this.#selection;
    if (!area) return;
    this.cancel();
    const part = document.createElement("canvas");
    part.width = area.width;
    part.height = area.height;
    part.getContext("2d").drawImage(this.canvas, -area.x, -area.y);
    this.#replace(part);
    this.#keep();
  }

  // Whatever is half done: a drag, the text being typed (which is written), the region to crop.
  cancel() {
    this.write();
    const painting = this.#drag?.painting;
    this.#drag = null;
    if (painting) {
      const ctx = this.canvas.getContext("2d");
      ctx.clearRect(0, 0, this.width, this.height);
      ctx.drawImage(this.step, 0, 0);
    }
    this.#clear();
    if (this.#selection) {
      this.#selection = null;
      this.#onchange();
    }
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
    drag.to = this.#held(drag.from, this.#point(e), e.shiftKey);
    const ctx = this.#clear();
    if (this.#isRegion()) this.#showRegion(ctx, this.#area(drag));
    else this.#shape(ctx, drag.from, drag.to);
  }

  #up(e) {
    const drag = this.#drag;
    if (!drag || e.pointerId !== drag.pointer) return;
    this.#drag = null;
    if (drag.painting) return this.#keep();
    this.#clear();
    // A click, not a drag.
    if (Math.hypot(drag.to.x - drag.from.x, drag.to.y - drag.from.y) < 1) return;
    if (!this.#isRegion()) {
      this.#shape(this.canvas.getContext("2d"), drag.from, drag.to);
      return this.#keep();
    }
    const area = this.#area(drag);
    if (area.width < 1 || area.height < 1) return;
    if (this.#tool === "crop") {
      this.#selection = area;
      this.#showRegion(this.#clear(), area);
      return this.#onchange();
    }
    this.#hide(area, this.#tool === "blur");
    this.#keep();
  }

  #isRegion() {
    return ["blur", "pixelate", "crop"].includes(this.#tool);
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

  // The region being picked: the rest darker, and its edge in light and dark, to show on any image.
  #showRegion(ctx, { x, y, width, height }) {
    const thin = Math.max(1, this.width / this.#parts.overlay.clientWidth);
    ctx.save();
    if (this.#tool === "crop") {
      ctx.fillStyle = "rgba(0, 0, 0, 0.5)";
      ctx.fillRect(0, 0, this.width, this.height);
      ctx.clearRect(x, y, width, height);
    }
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
    const part = document.createElement("canvas");
    part.width = width;
    part.height = height;
    part.getContext("2d").drawImage(this.canvas, -x, -y);
    let small = part;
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
    const { typing, overlay } = this.#parts;
    const scale = overlay.clientWidth / this.width;
    this.#drag = null;
    Object.assign(typing.style, {
      left: `${point.x * scale}px`,
      top: `${(point.y - this.fontSize * 0.6) * scale}px`,
      fontSize: `${this.fontSize * scale}px`,
      color: this.color,
    });
    typing.value = "";
    typing.hidden = false;
    typing.dataset.x = point.x;
    typing.dataset.y = point.y;
    typing.focus();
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
