#!/usr/bin/env python3
"""Hermetic install/uninstall tests for ownership and preservation.

Each test runs the REAL install.sh with a temporary HOME, so it exercises the
same absolute-path code the user runs. No compositor is needed: hyprctl and its
reload/probe calls are best-effort and only print warnings without Hyprland.
"""
import os
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
INSTALL = os.path.join(REPO, "install.sh")
REPO_HELPER = os.path.join(REPO, "bitwarden-dropdown")
REPO_RULES = os.path.join(REPO, "hypr", "bitwarden.lua")
FIXTURES = os.path.join(HERE, "fixtures")
OLD_HELPER = os.path.join(FIXTURES, "bitwarden-dropdown-1.0.3")
OLD_RULES = os.path.join(FIXTURES, "bitwarden.lua-1.0.3")


def _wf(path, text):
    with open(path, "w", encoding="utf-8") as h:
        h.write(text)


def _rf(path):
    with open(path, encoding="utf-8") as h:
        return h.read()


class InstallCase(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.home = self._td.name
        hypr = os.path.join(self.home, ".config", "hypr")
        os.makedirs(hypr)
        _wf(os.path.join(hypr, "hyprland.lua"), "-- user hyprland config\n")
        _wf(os.path.join(hypr, "bindings.lua"), "-- user bindings\n")
        self.bin = os.path.join(self.home, ".local", "bin", "bitwarden-dropdown")
        self.rules = os.path.join(hypr, "bitwarden.lua")

    def run_install(self, *args):
        env = {
            "HOME": self.home,
            "PATH": "/usr/bin",
            "LANG": "C",
            "LC_ALL": "C",
        }
        return subprocess.run(
            ["/usr/bin/bash", INSTALL, *args],
            capture_output=True, text=True, env=env, timeout=90,
        )

    def install(self):
        proc = self.run_install("install")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return proc

    def uninstall(self, *extra):
        proc = self.run_install("uninstall", *extra)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return proc

    def backups(self, path):
        parent = os.path.dirname(path)
        base = os.path.basename(path)
        return [
            os.path.join(parent, n) for n in os.listdir(parent)
            if n.startswith(base + ".bak")
        ]


class TestOwnedInstall(InstallCase):
    def test_b3_unmodified_plugin_files_are_installed_and_removed(self):
        """(b3) The normal path still replaces and removes plugin-owned files."""
        self.install()
        self.assertEqual(_rf(self.bin), _rf(REPO_HELPER))
        self.assertEqual(_rf(self.rules), _rf(REPO_RULES))
        self.assertTrue(os.access(self.bin, os.X_OK))

        # A second install is idempotent and keeps the owned files current.
        self.install()
        self.assertEqual(_rf(self.bin), _rf(REPO_HELPER))

        self.uninstall()
        self.assertFalse(os.path.exists(self.bin), "owned helper not removed")
        self.assertFalse(os.path.exists(self.rules), "owned rule not removed")
        hypr = _rf(os.path.join(self.home, ".config", "hypr", "hyprland.lua"))
        self.assertNotIn("meviusisback.bitwarden-dropdown", hypr, "hook left behind")
        binds = _rf(os.path.join(self.home, ".config", "hypr", "bindings.lua"))
        self.assertNotIn("meviusisback.bitwarden-dropdown", binds, "keybind left behind")
        state = os.path.join(
            self.home, ".local", "state",
            "meviusisback.bitwarden-dropdown", "installed-files",
        )
        self.assertFalse(os.path.exists(state), "empty state file left behind")
        self.assertFalse(os.path.exists(os.path.dirname(state)),
                         "empty state directory left behind")

    def test_previous_release_replaced_when_state_file_is_missing(self):
        """(item 2) Recognise a shipped previous release after state loss."""
        self.install()  # creates the state record
        state = os.path.join(
            self.home, ".local", "state",
            "meviusisback.bitwarden-dropdown", "installed-files",
        )
        self.assertTrue(os.path.isfile(state), "test setup must create state")
        os.unlink(state)  # simulate a cleared/lost state record
        _wf(self.bin, _rf(OLD_HELPER))
        _wf(self.rules, _rf(OLD_RULES))

        proc = self.install()
        self.assertEqual(_rf(self.bin), _rf(REPO_HELPER),
                         "previous-release helper was not upgraded after state loss")
        self.assertEqual(_rf(self.rules), _rf(REPO_RULES),
                         "previous-release rule was not upgraded after state loss")
        self.assertTrue(any(_rf(b) == _rf(OLD_HELPER) for b in self.backups(self.bin)))
        self.assertTrue(any(_rf(b) == _rf(OLD_RULES) for b in self.backups(self.rules)))
        self.assertIn("toggle helper installed", proc.stdout)
        self.assertIn("window rule installed", proc.stdout)

    def test_install_refreshes_the_ownership_record(self):
        self.install()
        state = os.path.join(
            self.home, ".local", "state",
            "meviusisback.bitwarden-dropdown", "installed-files",
        )
        self.assertTrue(os.path.isfile(state), "ownership record missing")
        text = _rf(state)
        self.assertIn(self.bin, text)
        self.assertIn(self.rules, text)

    def test_owned_previous_version_is_replaced_with_backup(self):
        """(b3) An unmodified file recorded by a previous install is upgraded."""
        self.install()
        state = os.path.join(
            self.home, ".local", "state",
            "meviusisback.bitwarden-dropdown", "installed-files",
        )
        old = "#!/usr/bin/bash\n# previous plugin release\nexit 0\n"
        _wf(self.bin, old)
        import hashlib
        old_hash = hashlib.sha256(old.encode()).hexdigest()
        lines = []
        for line in _rf(state).splitlines():
            h, p = line.split("\t", 1)
            lines.append(f"{old_hash}\t{p}" if p == self.bin else line)
        _wf(state, "\n".join(lines) + "\n")

        self.install()
        self.assertEqual(_rf(self.bin), _rf(REPO_HELPER))
        backups = self.backups(self.bin)
        self.assertTrue(any(_rf(b) == old for b in backups),
                        "previous release was not backed up before upgrade")


class TestInstallPreservesModified(InstallCase):
    def test_b1_modified_helper_survives_install_and_is_reported(self):
        """(b1) A user-modified helper must not be overwritten silently."""
        self.install()
        local = _rf(self.bin) + "\n# LOCAL CUSTOMIZATION\n"
        _wf(self.bin, local)

        proc = self.install()
        self.assertEqual(_rf(self.bin), local, "modified helper was overwritten")
        self.assertIn("keeping modified or unrelated toggle helper", proc.stdout)
        self.assertIn(self.bin, proc.stdout)
        self.assertIn("--force", proc.stdout)
        self.assertEqual(self.backups(self.bin), [], "kept file must not be 'backed up'")

    def test_b1_pre_existing_unrelated_helper_survives_install(self):
        """No prior record + different content => unrelated, keep it, and do not
        claim a working install: the keybind runs the kept file."""
        os.makedirs(os.path.dirname(self.bin))
        unrelated = "#!/bin/sh\necho someone-elses-helper\n"
        _wf(self.bin, unrelated)

        proc = self.install()
        self.assertEqual(_rf(self.bin), unrelated)
        self.assertIn("keeping modified or unrelated toggle helper", proc.stdout)
        self.assertIn("SUPER + SHIFT + B will run that file", proc.stdout)
        self.assertNotIn("Installed. Press SUPER + SHIFT + B", proc.stdout)

    def test_modified_rule_survives_install_and_is_reported(self):
        self.install()
        local = _rf(self.rules) + "\n-- LOCAL RULE\n"
        _wf(self.rules, local)

        proc = self.install()
        self.assertEqual(_rf(self.rules), local)
        self.assertIn("keeping modified or unrelated window rule", proc.stdout)


class TestUninstallPreservesModified(InstallCase):
    def test_b2_modified_rule_survives_uninstall_and_is_reported(self):
        """(b2) Uninstall only deletes a rule file that still matches ours."""
        self.install()
        local = _rf(self.rules) + "\n-- LOCAL RULE\n"
        _wf(self.rules, local)

        proc = self.uninstall()
        self.assertTrue(os.path.exists(self.rules), "modified rule was deleted")
        self.assertEqual(_rf(self.rules), local)
        self.assertIn("keeping modified or unrelated window rule", proc.stdout)
        self.assertIn(self.rules, proc.stdout)
        # The unmodified helper is still owned and must still be removed.
        self.assertFalse(os.path.exists(self.bin))

    def test_modified_helper_survives_uninstall(self):
        self.install()
        local = _rf(self.bin) + "\n# LOCAL\n"
        _wf(self.bin, local)

        proc = self.uninstall()
        self.assertTrue(os.path.exists(self.bin))
        self.assertEqual(_rf(self.bin), local)
        self.assertIn("keeping modified or unrelated toggle helper", proc.stdout)

    def test_uninstall_without_state_keeps_content_only_files(self):
        """(item 5) Content alone is not ownership proof: no state record -> keep
        even a byte-identical shipped file (state it in the README)."""
        os.makedirs(os.path.dirname(self.bin))
        _wf(self.bin, _rf(REPO_HELPER))
        _wf(self.rules, _rf(REPO_RULES))

        proc = self.uninstall()
        self.assertTrue(os.path.exists(self.bin), "deleted on content alone")
        self.assertTrue(os.path.exists(self.rules), "deleted on content alone")
        self.assertIn("keeping modified or unrelated toggle helper", proc.stdout)
        self.assertIn("keeping modified or unrelated window rule", proc.stdout)


class TestForce(InstallCase):
    def test_b4_force_overwrites_modified_helper_with_backup(self):
        """(b4) --force is the explicit confirmation to replace; back up first."""
        self.install()
        local = _rf(self.bin) + "\n# LOCAL\n"
        _wf(self.bin, local)

        proc = self.run_install("install", "--force")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(_rf(self.bin), _rf(REPO_HELPER))
        backups = self.backups(self.bin)
        self.assertTrue(backups, "force replacement made no backup")
        self.assertTrue(any(_rf(b) == local for b in backups),
                        "backup does not hold the replaced local content")

    def test_b4_force_removes_modified_rule_with_backup(self):
        self.install()
        local = _rf(self.rules) + "\n-- LOCAL\n"
        _wf(self.rules, local)

        proc = self.run_install("uninstall", "--force")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertFalse(os.path.exists(self.rules))
        backups = self.backups(self.rules)
        self.assertTrue(backups, "forced removal made no backup")
        self.assertTrue(any(_rf(b) == local for b in backups))

    def test_force_accepts_leading_flag(self):
        self.install()
        local = _rf(self.bin) + "\n# LOCAL\n"
        _wf(self.bin, local)
        proc = self.run_install("--force", "install")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(_rf(self.bin), _rf(REPO_HELPER))

    def test_force_backup_does_not_follow_a_planted_symlink(self):
        """(item 4) A pre-planted .bak symlink must not redirect the backup."""
        self.install()
        local = _rf(self.bin) + "\n# LOCAL\n"
        _wf(self.bin, local)
        victim = os.path.join(self.home, "victim.txt")
        _wf(victim, "VICTIM\n")
        os.symlink(victim, self.bin + ".bak")

        proc = self.run_install("install", "--force")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertEqual(_rf(victim), "VICTIM\n", "backup wrote through planted symlink")
        self.assertEqual(_rf(self.bin), _rf(REPO_HELPER))
        self.assertEqual(_rf(self.bin + ".bak.1"), local)


class TestHomeValidation(InstallCase):
    def test_relative_home_is_refused(self):
        env = {"HOME": "relative/home", "PATH": "/usr/bin", "LANG": "C"}
        proc = subprocess.run(["/usr/bin/bash", INSTALL, "install"],
                              capture_output=True, text=True, env=env, timeout=60)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("HOME must be an absolute path", proc.stderr)

    def test_symlinked_local_directory_is_refused(self):
        target = os.path.join(self.home, "real-local")
        os.makedirs(target)
        os.symlink(target, os.path.join(self.home, ".local"))
        proc = self.run_install("install")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("refusing symlinked directory", proc.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
