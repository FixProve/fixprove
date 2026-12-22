## FixProve v0.1.18

### Fixed
- Requirement lines without an exact `==version` were skipped silently, so a
  project with unpinned packages looked clean. FixProve now names every line
  it did not check, in the text output and as `unchecked_requirements` in
  `--json`. Exit codes are unchanged.
- When nothing was checked, the output no longer says "No unresolved symbols
  found." above the error line.

Install: `pip install fixprove` (optionally `npm install -g fixprove`).
