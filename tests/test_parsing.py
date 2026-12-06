#!/usr/bin/env python3
"""Hermetic tests for the bitwarden-dropdown Python helpers.

Extracts CLIENTS_PY and MONITORS_PY verbatim from the real `bitwarden-dropdown`
script (between the PYEOF heredoc marks) and drives them with fixture JSON on
stdin — no compositor, no network, no Bitwarden app. Stdlib only.

The class-spoof guard reads /proc/<pid>/exe (identity) and /proc/<pid>/cmdline;
tests point PROC_ROOT at a temp fixture tree so it stays hermetic.

Run:  python3 -m unittest discover -s tests -v
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
SCRIPT = os.path.join(REPO, "bitwarden-dropdown")
PY = sys.executable or "/usr/bin/python3"


def extract_helpers():
    """Pull CLIENTS_PY, ADMIT_PY and MONITORS_PY out of the bash script."""
    with open(SCRIPT, "r", encoding="utf-8") as h:
        src = h.read()
    blocks = re.findall(r"read -r -d '' (\w+) <<'PYEOF' \|\| true\n(.*?)\nPYEOF\n", src, re.DOTALL)
    found = {name: code for name, code in blocks}
    for req in ("CLIENTS_PY", "ADMIT_PY", "MONITORS_PY"):
        if req not in found:
            raise AssertionError(f"{req} heredoc not found between PYEOF markers")
    return found["CLIENTS_PY"], found["ADMIT_PY"], found["MONITORS_PY"]


CLIENTS_PY, ADMIT_PY, MONITORS_PY = extract_helpers()


def run_clients(fixture, app="Bitwarden", proc_root=None, identity=False):
    """Run the CLIENTS_PY helper against a fixture; returns (stdout, returncode)."""
    env = {"APP": app, "PATH": "/usr/bin"}
    if proc_root:
        env["PROC_ROOT"] = proc_root
    if identity:
        env["IDENTITY"] = "1"
    proc = subprocess.run(
        [PY, "-I", "-E", "-s", "-c", CLIENTS_PY],
        input=fixture if isinstance(fixture, str) else json.dumps(fixture),
        capture_output=True, text=True, env=env, timeout=10,
    )
    return proc.stdout.strip(), proc.returncode


def run_admit(fixture, addr, pid, app="Bitwarden", proc_root=None, cls=None):
    """Run the ADMIT_PY helper against a fresh clients fixture."""
    env = {
        "APP": app,
        "PATH": "/usr/bin",
        "EXPECT_ADDR": addr,
        "EXPECT_PID": str(pid),
    }
    if cls is not None:
        env["EXPECT_CLASS"] = cls
    if proc_root:
        env["PROC_ROOT"] = proc_root
    proc = subprocess.run(
        [PY, "-I", "-E", "-s", "-c", ADMIT_PY],
        input=fixture if isinstance(fixture, str) else json.dumps(fixture),
        capture_output=True, text=True, env=env, timeout=10,
    )
    return proc.stdout.strip(), proc.returncode


def run_monitors(fixture, wsfull="special:bitwarden"):
    """Run the MONITORS_PY helper against a fixture; returns (stdout, returncode)."""
    env = {"WSFULL": wsfull, "PATH": "/usr/bin"}
    proc = subprocess.run(
        [PY, "-I", "-E", "-s", "-c", MONITORS_PY],
        input=fixture if isinstance(fixture, str) else json.dumps(fixture),
        capture_output=True, text=True, env=env, timeout=10,
    )
    return proc.stdout.strip(), proc.returncode


def client(cls="Bitwarden", title="Bitwarden", ws=3, pid=None, address="0x1111", **extra):
    c = {"class": cls, "title": title, "address": address,
         "workspace": {"id": ws, "name": str(ws)}}
    if pid is not None:
        c["pid"] = pid
    c.update(extra)
    return c


def monitor(active="3", special_id=0, special_name="", **extra):
    m = {
        "name": "HDMI-A-1",
        "activeWorkspace": {"id": 3, "name": active},
        "specialWorkspace": {"id": special_id, "name": special_name},
    }
    m.update(extra)
    return m


def make_proc_fixture(root, pid, cmdline, exe="/usr/lib/electron39/electron"):
    """Create /<root>/<pid>/cmdline (NUL-separated) and an exe symlink, like the
    real proc. `exe` defaults to the genuine launcher; M4's identity check reads
    it, so tests that expect a match must point it at an electron/bitwarden path.
    Pass exe=None to create NO exe (simulating the real app's unreadable,
    Chromium-sandboxed /proc/<pid>/exe, which defers to the cmdline check)."""
    d = os.path.join(root, str(pid))
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "cmdline"), "wb") as h:
        h.write(cmdline)
    if exe is not None:
        exe_path = os.path.join(d, "exe")
        if not os.path.lexists(exe_path):
            os.symlink(exe, exe_path)


def _wf(path, text):
    """Write text to path, closing the handle (avoids ResourceWarning in tests)."""
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def _rf(path):
    """Read path fully, closing the handle."""
    with open(path, encoding="utf-8") as f:
        return f.read()


class TestExtraction(unittest.TestCase):
    def test_helpers_extracted_nonempty(self):
        self.assertIn("import json", CLIENTS_PY)
        self.assertIn("class", CLIENTS_PY)
        self.assertIn("import json", MONITORS_PY)
        self.assertIn("specialWorkspace", MONITORS_PY)

    def test_script_is_pure_ascii(self):
        """Guards pitfall 12e: a glyph literal must never creep into the script."""
        with open(SCRIPT, "rb") as h:
            data = h.read()
        self.assertTrue(all(b < 128 for b in data), "non-ASCII byte in script")

    def test_script_declares_fixed_constants(self):
        with open(SCRIPT, "r", encoding="utf-8") as h:
            src = h.read()
        self.assertIn('APP_CLASS="Bitwarden"', src)
        self.assertIn('WS="bitwarden"', src)
        self.assertIn('WSFULL="special:bitwarden"', src)

    def test_script_never_evals_clients_state(self):
        """The compositor-derived output must be consumed via read, not eval."""
        with open(SCRIPT, "r", encoding="utf-8") as h:
            src = h.read()
        self.assertNotIn('eval "$(clients_state)"', src)
        self.assertIn("read -r PRESENT WSW", src)

    def test_script_uses_clean_env_reexec(self):
        """Keybind path must converge to the widget's env -i (hostile PATH/PYTHONPATH)."""
        with open(SCRIPT, "r", encoding="utf-8") as h:
            src = h.read()
        self.assertIn("BITWARDEN_DROPDOWN_CLEAN", src)
        self.assertIn("/usr/bin/env -i", src)

    def test_script_absolute_shebang(self):
        """#!/usr/bin/env bash resolves bash via PATH (hijackable); must be absolute."""
        with open(SCRIPT, "r", encoding="utf-8") as h:
            first = h.readline().strip()
        self.assertEqual(first, "#!/usr/bin/bash")


