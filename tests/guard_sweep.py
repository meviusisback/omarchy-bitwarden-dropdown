#!/usr/bin/env python3
"""Guard-deletion sweep.

Each case copies this repo to a scratch directory, deletes exactly one guard,
and runs the named test. The sweep passes only when that test FAILS (proving
the guard is what the test exercises). Nothing in the working tree is modified.

Run: python3 tests/guard_sweep.py [-v]
"""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PY = sys.executable or "/usr/bin/python3"

# name, relative file, old text, replacement, occurrences, test
CASES = [
    (
        "address identity match before admit",
        "bitwarden-dropdown",
        '    if c.get("address") != addr:\n        continue\n',
        "",
        1,
        "test_parsing.TestWindowIdentity.test_a1b_same_pid_different_address_is_not_admitted",
    ),
    (
        "readable-exe system-prefix check",
        "bitwarden-dropdown",
        "and real.startswith(EXE_ROOTS))",
        "and True)",
        2,
        "test_parsing.TestWindowIdentity.test_admission_rejects_tmp_electron_exe",
    ),
    (
        "NUL-only argv (no space split)",
        "bitwarden-dropdown",
        '        args = [x.decode("utf-8", "surrogateescape")\n                for x in raw.split(b"\\x00") if x]',
        '        args = [x.decode("utf-8", "surrogateescape")\n                for part in raw.split(b"\\x00") if part for x in part.split(b" ") if x]',
        2,
        "test_parsing.TestClientMatch.test_token_inside_one_argv_entry_is_rejected",
    ),
    (
        "identity composition AND (not OR fallback)",
        "bitwarden-dropdown",
        "return argv_ok(args) and (exe is None or exe_ok(exe))",
        "return argv_ok(args) or (exe is None or exe_ok(exe))",
        2,
        "test_parsing.TestWindowIdentity.test_unrelated_electron_exe_alone_is_not_identity",
    ),
    (
        "restore full identity (address+pid+class)",
        "bitwarden-dropdown",
        '  [ "$a" = "$WADDR" ] && [ "$pid" = "$WPID" ] && [ "$cls" = "$WCLS" ] || return 0',
        '  [ "$a" = "$WADDR" ] && [ "$cls" = "$WCLS" ] || return 0',
        1,
        "test_parsing.TestPresentationRetry.test_give_up_does_not_move_a_same_address_different_pid_window",
    ),
    (
        "mid-toggle identity adoption guard",
        "bitwarden-dropdown",
        'if [ "$a" != "$WADDR" ] || [ "$pid" != "$WPID" ] || [ "$cls" != "$WCLS" ]; then',
        "if false; then",
        1,
        "test_parsing.TestPresentationRetry.test_different_window_mid_toggle_is_not_adopted",
    ),
    (
        "restore fresh-read special-workspace guard",
        "bitwarden-dropdown",
        '  [ "$ws" = "$WSFULL" ] || return 0\n  move_to_workspace "$WADDR" "$origin"',
        '  move_to_workspace "$WADDR" "$origin"',
        1,
        "test_parsing.TestPresentationRetry.test_give_up_does_not_move_a_window_that_is_not_on_special",
    ),
    (
        "move retry loop",
        "bitwarden-dropdown",
        '  local st ws a pid cls i origin="${WSW:-none}"\n  for i in 1 2 3; do',
        '  local st ws a pid cls i origin="${WSW:-none}"\n  for i in 1; do',
        1,
        "test_parsing.TestPresentationRetry.test_give_up_restores_only_the_captured_window_still_on_special",
    ),
    (
        "modification check before write",
        "install.sh",
        "                if not force and not (owned == cur or cur in known):",
        "                if False:",
        1,
        "test_install.TestInstallPreservesModified.test_b1_modified_helper_survives_install_and_is_reported",
    ),
    (
        "ownership+content check before delete",
        "install.sh",
        "            if owned is not None and owned == cur:",
        "            if True:",
        1,
        "test_install.TestUninstallPreservesModified.test_b2_modified_rule_survives_uninstall_and_is_reported",
    ),
    (
        "known-release hash fallback before write",
        "install.sh",
        "if not force and not (owned == cur or cur in known):",
        "if not force and not (owned == cur):",
        1,
        "test_install.TestOwnedInstall.test_previous_release_replaced_when_state_file_is_missing",
    ),
]


def run_case(case):
    name, rel, old, new, expected, test = case
    with tempfile.TemporaryDirectory(prefix="bw-guard-") as td:
        dst = os.path.join(td, "repo")
        shutil.copytree(
            ROOT, dst,
            ignore=shutil.ignore_patterns(".git", "__pycache__", "*.pyc"),
        )
        path = os.path.join(dst, rel)
        with open(path, encoding="utf-8") as h:
            data = h.read()
        count = data.count(old)
        if count < expected:
            return name, test, False, "mutation text not found (%d < %d)" % (count, expected)
        with open(path, "w", encoding="utf-8") as h:
            h.write(data.replace(old, new, expected))
        proc = subprocess.run(
            [PY, "-m", "unittest", test],
            cwd=os.path.join(dst, "tests"),
            capture_output=True, text=True, timeout=180,
        )
        ok = proc.returncode != 0
        detail = "test failed as expected" if ok else "test STILL PASSED"
        if not ok and "-v" in sys.argv:
            detail += "\n" + proc.stdout + proc.stderr
        return name, test, ok, detail


def main():
    failures = 0
    rows = []
    for case in CASES:
        name, test, ok, detail = run_case(case)
        failures += 0 if ok else 1
        rows.append((name, test, ok, detail))
        print("%-42s %-4s %s" % (name, "ok" if ok else "FAIL", test))
        if not ok or "-v" in sys.argv:
            print("    %s" % detail)
    print()
    print("%d/%d guards exercised by a failing test" % (len(CASES) - failures, len(CASES)))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
