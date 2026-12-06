#!/usr/bin/bash
# install.sh - install/uninstall the Bitwarden dropdown (host-side).
# Idempotent: marker-keyed blocks, never duplicated. Usage: ./install.sh [install|uninstall] [--force]
#
# Ownership discipline (verifier finding): the helper and rule files are only
# overwritten/removed when they still match what this plugin installed. A file
# whose content differs from both the shipped file and the recorded hash of the
# previous install (a local customization or an unrelated file) is KEPT and
# reported; --force is the explicit confirmation to replace/remove it, and a
# backup is written first. Uninstall removes only plugin-owned, unmodified
# files. Owned hashes live in $HOME/.local/state/meviusisback.bitwarden-dropdown/.
#
# Write discipline (review findings): refuse symlinked targets (including .bak
# destinations and, on uninstall, the config files themselves), pre-check every
# file before the first write (no partial installs), backups + atomic renames
# preserving mode/owner, exact-line marker removal (no sed regex ranges, strip
# comparison so an indented marker still matches), grep -qFx -- for whole-line
# dash-leading markers, O_NOFOLLOW appends that refuse a symlink at OPEN time
# (no check->write TOCTOU) with a byte-wise trailing-newline guard, and ABSOLUTE
# tool paths so a poisoned PATH at install time cannot hijack the operation.
set -euo pipefail

MARKER="meviusisback.bitwarden-dropdown"
# dirname-style resolution works for both ./install.sh and `bash install.sh`
# (a bare ${BASH_SOURCE[0]%/*} yields the filename itself when there is no slash).
REPO_DIR="$(cd -- "$(/usr/bin/dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
HOME_DIR="${HOME:?HOME unset}"
BIN_DST="$HOME_DIR/.local/bin/bitwarden-dropdown"
RULES_DST="$HOME_DIR/.config/hypr/bitwarden.lua"
HYPR_LUA="$HOME_DIR/.config/hypr/hyprland.lua"
BIND_LUA="$HOME_DIR/.config/hypr/bindings.lua"
STATE_DIR="$HOME_DIR/.local/state/$MARKER"
STATE_FILE="$STATE_DIR/installed-files"
# sha256 of the helper/rule files shipped by previous releases. This is the
# fallback when the state record is missing (deleted/cleared): a byte-identical
# copy of a release we shipped is still plugin-owned and may be upgraded.
# Append the new helper/rule hashes here on every release; a locally edited
# copy will not match and is kept. v1.0.1-v1.0.3 shipped the same pair; the
# two 1.0.4 snapshots (reviewed and final) are listed too.
KNOWN_HELPER_HASHES="
3652e203c65d54777ee2bf392bfdb6f6fbbbf344066229bf69ef123d09b5d6bb
84bdfca2236116329e3d19d101532fc5f1b561d1203bd765b737401895194ed7
f1c61a2523e1b18df73311420bca78d374ffc36ed1e96a7bd94e491aafffd539"
KNOWN_RULE_HASHES="
1aa5daa54c11ff0c218555a338a18c77e0d99e6eb85b48c5aca2c0f8651217be
6275456fb8587ed5afaadbe56032cc0f1ff1e7540f75689dc2587162c77e1b7d"
msg() { printf '%s\n' "$*"; }
die() { printf 'Error: %s\n' "$*" >&2; exit 1; }
FORCE=0   # set to 1 by --force; explicit confirmation to replace/remove
HELPER_KEPT=0  # set when an existing foreign helper was kept (not installed)

BIND_BEGIN="-- BEGIN $MARKER"
BIND_END="-- END $MARKER"
# Lua-escape the bind path: a quote/backslash in $HOME must not break the string.
_ESCAPED_BIN="${BIN_DST//\\/\\\\}"
_ESCAPED_BIN="${_ESCAPED_BIN//\"/\\\"}"
BIND_LINE="o.bind(\"SUPER + SHIFT + B\", \"Toggle Bitwarden\", \"${_ESCAPED_BIN} toggle\")"
# A newline in $HOME would break out of the generated Lua line: refuse it.
case "$BIN_DST" in
  *$'\n'*|*$'\r'*) die "HOME contains a newline: refusing to write the keybind" ;;
esac
HOOK_LINE="-- Added by the $MARKER script: installs the Bitwarden dropdown window rules."
HOOK_DO="do local path = (os.getenv(\"XDG_CONFIG_HOME\") or os.getenv(\"HOME\") .. \"/.config\") .. \"/hypr/bitwarden.lua\"; local file = io.open(path, \"r\"); if file then file:close(); dofile(path) end end"