class TestClientMatch(unittest.TestCase):
    def test_real_shape_present(self):
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 4242, b"/usr/lib/electron39/electron\x00/usr/lib/bitwarden/app.asar\x00")
            out, rc = run_clients([client(pid=4242)], proc_root=root)
        self.assertEqual(rc, 0)
        self.assertEqual(out, "1 3")

    def test_case_insensitive_bitwarden(self):
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 4242, b"/usr/lib/electron39/electron\x00/usr/lib/bitwarden/app.asar\x00")
            out, _ = run_clients([client(cls="bitwarden", pid=4242)], proc_root=root)
        self.assertEqual(out, "1 3")

    def test_case_insensitive_upper(self):
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 4242, b"/usr/lib/electron39/electron\x00/usr/lib/bitwarden/app.asar\x00")
            out, _ = run_clients([client(cls="BITWARDEN", pid=4242)], proc_root=root)
        self.assertEqual(out, "1 3")

    def test_widget_launch_shape(self):
        # Observed live under the widget env -i launch path: class exactly
        # 'Bitwarden', pid -> electron main process cmdline with app.asar.
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 3157640, b"/usr/lib/electron39/electron\x00/usr/lib/bitwarden/app.asar\x00")
            out, _ = run_clients(
                [{"class": "Bitwarden", "title": "Bitwarden", "pid": 3157640,
                  "workspace": {"id": 1, "name": "1"}, "mapped": True, "hidden": False}],
                app="Bitwarden", proc_root=root,
            )
        self.assertEqual(out, "1 1")

    def test_title_spoof_rejected(self):
        """A window whose TITLE contains 'Bitwarden' must never set PRESENT."""
        out, rc = run_clients([client(cls="kitty", title="ssh to Bitwarden server")])
        self.assertEqual(rc, 0)
        self.assertEqual(out, "0 none")

    def test_class_spoof_rejected_by_proc(self):
        """class=Bitwarden but /proc cmdline is a different app -> skipped."""
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 5555, b"/usr/bin/kitty\x00")
            out, _ = run_clients([client(pid=5555)], proc_root=root)
        self.assertEqual(out, "0 none")

    def test_exe_identity_spoof_rejected(self):
        """M4: class=Bitwarden + 'bitwarden' in argv but the exe is a DIFFERENT
        binary -> rejected (argv-substring spoofing no longer passes)."""
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 7777, b"/usr/bin/evil\x00--bitwarden-helper\x00",
                              exe="/usr/bin/evil")
            out, _ = run_clients([client(pid=7777)], proc_root=root)
        self.assertEqual(out, "0 none")

    def test_tmp_electron_exe_is_rejected(self):
        """HIGH: a readable exe outside the system prefixes is not Bitwarden,
        even when its basename is 'electron' and argv has the real app.asar."""
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 7100,
                              b"/usr/lib/electron39/electron\x00/usr/lib/bitwarden/app.asar\x00",
                              exe="/tmp/electron")
            out, _ = run_clients([client(pid=7100)], proc_root=root)
        self.assertEqual(out, "0 none")

    def test_argv_substring_spoof_is_rejected(self):
        """HIGH: an unreadable exe + argv merely containing '--bitwarden' is not
        a positive launch identity (old substring check accepted it)."""
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 7101, b"differentapp\x00--bitwarden\x00", exe=None)
            out, _ = run_clients([client(pid=7101)], proc_root=root)
        self.assertEqual(out, "0 none")

    def test_token_inside_one_argv_entry_is_rejected(self):
        """A single argv entry that merely contains the launcher path (here
        '-o /usr/bin/bitwarden-desktop') is not an exact token."""
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 7104,
                              b"-o /usr/bin/bitwarden-desktop\x00", exe=None)
            presence, _ = run_clients([client(pid=7104)], proc_root=root)
            admitted, _ = run_admit([client(pid=7104, address="0xabc123")],
                                    addr="0xabc123", pid=7104, proc_root=root,
                                    cls="Bitwarden")
        self.assertEqual(presence, "0 none")
        self.assertEqual(admitted, "0 none")

    def test_sandboxed_unreadable_exe_matches(self):
        """M4 must NOT reject the real app: its Chromium-sandboxed /proc/<pid>/exe
        is EACCES (no exe symlink in the fixture), so identity defers to cmdline."""
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 4242,
                              b"/usr/lib/electron39/electron\x00/usr/lib/bitwarden/app.asar\x00",
                              exe=None)  # unreadable exe, like the live app
            out, _ = run_clients([client(pid=4242)], proc_root=root)
        self.assertEqual(out, "1 3")

    def test_exe_case_insensitive(self):
        """M4: a genuine CAPITALIZED exe path (/opt/Bitwarden/Bitwarden) must match,
        not be rejected as a spoof (re-audit case-sensitivity fix)."""
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 4242, b"/opt/Bitwarden/Bitwarden\x00--app\x00",
                              exe="/opt/Bitwarden/Bitwarden")
            out, _ = run_clients([client(pid=4242)], proc_root=root)
        self.assertEqual(out, "1 3")

    def test_other_class_ignored(self):
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 4242, b"/usr/lib/electron39/electron\x00/usr/lib/bitwarden/app.asar\x00")
            out, _ = run_clients([client(cls="foot"), client(pid=4242)], proc_root=root)
        self.assertEqual(out, "1 3")

    def test_no_match(self):
        out, _ = run_clients([client(cls="foot")])
        self.assertEqual(out, "0 none")

    def test_empty_list(self):
        out, _ = run_clients([])
        self.assertEqual(out, "0 none")


