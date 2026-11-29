# ModelShift website

This directory is a dependency-free static site for the ModelShift CLI. The Pages
workflow copies these files into its artifact and places the committed external-demo
report at `demo/report.html` with its JSON companion at `demo/report.json`.

The project site is served under `/ModelShift-1.0.0/`; internal links are relative so
they work beneath that base path. To deploy, push changes to `main` or run the
`Deploy website to GitHub Pages` workflow manually. On first setup, the repository's
Pages source must be set to **GitHub Actions** in **Settings → Pages**.

The demo is a fixed report from `examples/recorded-run/demo-report.html`. It is not a
live scan of visitor code. The site has no backend, uploads, provider calls, or
authentication.
