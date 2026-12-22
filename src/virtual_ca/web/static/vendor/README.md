# Vendored frontend asset

- `katex.min.js` — KaTeX 0.19.1 (`dist/katex.min.js`), MIT licensed.
  Source: https://www.npmjs.com/package/katex/v/0.19.1
- `katex.LICENSE` — upstream MIT license text.

The web UI loads this local script to convert LaTeX delimiters to sanitized
MathML (`output: 'mathml'`) without any CDN, build step, inline styles, or
external network request. Only the `<math>` subtree is imported after a strict
MathML tag/attribute allowlist pass in `app.js`.