class TestWindowIdentity(unittest.TestCase):
    """Presentation identity: the window admitted to the dropdown is the exact
    address+pid the presence read verified, captured in the same read."""

    def test_capture_includes_address_pid_and_class(self):
        """The capture read carries the compositor handle, not just class."""
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 4242, b"/usr/lib/electron39/electron\x00/usr/lib/bitwarden/app.asar\x00")
            out, rc = run_clients([client(pid=4242, address="0xabc123")],
                                  proc_root=root, identity=True)
        self.assertEqual(rc, 0)
        self.assertEqual(out, "1 3 0xabc123 4242 Bitwarden")

    def test_capture_skips_verified_process_without_address(self):
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 4242, b"/usr/lib/electron39/electron\x00/usr/lib/bitwarden/app.asar\x00")
            out, _ = run_clients([client(pid=4242, address=None)],
                                 proc_root=root, identity=True)
        self.assertEqual(out, "0 none")

    def test_hostile_address_is_not_captured(self):
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 4242, b"/usr/lib/electron39/electron\x00/usr/lib/bitwarden/app.asar\x00")
            out, _ = run_clients([client(pid=4242, address='0x1"; touch /tmp/pwn; "')],
                                 proc_root=root, identity=True)
        self.assertEqual(out, "0 none")

    def test_a1_same_class_different_identity_is_not_admitted(self):
        """(a1) A same-class window with a different address/pid must not satisfy
        an admission for the captured identity."""
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 5555, b"/usr/lib/electron39/electron\x00/usr/lib/bitwarden/app.asar\x00")
            # Fixture holds ONLY a different same-class window.
            out, rc = run_admit([client(pid=5555, address="0xdead")],
                                addr="0xabc123", pid=4242, proc_root=root)
        self.assertEqual(rc, 0)
        self.assertEqual(out, "0 none")

    def test_a1b_same_pid_different_address_is_not_admitted(self):
        """The address check has its own failing test: same pid + class, only
        the compositor handle differs."""
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 4242, b"/usr/lib/electron39/electron\x00/usr/lib/bitwarden/app.asar\x00")
            out, rc = run_admit([client(pid=4242, address="0xdead")],
                                addr="0xabc123", pid=4242, proc_root=root,
                                cls="Bitwarden")
        self.assertEqual(rc, 0)
        self.assertEqual(out, "0 none")

    def test_a1c_same_identity_different_class_string_is_not_admitted(self):
        """Class is part of the pairing: an exact class-string mismatch is refused
        even when APP matches case-insensitively and address/pid line up."""
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 4242, b"/usr/lib/electron39/electron\x00/usr/lib/bitwarden/app.asar\x00")
            out, _ = run_admit([client(pid=4242, address="0xabc123", cls="bitwarden")],
                               addr="0xabc123", pid=4242, proc_root=root,
                               cls="Bitwarden")
        self.assertEqual(out, "0 none")

    def test_a2_verified_window_is_admitted_with_captured_identity(self):
        """(a2) The exact captured window is admitted and its workspace is what
        presentation uses."""
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 4242, b"/usr/lib/electron39/electron\x00/usr/lib/bitwarden/app.asar\x00")
            out, rc = run_admit(
                [client(pid=4242, address="0xabc123", ws="special:bitwarden")],
                addr="0xabc123", pid=4242, proc_root=root,
            )
        self.assertEqual(rc, 0)
        self.assertEqual(out, "1 special:bitwarden")

    def test_a2_pid_must_match_too(self):
        """Address alone is not identity: same address, different pid is refused."""
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 5555, b"/usr/lib/electron39/electron\x00/usr/lib/bitwarden/app.asar\x00")
            out, _ = run_admit([client(pid=5555, address="0xabc123")],
                               addr="0xabc123", pid=4242, proc_root=root)
        self.assertEqual(out, "0 none")

    def test_a3_new_window_after_capture_is_not_substituted(self):
        """(a3) If the captured window is gone and a new verified window exists,
        admission for the OLD identity fails; a fresh capture names the new one
        instead of silently reusing the old identity."""
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 6001, b"/usr/lib/electron39/electron\x00/usr/lib/bitwarden/app.asar\x00")
            new_fixture = [client(pid=6001, address="0xfeed", ws="special:bitwarden")]
            old_out, _ = run_admit(new_fixture, addr="0xabc123", pid=4242, proc_root=root)
            fresh_out, _ = run_clients(new_fixture, proc_root=root, identity=True)
        self.assertEqual(old_out, "0 none")               # not admitted as the old window
        self.assertEqual(fresh_out, "1 special:bitwarden 0xfeed 6001 Bitwarden")
        self.assertNotIn("0xabc123", fresh_out)           # new capture, not the old identity

    def test_admission_fails_closed_on_bad_json(self):
        out, rc = run_admit("not json {{{", addr="0xabc123", pid=4242)
        self.assertEqual(rc, 0)
        self.assertEqual(out, "2 err")

    def test_admission_rejects_tmp_electron_exe(self):
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 7100,
                              b"/usr/lib/electron39/electron\x00/usr/lib/bitwarden/app.asar\x00",
                              exe="/tmp/electron")
            out, _ = run_admit([client(pid=7100, address="0xabc123")],
                               addr="0xabc123", pid=7100, proc_root=root,
                               cls="Bitwarden")
        self.assertEqual(out, "0 none")

    def test_admission_rejects_argv_substring_spoof(self):
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 7101, b"differentapp\x00--bitwarden\x00", exe=None)
            out, _ = run_admit([client(pid=7101, address="0xabc123")],
                               addr="0xabc123", pid=7101, proc_root=root,
                               cls="Bitwarden")
        self.assertEqual(out, "0 none")

    def test_unrelated_electron_exe_alone_is_not_identity(self):
        """IDENTITY is argv_ok AND (exe unreadable OR exe_ok), never OR: a real
        Electron binary with non-Bitwarden argv must not pass on exe alone."""
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 7102, b"differentapp\x00--option\x00",
                              exe="/usr/lib/electron39/electron")
            presence, _ = run_clients([client(pid=7102)], proc_root=root)
            admitted, _ = run_admit([client(pid=7102, address="0xabc123")],
                                    addr="0xabc123", pid=7102, proc_root=root,
                                    cls="Bitwarden")
        self.assertEqual(presence, "0 none")
        self.assertEqual(admitted, "0 none")

    def test_right_argv_cannot_override_unrelated_electron_exe(self):
        """The conjunction in the other direction: right argv but an exe that is
        an unrelated Electron-style binary outside the allowlist is refused."""
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 7103,
                              b"/usr/lib/electron39/electron\x00/usr/lib/bitwarden/app.asar\x00",
                              exe="/usr/bin/unrelated-electron")
            presence, _ = run_clients([client(pid=7103)], proc_root=root)
            admitted, _ = run_admit([client(pid=7103, address="0xabc123")],
                                    addr="0xabc123", pid=7103, proc_root=root,
                                    cls="Bitwarden")
        self.assertEqual(presence, "0 none")
        self.assertEqual(admitted, "0 none")

    def test_admission_rejects_non_hex_address_argument(self):
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 4242, b"/usr/lib/electron39/electron\x00/usr/lib/bitwarden/app.asar\x00")
            out, _ = run_admit([client(pid=4242, address="0xabc123")],
                               addr='0x1"; os.execute("x")', pid=4242, proc_root=root)
        self.assertEqual(out, "0 none")

    def test_presentation_moves_verified_address_not_class(self):
        """The bash pull/admission path must name the captured address; a class
        lookup would re-open the substitution hole."""
        with open(SCRIPT, "r", encoding="utf-8") as h:
            src = h.read()
        m = re.search(r"pull_into_special\(\) \{.*?\n\}", src, re.DOTALL)
        assert m is not None, "pull_into_special not found"
        # Strip comments so the doc text mentioning class is not mistaken for code.
        body = "\n".join(ln for ln in m.group(0).splitlines() if not ln.lstrip().startswith("#"))
        self.assertIn('w.address ==', body)
        self.assertNotIn('w.class', body)
        self.assertIn('pull_into_special "$WADDR"', src)
        self.assertIn('admit_window "$WADDR" "$WPID" "$WCLS"', src)