# Absolute tool paths (poisoned-PATH hardening, matches the toggle script).
for _t in /usr/bin/hyprctl /usr/bin/sleep /usr/bin/python3 /usr/bin/bash \
          /usr/bin/dirname /usr/bin/install /usr/bin/cmp /usr/bin/mkdir \
          /usr/bin/grep /usr/bin/cp /usr/bin/rm /usr/bin/head \
          /usr/bin/timeout /usr/bin/sha256sum /usr/bin/mv \
          /usr/bin/rmdir; do
  [ -x "$_t" ] || die "missing trusted tool: $_t"
done
HYPRCTL=/usr/bin/hyprctl
SLEEP=/usr/bin/sleep
PYTHON3=/usr/bin/python3
TIMEOUT_BIN=/usr/bin/timeout

# Bounded, capped compositor reads for install/uninstall (a wedged or verbose
# compositor must never hang the installer or buffer unbounded output).
hypr_out() { "$TIMEOUT_BIN" -k 1 5 "$HYPRCTL" "$@" 2>/dev/null | /usr/bin/head -c 65536 || true; }

# Refuse symlinked write targets (an append/copy through a planted link lands
# elsewhere). Checks the file and its parent dir; call BEFORE any write.
refuse_link() {
  local p="$1" d
  [ ! -L "$p" ] || die "refusing to write $p: it is a symlink"
  d="$(/usr/bin/dirname -- "$p")"
  [ ! -L "$d" ] || die "refusing to write into $d: it is a symlink"
}

# Content hash of a regular file (empty stdout + nonzero when unreadable).
# sha256sum prefixes an escaped line with '\' when the path has a backslash or
# newline; strip that before splitting off the digest.
file_hash() {
  local line
  line="$(/usr/bin/sha256sum -- "$1" 2>/dev/null)" || return 1
  line="${line#\\}"
  printf '%s\n' "${line%% *}"
}

# Hash recorded for a path by a previous successful install, if any. The state
# file is a simple "hash<TAB>path" list; reading it never executes anything.
owned_hash_for() {
  local want="$1" h p
  [ -f "$STATE_FILE" ] && [ ! -L "$STATE_FILE" ] || return 0
  while IFS=$'\t' read -r h p; do
    [ -n "${p:-}" ] || continue
    if [ "$p" = "$want" ]; then
      printf '%s\n' "$h"
      return 0
    fi
  done < "$STATE_FILE"
  return 0
}

# True when an existing file is byte-identical to a file a previous release
# shipped (ownership fallback when the state record is missing).
is_known_previous_install() {
  local dest="$1" h x list
  h="$(file_hash "$dest")" || return 1
  case "$dest" in
    "$BIN_DST") list="$KNOWN_HELPER_HASHES" ;;
    "$RULES_DST") list="$KNOWN_RULE_HASHES" ;;
    *) return 1 ;;
  esac
  for x in $list; do
    [ "$h" = "$x" ] && return 0
  done
  return 1
}

# Atomically record (or refresh) the hash this plugin installed at a path.
state_set() {
  local path="$1" h tmp
  h="$(file_hash "$path")" || return 1
  /usr/bin/mkdir -p -- "$STATE_DIR"
  [ ! -L "$STATE_DIR" ] || die "refusing to use symlinked state dir: $STATE_DIR"
  [ ! -L "$STATE_FILE" ] || die "refusing to write symlinked state file: $STATE_FILE"
  tmp="$STATE_FILE.tmp.$$"
  if [ -f "$STATE_FILE" ]; then
    while IFS=$'\t' read -r oh op; do
      [ -n "${op:-}" ] || continue
      [ "$op" = "$path" ] && continue
      printf '%s\t%s\n' "$oh" "$op"
    done < "$STATE_FILE" > "$tmp"
  else
    : > "$tmp"
  fi
  printf '%s\t%s\n' "$h" "$path" >> "$tmp"
  /usr/bin/mv -f -- "$tmp" "$STATE_FILE"
}

# Forget a path after it was removed. An emptied state record/directory is
# cleaned up too, so uninstall leaves no empty bookkeeping behind.
state_drop() {
  local path="$1" tmp
  [ -f "$STATE_FILE" ] && [ ! -L "$STATE_FILE" ] || return 0
  tmp="$STATE_FILE.tmp.$$"
  while IFS=$'\t' read -r h p; do
    [ -n "${p:-}" ] || continue
    [ "$p" = "$path" ] && continue
    printf '%s\t%s\n' "$h" "$p"
  done < "$STATE_FILE" > "$tmp"
  /usr/bin/mv -f -- "$tmp" "$STATE_FILE"
  if [ ! -s "$STATE_FILE" ]; then
    /usr/bin/rm -f -- "$STATE_FILE"
    /usr/bin/rmdir -- "$STATE_DIR" 2>/dev/null || true
  fi
}

