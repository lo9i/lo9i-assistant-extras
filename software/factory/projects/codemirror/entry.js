// What the projects page's editor uses of CodeMirror (README.md says how it's built). The page calls createEditor and
// never touches CodeMirror itself.
import { defaultKeymap, history, historyKeymap, indentWithTab } from "@codemirror/commands";
import { css } from "@codemirror/lang-css";
import { html } from "@codemirror/lang-html";
import { javascript } from "@codemirror/lang-javascript";
import { json } from "@codemirror/lang-json";
import { markdown } from "@codemirror/lang-markdown";
import { python } from "@codemirror/lang-python";
import { yaml } from "@codemirror/lang-yaml";
import {
  bracketMatching,
  HighlightStyle,
  indentOnInput,
  indentUnit,
  StreamLanguage,
  syntaxHighlighting,
} from "@codemirror/language";
import { shell } from "@codemirror/legacy-modes/mode/shell";
import { highlightSelectionMatches, openSearchPanel, search, searchKeymap } from "@codemirror/search";
import { Compartment, EditorState } from "@codemirror/state";
import {
  drawSelection,
  EditorView,
  highlightActiveLine,
  highlightActiveLineGutter,
  highlightSpecialChars,
  keymap,
  lineNumbers,
} from "@codemirror/view";
import { tags } from "@lezer/highlight";

const sh = () => StreamLanguage.define(shell);
const js = () => javascript({ jsx: true });
const LANGUAGES = {
  py: python, pyi: python,
  js, jsx: js, mjs: js, cjs: js,
  ts: () => javascript({ typescript: true }), mts: () => javascript({ typescript: true }),
  cts: () => javascript({ typescript: true }), tsx: () => javascript({ jsx: true, typescript: true }),
  json, jsonc: json, webmanifest: json,
  html, htm: html, svelte: html, vue: html,
  css,
  md: markdown, markdown,
  yaml, yml: yaml,
  sh, bash: sh, zsh: sh, bashrc: sh, zshrc: sh, profile: sh, env: sh,
};

/** By the file's extension (a dotfile's name counts as one), else a shell script by its first line. */
function languageOf(name, text) {
  const extension = name.toLowerCase().split(".").pop();
  if (name.includes(".") && Object.hasOwn(LANGUAGES, extension)) return LANGUAGES[extension]();
  return /^#!.*\b(ba|z|da)?sh\b/.test(text) ? sh() : /^#!.*\bpython/.test(text) ? python() : [];
}

/** What the file indents with: a tab, or as many spaces as its first indented line, else the language's usual. */
function indentOf(name, text) {
  const found = /^(\t| {2,8})(?=[^\s*])/m.exec(text)?.[1];
  return found ?? (/\.pyi?$/i.test(name) ? "    " : "  ");
}