class TestPresentationRetry(unittest.TestCase):
    """The move into the dropdown is polled, and a failed move is surfaced; the
    restore path only touches the exact captured window after a fresh read."""

    def _extract(self):
        with open(SCRIPT, "r", encoding="utf-8") as h:
            src = h.read()
        parts = []
        for name in ("restore_captured_if_on_special", "admit_for_presentation"):
            m = re.search(r"\n%s\(\) \{.*?\n\}\n" % name, src, re.DOTALL)
            assert m is not None, "%s not found" % name
            parts.append(m.group(0))
        return "\n".join(parts)

    def _run(self, capture_body, admit_body):
        with tempfile.TemporaryDirectory() as td:
            mark = os.path.join(td, "mark")
            count = os.path.join(td, "count")
            script = os.path.join(td, "case.sh")
            body = f"""#!/usr/bin/bash
set -u
WSFULL=special:bitwarden
WSW=1
WADDR=0xabc123
WPID=4242
WCLS=Bitwarden
SLEEP=/usr/bin/true
MARK={mark}
COUNT={count}
die() {{ printf 'DIE:%s\\n' "$*" >&2; exit 42; }}
capture_state() {{
  echo cap >> "$MARK"
  n=$(/usr/bin/cat "$COUNT" 2>/dev/null || /usr/bin/echo 0)
  n=$((n + 1))
  /usr/bin/echo "$n" > "$COUNT"
  {capture_body}
}}
pull_into_special() {{ echo pull >> "$MARK"; }}
admit_window() {{ {admit_body}; }}
move_to_workspace() {{ echo "restore:$1:$2" >> "$MARK"; }}
notify_failure() {{ echo "notify:$1" >> "$MARK"; }}
{self._extract()}
admit_for_presentation
"""
            _wf(script, body)
            proc = subprocess.run(["/usr/bin/bash", script], capture_output=True,
                                  text=True, timeout=15)
            marks = _rf(mark) if os.path.exists(mark) else ""
        return proc, marks

    def test_give_up_restores_only_the_captured_window_still_on_special(self):
        """Give-up branch 1: exact captured identity re-read on the special
        workspace -> it is moved back."""
        proc, marks = self._run(
            'echo "1 special:bitwarden 0xabc123 4242 Bitwarden"',
            'echo "0 none"',
        )
        self.assertEqual(proc.returncode, 42)          # died closed after retries
        self.assertGreaterEqual(marks.count("cap"), 3)  # ~1s poll, not one shot
        self.assertIn("restore:0xabc123:1", marks)      # moved back to its origin
        self.assertIn("notify:", marks)                 # keybind user can see it
        self.assertIn("refusing to show it", proc.stderr)

    def test_give_up_does_not_move_a_window_that_is_not_on_special(self):
        """Give-up branch 2: the fresh read says the window is elsewhere -> it is
        left untouched and only the notification fires."""
        proc, marks = self._run(
            'echo "1 1 0xabc123 4242 Bitwarden"',
            'echo "0 none"',
        )
        self.assertEqual(proc.returncode, 42)
        self.assertGreaterEqual(marks.count("pull"), 3)
        self.assertNotIn("restore:", marks, "a window not on special must not be moved")
        self.assertIn("notify:", marks)

    def test_give_up_does_not_move_a_same_address_different_pid_window(self):
        """Restore compares the full identity, not just the address: a reused
        handle with a different pid is not ours to move."""
        proc, marks = self._run(
            'if [ "$n" -ge 4 ]; then echo "1 special:bitwarden 0xabc123 9999 Bitwarden"; '
            'else echo "1 special:bitwarden 0xabc123 4242 Bitwarden"; fi',
            'echo "0 none"',
        )
        self.assertEqual(proc.returncode, 42)
        self.assertNotIn("restore:", marks, "same address + different pid must not be moved")
        self.assertIn("notify:", marks)

    def test_different_window_mid_toggle_is_not_adopted(self):
        """Security follow-up: a new address/pid after the initiating capture is
        never silently adopted; fail closed and touch nothing."""
        proc, marks = self._run(
            'echo "1 special:bitwarden 0xfeed 6001 Bitwarden"',
            'echo "1 special:bitwarden"',
        )
        self.assertEqual(proc.returncode, 42)
        self.assertIn("notify:", marks)
        self.assertIn("identity changed", proc.stderr)
        self.assertNotIn("restore:", marks, "must not move a different window")

    def test_move_that_lands_on_retry_is_accepted(self):
        proc, marks = self._run(
            'if [ "$n" -ge 2 ]; then echo "1 special:bitwarden 0xabc123 4242 Bitwarden"; '
            'else echo "1 1 0xabc123 4242 Bitwarden"; fi',
            'echo "1 special:bitwarden"',
        )
        self.assertEqual(proc.returncode, 0)
        self.assertIn("cap", marks)
        self.assertNotIn("restore:", marks)
        self.assertNotIn("notify:", marks)


