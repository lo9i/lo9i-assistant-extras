# The projects page's CodeMirror

`../src/lo9i_projects/web/static/codemirror.js` is CodeMirror 6 (MIT) with only what the page's editor uses, built once
from npm and committed, so the page loads nothing from outside. `entry.js` says what goes in it: the languages, the
keys, the look (the page's own colors, from its CSS variables). The page's side is `static/editor.js`.

To build it again after changing `entry.js` or a version in `package.json`:

    npm ci && npm run build

then commit `codemirror.js` with the change. The page asks for it with a hash of its content, so browsers fetch it again.