const look = EditorView.theme({
  "&": { height: "100%", color: "var(--color-text-primary)", backgroundColor: "transparent", fontSize: "12.5px" },
  "&.cm-focused": { outline: "none" },
  ".cm-scroller": { fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace", lineHeight: "1.55" },
  ".cm-content": { caretColor: "var(--color-text-primary)", padding: "8px 0" },
  ".cm-cursor": { borderLeftColor: "var(--color-text-primary)" },
  ".cm-gutters": { backgroundColor: "transparent", color: "var(--color-text-faint)", border: "0", paddingLeft: "10px" },
  ".cm-activeLine, .cm-activeLineGutter": { backgroundColor: "var(--color-tint)" },
  "&.cm-focused > .cm-scroller > .cm-selectionLayer .cm-selectionBackground, .cm-selectionBackground": {
    backgroundColor: "color-mix(in srgb, var(--color-accent) 24%, transparent)",
  },
  ".cm-panels": { backgroundColor: "transparent", color: "inherit" },
  ".cm-panels-top": { borderBottom: "1px solid var(--color-divider)" },
  // The page's own fields and buttons (app.css), smaller here.
  ".cm-panel.cm-search": { padding: "8px 36px 8px 16px", fontFamily: "var(--font-family)" },
  ".cm-panel.cm-search input.cm-textfield": {
    width: "180px", minHeight: "28px", padding: "4px 8px", margin: "2px 6px 2px 0", fontSize: "var(--font-size-xs)",
    border: "1px solid var(--color-border)", borderRadius: "var(--radius-sm)", backgroundColor: "var(--color-tint)",
  },
  ".cm-panel.cm-search button.cm-button": {
    padding: "5px 9px", margin: "2px 4px 2px 0", fontSize: "var(--font-size-xs)", backgroundImage: "none",
    border: "1px solid var(--color-border)", borderRadius: "var(--radius-sm)",
  },
  ".cm-panel.cm-search label": { display: "inline-flex", flexDirection: "row", alignItems: "center", gap: "4px", margin: "0 8px 0 2px" },
  ".cm-panel.cm-search input[type=checkbox]": { width: "auto", minHeight: "0", margin: "0" },
  ".cm-panel.cm-search button[name=close]": { top: "8px", right: "10px", padding: "2px 8px", border: "0", background: "none" },
});

const colors = HighlightStyle.define([
  { tag: [tags.keyword, tags.modifier, tags.operatorKeyword], color: "var(--code-keyword)" },
  { tag: [tags.string, tags.special(tags.string), tags.regexp, tags.attributeValue], color: "var(--code-string)" },
  { tag: [tags.number, tags.bool, tags.null, tags.atom, tags.unit, tags.color], color: "var(--code-number)" },
  { tag: [tags.comment, tags.meta], color: "var(--color-text-faint)" },
  { tag: [tags.function(tags.variableName), tags.function(tags.propertyName), tags.definition(tags.variableName)], color: "var(--code-name)" },
  { tag: [tags.typeName, tags.className, tags.tagName, tags.namespace, tags.standard(tags.variableName)], color: "var(--code-type)" },
  { tag: [tags.propertyName, tags.attributeName, tags.labelName], color: "var(--code-name)" },
  { tag: tags.heading, color: "var(--code-keyword)", fontWeight: "600" },
  { tag: [tags.link, tags.url], color: "var(--code-string)", textDecoration: "underline" },
  { tag: tags.strong, fontWeight: "600" },
  { tag: tags.emphasis, fontStyle: "italic" },
]);

/** An editor in `parent` with a file's text. `phrases` are CodeMirror's own words in the page's language; `onChange` is
 * told whether the text differs from what was last saved, `onSave` that Ctrl/Cmd+S was pressed. */
export function createEditor({ parent, name, text, dark, label, phrases = {}, onChange, onSave }) {
  // CodeMirror breaks lines at any line ending and joins them with \n. A file that ends all of them with \r\n gets them
  // back on saving; one that mixes them keeps its \r as characters, so saving changes only what the user did.
  const windows = text.includes("\r") && !/\r(?!\n)|(^|[^\r])\n/.test(text);
  const mixed = text.includes("\r") && !windows;
  const theme = new Compartment();
  const view = new EditorView({
    parent,
    state: EditorState.create({
      doc: text,
      extensions: [
        mixed ? EditorState.lineSeparator.of("\n") : [],
        theme.of(EditorView.darkTheme.of(dark)),
        EditorState.phrases.of(phrases),
        EditorView.contentAttributes.of({ "aria-label": label }),
        indentUnit.of(indentOf(name, text)),
        lineNumbers(),
        highlightActiveLineGutter(),
        highlightSpecialChars(),
        history(),
        drawSelection(),
        indentOnInput(),
        bracketMatching(),
        highlightActiveLine(),
        highlightSelectionMatches(),
        search({ top: true }),
        keymap.of([
          { key: "Mod-s", preventDefault: true, run: () => (onSave(), true) },
          ...searchKeymap,
          ...historyKeymap,
          ...defaultKeymap,
          indentWithTab,
        ]),
        look,
        syntaxHighlighting(colors),
        languageOf(name, text),
        EditorView.updateListener.of((update) => update.docChanged && onChange(changed())),
      ],
    }),
  });
  let saved = view.state.doc;
  const changed = () => !view.state.doc.eq(saved);
  return {
    changed,
    focus: () => view.focus(),
    find: () => openSearchPanel(view),
    setDark: (on) => view.dispatch({ effects: theme.reconfigure(EditorView.darkTheme.of(on)) }),
    destroy: () => view.destroy(),
    /** The text as it goes to the file, and `done`, to call once it's there: what was typed meanwhile is still unsaved. */
    toSave() {
      const doc = view.state.doc;
      const lines = doc.toString();
      return { text: windows ? lines.replaceAll("\n", "\r\n") : lines, done: () => ((saved = doc), onChange(changed())) };
    },
  };
}