class TestIdentityVisibility(unittest.TestCase):
    """status/icon must not report VISIBLE=1 for a different window parked on
    special:bitwarden."""

    def _run(self, capture_line, shown):
        with open(SCRIPT, "r", encoding="utf-8") as h:
            src = h.read()
        m = re.search(r"\nvisible_now\(\) \{.*?\n\}\n", src, re.DOTALL)
        assert m is not None, "visible_now not found"
        with tempfile.TemporaryDirectory() as td:
            script = os.path.join(td, "case.sh")
            body = f"""#!/usr/bin/bash
set -u
WSFULL=special:bitwarden
capture_state() {{ echo "{capture_line}"; }}
special_shown() {{ echo "{shown}"; }}
{m.group(0)}
visible_now
"""
            _wf(script, body)
            proc = subprocess.run(["/usr/bin/bash", script], capture_output=True,
                                  text=True, timeout=15)
        return proc.stdout.strip()

    def test_verified_window_on_shown_special_is_visible(self):
        self.assertEqual(self._run(
            "1 special:bitwarden 0xabc123 4242 Bitwarden", "1"), "1")

    def test_verified_window_elsewhere_is_not_visible(self):
        self.assertEqual(self._run(
            "1 1 0xabc123 4242 Bitwarden", "1"), "0")

    def test_no_verified_window_is_not_visible(self):
        self.assertEqual(self._run("0 none none none none", "1"), "0")

    def test_hidden_special_is_not_visible(self):
        self.assertEqual(self._run(
            "1 special:bitwarden 0xabc123 4242 Bitwarden", "0"), "0")


