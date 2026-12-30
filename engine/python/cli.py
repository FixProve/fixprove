"""
FixProve — Milestone 1, Sessions 1.3-1.4: `fixprove check` CLI
==================================================================

Usage: python3 cli.py [check] <path> [--requirements FILE] [--cache-dir DIR] [--json]

Exit codes: 0 = clean, 1 = unresolved symbol(s) found, 2 = usage/setup error.

CONTRACT (locked with Yehor, 2026-07-04, extended 2026-07-04 Session 1.4)
----------------------------------------------------------------------------
  Input   : a file OR a directory (recursively scanned, excluding common
            noise dirs). Session 1.3 scanned .py only; Session 1.4 adds
            .ts/.tsx/.js/.jsx discovery in the SAME pass, each routed to
            its own resolver, findings MERGED and sorted through the
            same finding.py-shared schema (see ts_resolver.py's
            docstring for why this concretely satisfies "shares the
            deterministic core + output schema with the Python path").
  Perf    : the <5s target applies to the CHECK step against an
            ALREADY-CACHED knowledge base (warm cache). A cold KB build
            (first run) is a separate, explicitly-reported, unbudgeted
            step -- see the Keystone Report's Known Limitations.
  Graceful ecosystem absence: a project with only .py files (no
            package.json) is checked Python-only; a project with only
            .ts files (no requirements.txt) is checked TS-only. Only a
            manifest for an ecosystem that HAS matching source files is
            required -- an unrelated missing manifest is not an error.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from importlib.metadata import version as _pkg_version, PackageNotFoundError as _PkgNotFoundError
from pathlib import Path

from knowledge_base import build_knowledge_base, parse_requirements
from resolver import build_import_name_bridge, check_paths, unchecked_imports
from ts_knowledge_base import build_knowledge_base as ts_build_knowledge_base
from ts_resolver import check_paths as ts_check_paths
from finding import sort_findings

# KS-TRACE: S1.3-DISCOVERY | assumption: these directories are never
# meaningful sources of first-party project code to check, and commonly
# contain huge trees (venvs, node_modules) that would blow the perf
# target for no benefit | test: test_discover_py_files_excludes_noise_dirs
DEFAULT_EXCLUDE_DIRS = {
    ".git", ".venv", "venv", "__pycache__", "node_modules",
    ".fixprove_cache", ".mypy_cache", ".pytest_cache", "site-packages",
}


def discover_py_files(target: Path) -> list:
    if target.is_file():
        return [target] if target.suffix == ".py" else []
    files = []
    for p in sorted(target.rglob("*.py")):
        if any(part in DEFAULT_EXCLUDE_DIRS for part in p.parts):
            continue
        files.append(p)
    return files


_TS_EXTENSIONS = (".ts", ".tsx", ".js", ".jsx")


def discover_ts_files(target: Path) -> list:
    # KS-TRACE: S1.4-CLI-DISCOVERY | requirement: same noise-dir exclusion
    # policy as the Python discovery, applied to TS/JS extensions
    # | test: test_discover_ts_files_excludes_noise_dirs
    if target.is_file():
        return [target] if target.suffix in _TS_EXTENSIONS else []
    files = []
    for ext in _TS_EXTENSIONS:
        for p in sorted(target.rglob(f"*{ext}")):
            if any(part in DEFAULT_EXCLUDE_DIRS for part in p.parts):
                continue
            if p.suffixes and p.suffixes[-2:] == [".d", ".ts"]:
                continue  # never check a .d.ts declaration file as project source
            files.append(p)
    return sorted(files)


def _resolve_requirements_path(target: Path, explicit) -> Path:
    if explicit:
        return Path(explicit)
    target_dir = target if target.is_dir() else target.parent
    return target_dir / "requirements.txt"


def _get_installed_version() -> str:
    try:
        return _pkg_version("fixprove")
    except _PkgNotFoundError:
        return "unknown (not installed via pip/PyPI metadata)"


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="fixprove check",
        description="Scan a file or directory for unresolved symbols.",
        epilog=(
            "Also accepts an optional leading 'check' token for parity "
            "with the npm CLI's canonical form -- `fixprove check <path>` "
            "and `fixprove <path>` behave identically, including the "
            "default-to-current-directory behavior when path is omitted. "
            "See KS-TRACE PRIORITY-TRACKER-2026-09-11-P0-CLI-SYNTAX and "
            "...-PARITY-GAP in main() below."
        ),
    )
    # KS-TRACE: PRIORITY-TRACKER-2026-09-11-P0-CLI-SYNTAX-PARITY-GAP | found
    # by a second, independent verification pass over the check-token fix
    # above (guide-chat double-check, then confirmed here by actually
    # running `main(["check"])`, not just tracing the code by hand): with
    # `path` as a required positional, `fixprove check` alone (no path) was
    # STILL an asymmetry the check-token fix didn't close -- it raised an
    # uncaught argparse SystemExit(2), while the npm side's
    # `.argument("[path]", "path to scan", ".")` (cli/src/index.ts) makes
    # the SAME bare `fixprove check` succeed, defaulting to ".". Exactly
    # the class of gap this whole exercise exists to close, just smaller
    # and better-hidden than the original bug -- so `path` now defaults to
    # "." on the pip side too, matching npm exactly. Trade-off, inherited
    # from npm not introduced here: a literal directory named "check" in
    # the cwd, referenced bare with no path, is now ambiguous on BOTH
    # installs (disambiguate with an explicit "./check") -- this was
    # already npm's accepted trade-off, not a new one | test:
    # test_check_token_alone_defaults_to_current_directory
    parser.add_argument("path", nargs="?", default=".",
                         help="Python file or directory to check (default: current directory)")
    parser.add_argument("--requirements", default=None,
                         help="Path to requirements.txt (default: <path>/requirements.txt)")
    parser.add_argument("--cache-dir", default=None,
                         help="Knowledge-base cache directory (default: <path>/.fixprove_cache)")
    parser.add_argument("--timeout", type=float, default=10.0,
                         help="Per-package introspection timeout in seconds (default: 10.0)")
    parser.add_argument("--package-json", default=None,
                         help="Path to package.json for TS/JS deps (default: <path>/package.json)")
    parser.add_argument("--json", action="store_true", help="Emit machine-readable JSON")
    # KS-TRACE: PRIORITY-TRACKER-2026-09-11-PIP-VERSION-GAP | decision:
    # Yehor, 2026-09-12 -- the pip CLI never had a --version flag, on any
    # released version (confirmed by code inspection, not assumed). Fixed
    # using the SAME PRINCIPLE as the npm --version fix earlier this
    # session (cli/src/index.ts reading package.json at runtime instead of
    # a hardcoded string): importlib.metadata.version('fixprove') reads
    # the version from the package's own installed metadata, so it can
    # never drift from what's actually published -- the identical
    # guarantee, via Python's own stdlib mechanism (available since 3.9,
    # this project's own minimum) rather than a hand-rolled read of
    # pyproject.toml. | test: test_version_flag_matches_installed_metadata
    parser.add_argument("--version", action="version", version=_get_installed_version())
    return parser


def _resolve_package_json_path(target: Path, explicit) -> Path:
    if explicit:
        return Path(explicit)
    target_dir = target if target.is_dir() else target.parent
    return target_dir / "package.json"


def main(argv=None) -> int:
    argv = argv if argv is not None else sys.argv[1:]

    # KS-TRACE: PRIORITY-TRACKER-2026-09-11-P0-CLI-SYNTAX | decision: Yehor,
    # 2026-09-11, option (b) -- the pip CLI now also accepts an optional
    # leading "check" token, so `fixprove check <path>` (the npm wrapper's
    # only form, and the exact form shown in fixprove.dev's own public
    # install block after BOTH the pip and npm install lines -- verified
    # live against the site this session, not assumed) works here too.
    # This supersedes pyproject.toml's S3.1-CONSOLE-SCRIPT split: that
    # KS-TRACE's PATH-ambiguity rationale protected against a behaviour
    # difference that doesn't actually exist (both wrappers ultimately
    # invoke this same module with the same argv), so accepting the token
    # here costs nothing and fixes a public documentation promise that was
    # false for anyone who only ran `pip install fixprove`. Backward-
    # compat is a hard requirement: the bare `fixprove <path>` form keeps
    # working completely unchanged -- this only STRIPS the token when
    # present as argv[0], never requires it | test: test_cli_check_token.py
    if argv and argv[0] == "check":
        argv = argv[1:]

    args = build_arg_parser().parse_args(argv)

    target = Path(args.path)
    if not target.exists():
        print(f"error: path not found: {target}", file=sys.stderr)
        return 2

    target_dir = target if target.is_dir() else target.parent
    cache_dir = Path(args.cache_dir) if args.cache_dir else (target_dir / ".fixprove_cache")

    py_files = discover_py_files(target)
    ts_files = discover_ts_files(target)

    build_elapsed = 0.0
    check_elapsed = 0.0
    findings = []
    # Requirement lines without an exact ==version. They are not checked, so
    # the report must say so instead of looking like a clean pass.
    # test: test_cli_unpinned.py
    unchecked_lines = []
    not_seen = {"undeclared": [], "version_mismatch": []}
    skipped = False  # set when an ecosystem is skipped for a missing manifest (D9)

    # KS-TRACE: S1.4-CLI-TIMING-DEFECT | fix (found during final delivery
    # performance verification): the original dual-ecosystem refactor
    # called check_paths()/ts_check_paths() INSIDE each ecosystem's
    # "build" timing block, so "check_seconds" in the report ended up
    # timing only the final sort_findings() call -- the actual resolution
    # work (which is what the <5s target is about) was silently folded
    # into "kb_build_seconds" instead, making the two reported numbers
    # misleading (not wrong findings, but a wrong/uninformative timing
    # breakdown). Fixed by timing KB-build and check/resolve as two
    # clearly separate spans per ecosystem, matching Session 1.3's
    # original build-vs-check separation | test:
    # test_cli_reports_separate_build_and_check_timing (existing, Session
    # 1.3), plus manual verification against a real KB build in this
    # session's Keystone Report.
    #
    # KS-TRACE: S1.4-CLI-DUAL-ECOSYSTEM | requirement: only require a
    # manifest for an ecosystem that actually has matching source files
    # present, so a TS-only or Python-only project is never blocked by an
    # irrelevant missing manifest | test: test_cli_python_only_project,
    # test_cli_ts_only_project, test_cli_mixed_project
    if py_files:
        req_path = _resolve_requirements_path(target, args.requirements)
        if not req_path.exists():
            # KS-TRACE: S4.29-SELFTEST-ORPHANED-PY | fix (found via the
            # 2026-09-12 customer self-test against
            # github.com/dyonng/one-pace-plex-automator): 2 incidental
            # legacy .py scripts with no requirements.txt anywhere in an
            # otherwise pure-TS project used to hard-return 2 here,
            # refusing to check the TS/JS code too. Degrading to a
            # warning + skipping only the Python side matches this
            # file's own graceful-ecosystem-absence contract (see module
            # docstring) one step further: a PRESENT-but-unmanifested
            # ecosystem now degrades the same way an ABSENT one already
            # did, instead of blocking the whole run | test:
            # test_cli_orphaned_py_no_requirements_still_checks_ts
            print(
                f"warning: {len(py_files)} Python file(s) found but no "
                f"requirements.txt at {req_path} -- skipping Python check. "
                f"Add --requirements to specify its location, or a "
                f"requirements.txt at the project root.",
                file=sys.stderr,
            )
            py_files = []
            skipped = True
    if py_files:
        req_path = _resolve_requirements_path(target, args.requirements)
        build_start = time.monotonic()
        py_kb = build_knowledge_base(req_path, cache_dir=cache_dir, timeout_seconds=args.timeout)
        build_elapsed += time.monotonic() - build_start
        check_start = time.monotonic()
        # Reads every installed package, so do it once and share it.
        bridge = build_import_name_bridge(py_kb)
        findings.extend(check_paths(py_files, py_kb, bridge=bridge))
        not_seen = unchecked_imports(py_files, py_kb, target_dir, bridge=bridge)
        unchecked_lines = [
            e["raw_line"].strip()
            for e in parse_requirements(req_path.read_text(encoding="utf-8-sig"))
            if not e["line_ok"]
        ]
        check_elapsed += time.monotonic() - check_start

    if ts_files:
        pkg_json_path = _resolve_package_json_path(target, args.package_json)
        if not pkg_json_path.exists():
            # KS-TRACE: S4.29-SELFTEST-ORPHANED-PY | symmetry fix: same
            # graceful-degradation treatment as the py_files case above,
            # for consistency, even though no real-world repo has
            # triggered this side yet.
            print(
                f"warning: {len(ts_files)} TypeScript/JS file(s) found but "
                f"no package.json at {pkg_json_path} -- skipping TS/JS "
                f"check. Add --package-json to specify its location, or a "
                f"package.json at the project root.",
                file=sys.stderr,
            )
            ts_files = []
            skipped = True
    if ts_files:
        pkg_json_path = _resolve_package_json_path(target, args.package_json)
        build_start = time.monotonic()
        pkg_json = json.loads(
            # KS-TRACE: SESSION-4.30-BOM-FIX | requirement: a package.json
            # written by common Windows tooling (including PowerShell's own
            # `Out-File -Encoding utf8`, the exact gotcha already on record in
            # this project's commit-message hygiene notes) can carry a UTF-8
            # BOM. `encoding="utf-8"` does not strip it and json.loads then
            # raises JSONDecodeError("Unexpected UTF-8 BOM...") -- an unhandled
            # crash on real-world input, same class as the orphaned-.py defect
            # this release already fixed. `utf-8-sig` strips a BOM if present
            # and is otherwise identical to `utf-8` for a normal file.
            # | assumption: no valid package.json needs a literal BOM preserved
            # | test: test_cli_check_package_json_with_bom_is_parsed
            pkg_json_path.read_text(encoding="utf-8-sig")
        )
        package_names = sorted(set(pkg_json.get("dependencies", {})) | set(pkg_json.get("devDependencies", {})))
        node_modules = pkg_json_path.parent / "node_modules"
        ts_kb = ts_build_knowledge_base(node_modules, package_names)
        build_elapsed += time.monotonic() - build_start
        check_start = time.monotonic()
        findings.extend(ts_check_paths(ts_files, ts_kb))
        check_elapsed += time.monotonic() - check_start

    sort_start = time.monotonic()
    findings = sort_findings(findings)
    check_elapsed += time.monotonic() - sort_start

    report = {
        "files_checked": len(py_files) + len(ts_files),
        "findings": findings,
        "kb_build_seconds": round(build_elapsed, 3),
        "check_seconds": round(check_elapsed, 3),
        "unchecked_requirements": unchecked_lines,
        "undeclared_imports": not_seen["undeclared"],
    }

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"Checked {report['files_checked']} file(s) in {check_elapsed:.3f}s (KB build: {build_elapsed:.3f}s)")
        for f in findings:
            print(f'{f["file"]}:{f["line"]}: {f["reason"]}: {f["expression"]}')
        if findings:
            print(f"\n{len(findings)} unresolved symbol(s) found.")
        elif report["files_checked"]:
            print("No unresolved symbols found.")

    if unchecked_lines:
        print(
            f"warning: {len(unchecked_lines)} requirement line(s) without an exact "
            f"version were NOT checked: {', '.join(unchecked_lines)}. "
            f"Pin them as name==version (for example with pip freeze) to check them.",
            file=sys.stderr,
        )

    if not_seen["undeclared"]:
        print(
            f"warning: {len(not_seen['undeclared'])} imported package(s) match no "
            f"line in requirements.txt and were NOT checked: "
            f"{', '.join(not_seen['undeclared'])}.",
            file=sys.stderr,
        )
    if not_seen["version_mismatch"]:
        print(
            f"warning: the installed version differs from requirements.txt, so the "
            f"names used from these were NOT checked: "
            f"{', '.join(not_seen['version_mismatch'])}. "
            f"Install the pinned version and run again.",
            file=sys.stderr,
        )

    # KS-TRACE: D9 + EMPTY-TARGET | decision: Yehor, D9 2026-09-28 (exit 2
    # only when zero files were checked after ecosystem skips; a mixed
    # project keeps 0/1, preserving S4.29-SELFTEST-ORPHANED-PY) and
    # 2026-10-05 (an empty target -- no source files, nothing skipped --
    # is ALSO exit 2: a clean result on zero checked files is a false
    # clean, and an empty target is almost always a mistyped path). The
    # report above is still printed first, so --json consumers (e.g. the
    # GitHub App workflow, which runs with `|| true` and parses stdout)
    # always get a parseable body. A future --allow-empty flag is noted,
    # not built. | assumption: files_checked counts only files actually
    # resolved, after skips | test: test_cli_nothing_checked.py
    if report["files_checked"] == 0:
        if skipped:
            print("error: every detected ecosystem was skipped -- nothing was "
                  "checked. See warning(s) above.", file=sys.stderr)
        else:
            print(f"error: no Python or TS/JS source files found under "
                  f"{target} -- nothing was checked.", file=sys.stderr)
        return 2

    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