# Never clobber an older backup: .bak, then .bak.1, .bak.2, ...
backup_existing() {
  local src="$1" dest="${1}.bak" n=1
  while [ -e "$dest" ] || [ -L "$dest" ]; do
    dest="${1}.bak.$n"
    n=$((n + 1))
  done
  /usr/bin/cp -p -- "$src" "$dest" || die "cannot back up $src"
  msg "backed up $src to $dest"
}

# Install a plugin-owned file. Identical -> refresh the ownership record.
# Different but matching the PREVIOUS recorded install -> upgrade (backup first).
# Different in any other way (local edit / unrelated file) -> KEEP unless
# --force; this is the ownership check that runs before any write.
install_owned_file() {
  local src="$1" dest="$2" mode="$3" label="$4" owned cur
  if [ -e "$dest" ] || [ -L "$dest" ]; then
    [ -f "$dest" ] && [ ! -L "$dest" ] || die "refusing non-regular $label target: $dest"
    if /usr/bin/cmp -s "$src" "$dest"; then
      msg "$label already up to date: $dest"
      state_set "$dest" || die "cannot record ownership of $dest"
      return 0
    fi
    if [ "$FORCE" != "1" ]; then
      owned="$(owned_hash_for "$dest")"
      cur="$(file_hash "$dest" || true)"
      if { [ -z "$owned" ] || [ "$owned" != "$cur" ]; } && ! is_known_previous_install "$dest"; then
        msg "keeping modified or unrelated $label (not overwritten): $dest"
        msg "  re-run with --force to replace it (a backup is written first)"
        if [ "$label" = "toggle helper" ]; then HELPER_KEPT=1; fi
        return 0
      fi
    fi
    backup_existing "$dest"
  fi
  /usr/bin/install -m"$mode" -- "$src" "$dest" || die "copy to $dest failed"
  /usr/bin/cmp -s "$src" "$dest" || die "copy to $dest failed to verify"
  state_set "$dest" || die "cannot record ownership of $dest"
  msg "$label installed: $dest"
}

# Remove a plugin-owned file only when its content still matches the shipped
# file or the hash recorded for the previous install. Modified/unrelated files
# survive unless --force (backup first).
remove_owned_file() {
  local src="$1" dest="$2" label="$3" cur src_hash owned
  if [ ! -e "$dest" ] && [ ! -L "$dest" ]; then
    return 0
  fi
  if [ -L "$dest" ] || [ ! -f "$dest" ]; then
    msg "keeping non-regular $label (not removed): $dest"
    return 0
  fi
  cur="$(file_hash "$dest" || true)"
  src_hash="$(file_hash "$src" || true)"
  owned="$(owned_hash_for "$dest")"
  if [ -z "$cur" ]; then
    msg "keeping unreadable $label (not removed): $dest"
    return 0
  fi
  # OWNERSHIP + CONTENT CHECK BEFORE DELETE: only our unmodified file goes
  # (current shipped content, the hash this install recorded, or a known
  # previous release). A local edit matches none of them and is kept.
  if [ "$cur" = "$src_hash" ] || { [ -n "$owned" ] && [ "$cur" = "$owned" ]; } \
     || is_known_previous_install "$dest"; then
    /usr/bin/rm -f -- "$dest"
    state_drop "$dest"
    msg "$label removed: $dest"
  elif [ "$FORCE" = "1" ]; then
    backup_existing "$dest"
    /usr/bin/rm -f -- "$dest"
    state_drop "$dest"
    msg "$label removed (forced): $dest"
  else
    msg "keeping modified or unrelated $label (not removed): $dest"
    msg "  re-run with --force to remove it (a backup is written first)"
  fi
}

# Append fixed lines to a config. Refuses symlinks at OPEN time (O_NOFOLLOW
# makes a swapped-in symlink an open failure, not a redirected write -- this
# closes the check->write TOCTOU window, M6) and guarantees a trailing newline
# byte-wise (NUL-safe), replacing the old ensure_trailing_newline helper. Isolated
# python (-I -E -s) so no PYTHONPATH/usercustomize code can run at install time.
append_block() {
  local path="$1"; shift
  "$PYTHON3" -I -E -s - "$path" "$@" <<'PYEOF'
import os, sys
path, lines = sys.argv[1], sys.argv[2:]
try:
    fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_NOFOLLOW | os.O_CREAT, 0o644)