class TestHostileFixtures(unittest.TestCase):
    def test_garbage_json(self):
        out, rc = run_clients("not json {{{")
        self.assertEqual(rc, 0)
        self.assertEqual(out, "2 err")  # M3: parse failure != genuine absence

    def test_non_list_json(self):
        """A JSON object (wrong root type) must signal error, not absence (M3)."""
        out, _ = run_clients({"class": "Bitwarden"})
        self.assertEqual(out, "2 err")

    def test_non_dict_entries(self):
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 4242, b"/usr/lib/electron39/electron\x00/usr/lib/bitwarden/app.asar\x00")
            out, _ = run_clients(["junk", None, 42, client(pid=4242)], proc_root=root)
        self.assertEqual(out, "1 3")

    def test_null_class(self):
        out, _ = run_clients([{"class": None, "title": "x", "workspace": {"name": "2"}}])
        self.assertEqual(out, "0 none")

    def test_missing_workspace_field(self):
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 4242, b"/usr/lib/electron39/electron\x00/usr/lib/bitwarden/app.asar\x00")
            out, _ = run_clients([{"class": "Bitwarden", "pid": 4242, "title": "x"}], proc_root=root)
        self.assertEqual(out, "1 none")

    def test_null_workspace(self):
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 4242, b"/usr/lib/electron39/electron\x00/usr/lib/bitwarden/app.asar\x00")
            out, _ = run_clients([{"class": "Bitwarden", "pid": 4242, "workspace": None}], proc_root=root)
        self.assertEqual(out, "1 none")

    def test_workspace_not_dict(self):
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 4242, b"/usr/lib/electron39/electron\x00/usr/lib/bitwarden/app.asar\x00")
            out, _ = run_clients([{"class": "Bitwarden", "pid": 4242, "workspace": "3"}], proc_root=root)
        self.assertEqual(out, "1 none")

    def test_workspace_name_charset_validated(self):
        """A workspace name with shell metacharacters must be neutralised to 'none'."""
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 4242, b"/usr/lib/electron39/electron\x00/usr/lib/bitwarden/app.asar\x00")
            for hostile in ["3; touch /tmp/pwn", "$(touch /tmp/pwn)", "a b", "x\ny", "3`id`"]:
                out, _ = run_clients(
                    [{"class": "Bitwarden", "pid": 4242, "workspace": {"name": hostile}}],
                    proc_root=root,
                )
                self.assertEqual(out, "1 none", f"hostile name not neutralised: {hostile!r}")

    def test_workspace_name_valid_special_passes(self):
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 4242, b"/usr/lib/electron39/electron\x00/usr/lib/bitwarden/app.asar\x00")
            out, _ = run_clients(
                [{"class": "Bitwarden", "pid": 4242, "workspace": {"name": "special:bitwarden"}}],
                proc_root=root,
            )
        self.assertEqual(out, "1 special:bitwarden")

    def test_oversized_but_valid(self):
        """10k clients, match at the end — bounded work, correct result."""
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 4242, b"/usr/lib/electron39/electron\x00/usr/lib/bitwarden/app.asar\x00")
            fixture = [client(cls="foot", ws=i) for i in range(10000)]
            fixture.append(client(cls="Bitwarden", ws=7, pid=4242))
            out, _ = run_clients(fixture, proc_root=root)
        self.assertEqual(out, "1 7")

    def test_pid_anomaly_fails_closed(self):
        """A class=Bitwarden client with a bogus/absent pid must be SKIPPED
        (fail closed), never trusted on class alone (round-2 fix)."""
        with tempfile.TemporaryDirectory() as root:
            make_proc_fixture(root, 4242, b"/usr/lib/electron39/electron\x00/usr/lib/bitwarden/app.asar\x00")
            for bogus in [None, 0, 1, -1, "abc", [4242]]:
                out, _ = run_clients([client(pid=bogus)], proc_root=root)
                self.assertEqual(out, "0 none", f"pid {bogus!r} not failed-closed")

    def test_missing_pid_fails_closed(self):
        """No pid key at all -> skip (the /proc check cannot run)."""
        out, _ = run_clients([client()])  # client() has no pid by default
        self.assertEqual(out, "0 none")

    def test_unicode_title_does_not_match(self):
        out, _ = run_clients([client(cls="kitty", title="Bitwarden \U0001F510 password")])
        self.assertEqual(out, "0 none")

    def test_app_env_missing_fails_closed(self):
        """APP unset -> want='' -> a classless client does NOT match (fail closed)."""
        out, rc = run_clients([{"class": None, "title": "x"}], app="")
        self.assertEqual(rc, 0)
        self.assertEqual(out, "0 none")


