# Third-party files

These files are served by Nexus itself, so the page works without internet access
(apart from the web fonts) and does not run code fetched from a third party.
Each file is the unmodified build published on npm; licences are alongside.

| File | Package | Version | Licence |
|---|---|---|---|
| `marked.min.js` | marked | 9.1.6 | MIT (`LICENSE-marked.txt`) |
| `highlight.min.js`, `highlight-github.min.css` | @highlightjs/cdn-assets | 11.9.0 | BSD-3-Clause (`LICENSE-highlightjs.txt`) |
| `xterm.js`, `xterm.css` | xterm | 5.3.0 | MIT (`LICENSE-xterm.txt`) |
| `xterm-addon-fit.js` | xterm-addon-fit | 0.8.0 | MIT (`LICENSE-xterm.txt`) |
| `xterm-addon-unicode11.js` | xterm-addon-unicode11 | 0.6.0 | MIT (`LICENSE-xterm.txt`) |
| `pdf.min.js`, `pdf.worker.min.js` | pdfjs-dist | 3.11.174 | Apache-2.0 (`LICENSE-pdfjs.txt`) |
| `xterm-addon-canvas.js` | xterm-addon-canvas | 0.5.0 | MIT (`LICENSE-xterm.txt`) |

To update one, download the new version from npm (`npm pack <package>@<version>`), copy the
same file over, and change the `?v=` in `templates/index.html`.