except OSError as e:
    print(f"Error: refusing to append to {path}: {e}", file=sys.stderr)
    raise SystemExit(1)
with os.fdopen(fd, "r+b", buffering=0) as h:
    h.seek(0, os.SEEK_END)
    end = h.tell()
    if end > 0:
        h.seek(end - 1)
        if h.read(1) != b"\n":
            h.write(b"\n")
    for l in lines:
        h.write(l.encode("utf-8", "surrogateescape") + b"\n")
PYEOF
}

do_install() {
  /usr/bin/bash -n "$REPO_DIR/bitwarden-dropdown" || die "toggle script has syntax errors"
  # Pre-check everything first: a missing config must abort BEFORE partial writes.
  for f in "$HYPR_LUA" "$BIND_LUA"; do
    [ -f "$f" ] || die "missing config (nothing written): $f"
  done
  for f in "$BIN_DST" "$RULES_DST" "$HYPR_LUA" "$BIND_LUA" "$HYPR_LUA.bak" "$BIND_LUA.bak" "$STATE_FILE"; do
    refuse_link "$f"
  done
  [ ! -L "$STATE_DIR" ] || die "refusing to use symlinked state dir: $STATE_DIR"
  /usr/bin/mkdir -p "$HOME_DIR/.local/bin" "$HOME_DIR/.config/hypr"
  # Ownership-checked writes: keep a locally modified/unrelated helper or rule
  # file unless --force confirms replacing it (a backup is written first).
  install_owned_file "$REPO_DIR/bitwarden-dropdown" "$BIN_DST" 755 "toggle helper"
  install_owned_file "$REPO_DIR/hypr/bitwarden.lua" "$RULES_DST" 644 "window rule"
  # Backups before the first append (only if no .bak exists yet); the .bak
  # destination symlink was already refused above.
  [ -e "$HYPR_LUA.bak" ] || /usr/bin/cp -p "$HYPR_LUA" "$HYPR_LUA.bak"
  [ -e "$BIND_LUA.bak" ] || /usr/bin/cp -p "$BIND_LUA" "$BIND_LUA.bak"
  # Whole-line marker match (-x): a stray mention inside a comment/string must
  # not suppress re-adding the block forever.
  if ! /usr/bin/grep -qFx -- "$HOOK_LINE" "$HYPR_LUA"; then
    append_block "$HYPR_LUA" "$HOOK_LINE" "$HOOK_DO"
    msg "hook added to hyprland.lua"
  else
    msg "hook already present"
  fi
  if ! /usr/bin/grep -qFx -- "$BIND_BEGIN" "$BIND_LUA"; then
    append_block "$BIND_LUA" "$BIND_BEGIN" "$BIND_LINE" "$BIND_END"
    msg "keybind added to bindings.lua"
  else
    msg "keybind already present"
  fi
  # Reload is best-effort: on hosts without a live Hyprland (SSH/TTY) it fails,
  # and that must NOT abort an otherwise-good install (writes already landed).
  "$TIMEOUT_BIN" -k 1 5 "$HYPRCTL" reload >/dev/null 2>&1 \
    || msg "warning: hyprctl reload failed (Hyprland unreachable?) - configs written, reload manually"
  "$SLEEP" 1
  errs="$(hypr_out configerrors)"
  [ -z "$errs" ] || msg "warning: hyprctl configerrors reports: $errs"
  # Harmless dispatcher probe: wrong form must error NOW (exit code checked),
  # right form is a no-op toggled straight back. Warning only.
  "$TIMEOUT_BIN" -k 1 5 "$HYPRCTL" dispatch 'hl.dsp.workspace.toggle_special("zzz-no-such")' >/dev/null 2>&1 \
    || msg "warning: dispatcher probe failed (Hyprland unreachable or non-Lua build?)"
  "$TIMEOUT_BIN" -k 1 5 "$HYPRCTL" dispatch 'hl.dsp.workspace.toggle_special("zzz-no-such")' >/dev/null 2>&1 \
    || msg "warning: dispatcher probe failed on toggle-back"
  # Single-occurrence assert: exactly one Bitwarden bind must exist after
  # install (a duplicate would toggle twice per keypress). hyprctl binds
  # exposes the bind description (not the exec path) under dispatcher __lua.
  binds="$(hypr_out binds | /usr/bin/grep -c 'Toggle Bitwarden' || true)"
  [ "$binds" = "1" ] || msg "warning: expected exactly 1 bitwarden keybind, found $binds"
  if [ "$HELPER_KEPT" = "1" ]; then
    msg "warning: kept your existing helper at $BIN_DST; SUPER + SHIFT + B will run that file, not the plugin's helper."
    msg "Install finished without installing the plugin helper. Re-run with --force to replace it."
  else
    msg "Installed. Press SUPER + SHIFT + B for Bitwarden."
  fi
}