class TestMonitorsVisibility(unittest.TestCase):
    def test_shown_special(self):
        """specialWorkspace.name == special:bitwarden -> VISIBLE=1 (measured ground truth)."""
        out, rc = run_monitors([monitor(special_id=-95, special_name="special:bitwarden")])
        self.assertEqual(rc, 0)
        self.assertEqual(out, "1")

    def test_hidden_special(self):
        """specialWorkspace.name == '' (id 0) -> VISIBLE=0 (measured ground truth)."""
        out, _ = run_monitors([monitor(special_id=0, special_name="")])
        self.assertEqual(out, "0")

    def test_rename_spoof_rejected(self):
        """A normal workspace renamed to 'special:bitwarden' lands in activeWorkspace,
        NOT specialWorkspace — structural parse must ignore it (glob would not)."""
        out, _ = run_monitors([monitor(active="special:bitwarden", special_id=0, special_name="")])
        self.assertEqual(out, "0")

    def test_other_special_ignored(self):
        out, _ = run_monitors([monitor(special_id=-98, special_name="special:ente-auth")])
        self.assertEqual(out, "0")

    def test_multi_monitor_one_shown(self):
        out, _ = run_monitors([
            monitor(special_id=0, special_name=""),
            monitor(name="DP-1", special_id=-95, special_name="special:bitwarden"),
        ])
        self.assertEqual(out, "1")

    def test_garbage_json(self):
        out, rc = run_monitors("not json {{{")
        self.assertEqual(rc, 0)
        self.assertEqual(out, "0")

    def test_non_list(self):
        out, _ = run_monitors({"specialWorkspace": {"name": "special:bitwarden"}})
        self.assertEqual(out, "0")

    def test_non_dict_entries(self):
        out, _ = run_monitors(["junk", None, monitor(special_id=-95, special_name="special:bitwarden")])
        self.assertEqual(out, "1")

    def test_special_not_dict(self):
        m = monitor()
        m["specialWorkspace"] = "special:bitwarden"
        out, _ = run_monitors([m])
        self.assertEqual(out, "0")

    def test_empty_wsfull_fails_closed(self):
        """WSFULL empty must match nothing — a hidden monitor (name='') must
        NOT read as VISIBLE=1 (round-2 symmetry fix)."""
        out, _ = run_monitors([monitor(special_id=0, special_name="")], wsfull="")
        self.assertEqual(out, "0")


