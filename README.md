<div align="center">

# Bitwarden dropdown

**The real Bitwarden desktop app as an overlay dropdown: shield icon in the bar and `SUPER + SHIFT + B` toggle from anywhere.**

[![Release](https://img.shields.io/github/v/release/meviusisback/omarchy-bitwarden-dropdown)](https://github.com/meviusisback/omarchy-bitwarden-dropdown/releases)
[![License: MIT](https://img.shields.io/github/license/meviusisback/omarchy-bitwarden-dropdown)](LICENSE)
![Linux](https://img.shields.io/badge/linux-supported-1793d1)

![Bitwarden dropdown](preview.png)

</div>

## Why it exists

You need your password manager everywhere, but opening its window breaks the flow:
occupied workspace, lost focus, a window to close again. This plugin treats the
official Bitwarden app as a dropdown: one keypress and it appears over what you
are doing, another and it is gone. Login, sync and search stay in the official
app — no CLI, no session token in the plugin.

## What it does

- **Bar widget** (`BarWidget.qml`, plugin `meviusisback.bitwarden`): shield
  button, click = toggle, state probed every 2 s. A shown dropdown also gets the
  bar's own open-panel dash under the shield, and the mark's colour is measured
  against the bar it is drawn on: the accent's hue is kept and walked toward the
  bar's own ink until it reads. On a clear or glassy bar the surface cannot be
  sampled, so the mark falls back to the bar ink and the dash carries the state.
  It never touches secrets: it only reads `VISIBLE=0/1` and never logs raw
  output.
- **Dropdown on a special workspace**: the Bitwarden window lives hidden and
  appears as an overlay when you call it, from any workspace.
- **Global keybind `SUPER + SHIFT + B`** → `~/.local/bin/bitwarden-dropdown toggle`.
- **Simple close**: press `SUPER + SHIFT + B` again. If you have
  `special_fallthrough` enabled (already set by the dropdown-terminal plugin),
  just clicking outside is enough.
- **No secrets touched**: login and vault stay in the Bitwarden app. The
  script reads window state from the compositor and, to check that the window
  really is Bitwarden, `/proc/<pid>/exe` and `/proc/<pid>/cmdline` of the
  matching pid; it launches the app when it is not running. It never reads or
  writes vault data.

## Install

```bash
omarchy plugin add https://github.com/meviusisback/omarchy-bitwarden-dropdown.git
omarchy plugin enable meviusisback.bitwarden
cd ~/.config/omarchy/plugins/meviusisback.bitwarden
./install.sh
```

`install.sh` is idempotent (marked blocks, never duplicated) and touches only
the files it owns:

1. copies `bitwarden-dropdown` to `~/.local/bin/` (mode 755, verified through the
   same O_NOFOLLOW descriptor used to hash it)
2. copies `hypr/bitwarden.lua` to `~/.config/hypr/`
3. adds the load hook to `~/.config/hypr/hyprland.lua`
4. adds the `SUPER + SHIFT + B` keybind to `~/.config/hypr/bindings.lua`
5. `hyprctl reload` + `hyprctl configerrors` check, and a warning when the keybind block is not exactly one bind

The helper and rule files are ownership-checked: a file that differs from the
shipped version, the hash recorded by this install and the known release hashes
(a local customization, or an unrelated file) is **kept** and reported instead
of being overwritten. `./install.sh install --force` (and `uninstall --force`)
is the explicit confirmation to replace/remove it; the replaced file is backed
up as `*.bak`, `*.bak.1`, ... first. Uninstall requires the matching recorded
install hash: a file is **not** deleted just because its content happens to
equal a shipped release (no state record = not enough proof), and a locally
modified file is kept and reported.

Then place the widget: `omarchy bar put meviusisback.bitwarden --section right`.

## Usage

- `SUPER + SHIFT + B` anywhere: if the app runs hidden it shows it, if visible
  it hides it, if not running it launches it.
- Click the shield in the bar: same thing.
- To close: `SUPER + SHIFT + B` again, or click outside if you have
  `special_fallthrough` enabled.

## Requirements

- Omarchy with Hyprland 0.56+ (Lua dispatcher syntax)
- Bitwarden desktop app installed (`bitwarden` from pacman, command
  `/usr/bin/bitwarden-desktop`). **Flatpak/AUR**: if you use another
  installation, change `LAUNCH` at the top of `bitwarden-dropdown` and the class
  in `hypr/bitwarden.lua` if different (check it with `hyprctl clients -j`).
- **"Close to tray" must be disabled** in Bitwarden Settings → App,
  otherwise closing the window sends it to the tray without mapping and the
  toggle cannot restore it (it exits with a non-fatal warning).
- Nerd Font for the shield icon in the bar

## Configuration

- Keybind `SUPER + SHIFT + B` (manifest default): lives in
  `~/.config/hypr/bindings.lua`, installed by `install.sh`.
- Launch command: `LAUNCH` variable at the top of `bitwarden-dropdown`
  (default `/usr/bin/bitwarden-desktop`).
- Window class: `hypr/bitwarden.lua` (default `Bitwarden`; Hyprland's
  window-rule matcher compares the class case-sensitively).

## How it works

- `hypr/bitwarden.lua` — window look only: the `Bitwarden` class is floating,
  centered and bordered. It deliberately does **not** assign a workspace, so a
  class match alone is never admitted to the dropdown.
- `bitwarden-dropdown` — toggle script: if the app runs hidden it shows it,
  if visible it hides it, if not running it launches it
  (`/usr/bin/bitwarden-desktop`, pacman). The presence read also captures the
  verified window's compositor address and pid; the script moves only that
  address to `special:bitwarden` and re-checks its identity immediately before
  showing. A different address/pid/class mid-toggle is refused (the next toggle
  takes a fresh capture), never silently substituted. It uses the Hyprland
  0.56 Lua dispatcher syntax (`hl.dsp.workspace.toggle_special`); the legacy
  `togglespecialworkspace` fails silently on this build.
- Security: the plugin **never reads** the Bitwarden vault, passwords or
  config — it asks the compositor for window state (`hyprctl`, capped output
  4 MB, deadline `timeout -k`) and compares the owning pid's
  `/proc/<pid>/exe` and `/proc/<pid>/cmdline` with Bitwarden launch shapes.
  This is a **self-declared launch identity plus a readable-exe sanity check,
  not authentication**: argv is process-controlled, the `app.asar` branch
  matches a path shape (it does not prove the file exists), and `electron`
  under a system prefix only proves the binary is some Electron. Any same-user
  process can present that identity. The check is still a useful bar-raiser
  against a class-only spoof; it is not a security boundary against a hostile
  same-UID process. The toggle runs under `env -i` with an explicit allowlist
  (converged for every invocation path, including the keybind), absolute
  binaries, `python3 -I -E -s`. `VISIBLE` is raw monitor state plus identity:
  the bar/status answer is visible only when a process-matching Bitwarden
  window is on the shown `special:bitwarden` (defends against rename-spoof and
  keeps a different window parked there from reading as Bitwarden).
  Moving/showing uses the captured window address + pid, not a class lookup.
  `flock` gives single-flight on the toggle (the keybind runs outside the QML
  process). `special:bitwarden` can also contain windows placed there by a user
  rule, so the overlay itself is **not** proof of what you are seeing; nothing
  in this plugin moves an unverified window there, and `status`/the hide path
  only claims the identity they actually re-read.

Tests (stdlib, no network, no live compositor needed — extracts the real Python
helpers from the script and drives them with JSON fixtures; a handful of tests
execute the script's status verb, which calls the stock `hyprctl`; install tests
run the real `install.sh` in a temporary HOME and therefore need the host tools
it uses at their fixed absolute paths (an Omarchy/Arch-like host):

```bash
python3 -m unittest discover -s tests -v
python3 tests/guard_sweep.py    # deletes each guard in a scratch copy, asserts its named test fails
```

Covers class matching, launch-shape identity (exact argv token, `/tmp`
exe and substring spoof rejection), charset-validation of the workspace name,
window identity capture/admission (same-class substitution, address-only
mismatch, mid-toggle change refused), identity-aware visibility parsing,
rename-spoof and hostile fixtures (garbage, oversized, unicode), plus install
ownership/preservation, state-record loss, HOME/symlink refusal and `--force`
backup behavior.

## Removal

```bash
cd ~/.config/omarchy/plugins/meviusisback.bitwarden
./install.sh uninstall
omarchy plugin disable meviusisback.bitwarden
omarchy plugin remove meviusisback.bitwarden
```

Removes the plugin-owned script and rule (only while their content still
matches the install hash recorded at install time), the hook and the keybind,
then `hyprctl reload`. A locally modified helper/rule is kept and reported; use
`./install.sh uninstall --force` to remove it (backed up first). Content that
merely equals a shipped release is not deleted without a matching state record
— run `install` once to record it, or use `--force`. Backups and the
single-instance lock in `$XDG_RUNTIME_DIR` are left behind; the lock is
deliberate — removing it while another toggle still holds it would defeat its
purpose.

## License

MIT — see [LICENSE](LICENSE).
