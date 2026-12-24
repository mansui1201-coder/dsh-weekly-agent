# Changelog

## 1.0.0 - 2026-12-24

- First public DSH plugin release.
- Added a sidebar **Generate report** button backed by DSH's native directory picker.
- Selecting a folder now immediately opens a dedicated report session and starts generation.
- Added per-directory SHA-256 content baselines, bounded text diffs, report templates, and report-gated finalize.
- Added file locking, pending-evidence recovery, localized plugin metadata, and an original SVG icon.
- The same per-directory workflow remains available from the command line through `tools/instant_report.py`.