do_uninstall() {
  # Refuse symlinked configs BEFORE any rewrite (an os.replace through a
  # planted symlink would replace the link and break a dotfiles setup).
  for f in "$BIN_DST" "$RULES_DST" "$HYPR_LUA" "$BIND_LUA"; do
    refuse_link "$f"
  done
  # Marker validation + config rewrite FIRST (atomic, mode-preserving), so an
  # unterminated/indented marker block aborts BEFORE we delete the binary (no
  # half-uninstalled state pointing at a missing executable).
  "$PYTHON3" -I -E -s - "$BIND_LUA" "$HYPR_LUA" <<'PYEOF'
import os, sys
bind_path, hook_path = sys.argv[1], sys.argv[2]

def _atomic_write(path, lines):
    # Preserve the original mode/owner; write via O_EXCL|O_NOFOLLOW temp + rename.
    try:
        st = os.stat(path)
        mode = st.st_mode & 0o7777
    except OSError:
        mode = 0o644
    tmp = path + ".tmp"
    try:
        os.unlink(tmp)  # stale interrupt leftover; unlink never follows links
    except OSError:
        pass
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    with os.fdopen(fd, "w", encoding="utf-8", errors="surrogateescape") as h:
        h.writelines(lines)
    os.chmod(tmp, mode)
    os.replace(tmp, path)

def rewrite(path, keep):
    try:
        with open(path, encoding="utf-8", errors="surrogateescape") as h:
            lines = h.readlines()
    except FileNotFoundError:
        return False
    kept = [ln for ln in lines if keep(ln)]
    if len(kept) == len(lines):
        return False
    _atomic_write(path, kept)
    return True

BEGIN = "-- BEGIN meviusisback.bitwarden-dropdown"
END = "-- END meviusisback.bitwarden-dropdown"

def drop_block(path):
    try:
        with open(path, encoding="utf-8", errors="surrogateescape") as h:
            lines = h.readlines()
    except FileNotFoundError:
        return False
    out, skip, changed = [], False, False
    for ln in lines:
        s = ln.strip()  # strip (not rstrip) so an indented marker still matches
        if not skip and s == BEGIN:
            skip, changed = True, True
            continue
        if skip and s == END:
            skip = False
            continue
        if not skip:
            out.append(ln)
    if skip:
        raise SystemExit(f"unterminated marker block in {path}; leaving it alone (nothing removed)")
    if not changed:
        return False
    _atomic_write(path, out)
    return True

hook_exact = {
    "-- Added by the meviusisback.bitwarden-dropdown script: installs the Bitwarden dropdown window rules.",
    "do local path = (os.getenv(\"XDG_CONFIG_HOME\") or os.getenv(\"HOME\") .. \"/.config\") .. \"/hypr/bitwarden.lua\"; local file = io.open(path, \"r\"); if file then file:close(); dofile(path) end end",
}
print("keybind block removed:", drop_block(bind_path))
print("hook lines removed:", rewrite(hook_path, lambda ln: ln.strip() not in hook_exact))
PYEOF
  # Only delete files the plugin still owns AFTER the configs validated and
  # rewrote cleanly. Modified/unrelated files are kept and reported.
  remove_owned_file "$REPO_DIR/bitwarden-dropdown" "$BIN_DST" "toggle helper"
  remove_owned_file "$REPO_DIR/hypr/bitwarden.lua" "$RULES_DST" "window rule"
  "$TIMEOUT_BIN" -k 1 5 "$HYPRCTL" reload >/dev/null 2>&1 \
    || msg "warning: hyprctl reload failed (Hyprland unreachable?) - reload manually"
  msg "Uninstalled."
}

CMD=install
for _arg in "$@"; do
  case "$_arg" in
    install|uninstall) CMD="$_arg" ;;
    --force) FORCE=1 ;;
    *) die "usage: install.sh [install|uninstall] [--force]" ;;
  esac
done

case "$CMD" in
  install) do_install ;;
  uninstall) do_uninstall ;;
  *) die "usage: install.sh [install|uninstall] [--force]" ;;
esac