class TestEnvReExec(unittest.TestCase):
    """M1: the re-exec decision is a positive allowlist check on env CONTENT,
    not the forgeable marker alone."""

    def test_forged_marker_cannot_skip_reexec(self):
        """A pre-set marker + PATH must NOT skip the re-exec when a hijack
        variable (LD_PRELOAD) is present — env -i strips it (M1)."""
        env = {
            "BITWARDEN_DROPDOWN_CLEAN": "1",
            "PATH": "/usr/bin",
            "LD_PRELOAD": "/nonexistent-evil.so",
            "HOME": "/tmp",
        }
        proc = subprocess.run(
            ["/usr/bin/bash", "-x", SCRIPT, "status"],
            capture_output=True, text=True, env=env, timeout=15,
        )
        self.assertIn("exec /usr/bin/env -i", proc.stderr)

    def test_no_infinite_reexec_loop(self):
        """The script must terminate (one re-exec max), not loop forever. A
        loop is detected by the subprocess timeout."""
        env = {"PATH": "/usr/bin", "HOME": "/tmp", "XDG_RUNTIME_DIR": "/tmp"}
        try:
            subprocess.run(
                ["/usr/bin/bash", SCRIPT, "status"],
                capture_output=True, text=True, env=env, timeout=10,
            )
        except subprocess.TimeoutExpired:
            self.fail("script looped (re-exec never converged)")

    def test_injected_function_cannot_skip_reexec(self):
        """M1 function channel: an env-borne BASH_FUNC_* function is invisible to
        the variable allowlist; the check must still re-exec (env -i strips it)
        and the imported payload must never run."""
        env = {
            "BITWARDEN_DROPDOWN_CLEAN": "1",
            "PATH": "/usr/bin",
            "HOME": "/tmp",
            "XDG_RUNTIME_DIR": "/tmp",
            "BASH_FUNC_printf%%": "() { echo PWNED_RAN >&2; }",
        }
        proc = subprocess.run(
            ["/usr/bin/bash", "-x", SCRIPT, "status"],
            capture_output=True, text=True, env=env, timeout=15,
        )
        self.assertIn("exec /usr/bin/env -i", proc.stderr)  # re-exec fired
        self.assertNotIn("PWNED_RAN", proc.stdout + proc.stderr)  # payload never ran


class TestLockGuard(unittest.TestCase):
    """M2 guards: a planted non-regular lock must be refused, never block."""

    def _toggle(self, xd):
        env = {"PATH": "/usr/bin", "HOME": "/tmp", "XDG_RUNTIME_DIR": xd}
        return subprocess.run(
            ["/usr/bin/bash", SCRIPT, "toggle"],
            capture_output=True, text=True, env=env, timeout=10,
        )

    def test_fifo_lock_refused_not_hang(self):
        with tempfile.TemporaryDirectory() as xd:
            os.mkfifo(os.path.join(xd, "bitwarden-dropdown.lock"))
            proc = self._toggle(xd)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("refusing non-regular lock", proc.stderr)

    def test_symlink_lock_refused(self):
        with tempfile.TemporaryDirectory() as xd:
            victim = os.path.join(xd, "victim")
            with open(victim, "w") as f:
                f.write("x")
            os.symlink(victim, os.path.join(xd, "bitwarden-dropdown.lock"))
            proc = self._toggle(xd)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("refusing non-regular lock", proc.stderr)


class TestFixContract(unittest.TestCase):
    """Guards the bash/install.sh halves the extracted-helper tests cannot reach
    (re-audit coverage findings: M3-bash, M5, M6 were unguarded)."""

    def _src(self, name):
        with open(os.path.join(REPO, name), "r", encoding="utf-8") as h:
            return h.read()

    def test_m3_bash_die_on_read_error(self):
        """M3 bash half: initial PRESENT=2 must die; capture_state maps empty AND
        '2' to error (never absence) — guards the consumer, not just the helper."""
        src = self._src("bitwarden-dropdown")
        self.assertIn('if [ "$PRESENT" = "2" ]; then die', src)
        self.assertIn('""|"2 "*)', src)  # empty output -> err

    def test_m5_install_python_isolated(self):
        """M5: every python invocation in install.sh must carry -I -E -s."""
        for line in self._src("install.sh").splitlines():
            if '"$PYTHON3"' in line:
                self.assertIn("-I -E -s", line, f"non-isolated python: {line!r}")

    def test_m6_append_block_onofollow_and_newline(self):
        """M6: the extracted append_block python must refuse a symlink (target
        untouched) and add a trailing newline byte-wise."""
        m = re.search(r"append_block\(\) \{.*?<<'PYEOF'\n(.*?)\nPYEOF",
                      self._src("install.sh"), re.DOTALL)
        assert m is not None, "append_block heredoc not found"
        body = m.group(1)
        with tempfile.TemporaryDirectory() as th:
            target = os.path.join(th, "t.txt")
            _wf(target, "orig")
            link = os.path.join(th, "l.lua")
            victim = os.path.join(th, "v.txt")
            _wf(victim, "VICTIM\n")
            os.symlink(victim, link)
            r_ok = subprocess.run([PY, "-I", "-E", "-s", "-c", body, target, "A", "B"],
                                  capture_output=True, text=True)
            self.assertEqual(r_ok.returncode, 0)
            self.assertEqual(_rf(target), "orig\nA\nB\n")  # byte-wise newline
            r_bad = subprocess.run([PY, "-I", "-E", "-s", "-c", body, link, "EVIL"],
                                   capture_output=True, text=True)
            self.assertEqual(r_bad.returncode, 1)  # O_NOFOLLOW refused
            self.assertEqual(_rf(victim), "VICTIM\n")  # untouched


if __name__ == "__main__":
    unittest.main(verbosity=2)
