#!/usr/bin/bash
# install.sh - install/uninstall the Bitwarden dropdown (host-side).
# Idempotent: marker-keyed blocks, never duplicated. Usage: ./install.sh [install|uninstall] [--force]
#
# Ownership discipline (verifier finding): the helper and rule files are only
# overwritten/removed when they still match what this plugin installed. A file
# whose content differs from the shipped file, the recorded install hash and the
# known release hashes (a local customization or an unrelated file) is KEPT and
# reported; --force is the explicit confirmation to replace/remove it, and a
# backup is written first. Uninstall requires the hash recorded by this install:
# content alone is not ownership proof, so a file is never deleted just because
# it happens to match a shipped release. Owned hashes live in
# $HOME/.local/state/meviusisback.bitwarden-dropdown/.
#
# Write discipline (review findings): HOME must be absolute, existing and
# user-owned, and the directories under it must not be symlinks. File ownership
# is proved on an O_NOFOLLOW descriptor and the same descriptor/verified dirfd
# is used for hash, atomic write, backup (O_EXCL) and unlinkat, so a path swap
# cannot redirect the operation. State updates use a random O_EXCL|O_NOFOLLOW
# 0600 temp in a verified dir then rename. Also: refuse symlinked targets,
# pre-check every file before the first write (no partial installs), backups +
# atomic renames preserving mode/owner, exact-line marker removal (no sed regex
# ranges, strip comparison so an indented marker still matches), grep -qFx -- for
# whole-line dash-leading markers, O_NOFOLLOW appends that refuse a symlink at
# OPEN time with a byte-wise trailing-newline guard, and ABSOLUTE tool paths so
# a poisoned PATH at install time cannot hijack the operation.
set -euo pipefail

MARKER="meviusisback.bitwarden-dropdown"
msg() { printf '%s\n' "$*"; }
die() { printf 'Error: %s\n' "$*" >&2; exit 1; }
# dirname-style resolution works for both ./install.sh and `bash install.sh`
# (a bare ${BASH_SOURCE[0]%/*} yields the filename itself when there is no slash).
REPO_DIR="$(cd -- "$(/usr/bin/dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
# HOME validation (verifier finding): a relative, missing, foreign-owned or
# newline-bearing HOME would relocate every write. Canonicalise it and require
# an existing directory owned by this user before deriving any destination.
case "${HOME:-}" in
  /*) ;;
  *) die "HOME must be an absolute path (got: ${HOME:-unset})" ;;
esac
case "${HOME}" in
  *$'\n'*|*$'\r'*) die "HOME contains a newline: refusing to write the keybind" ;;
esac
HOME_DIR="$(cd -- "${HOME}" 2>/dev/null && pwd -P)" || die "HOME is not an existing directory"
[ "$(/usr/bin/stat -c %u -- "$HOME_DIR")" = "$(/usr/bin/id -u)" ] \
  || die "HOME is not owned by this user: $HOME_DIR"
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
# copy will not match and is kept. v1.0.1-v1.0.3 shipped the same pair; each
# 1.0.4 snapshot that was pushed is listed too.
KNOWN_HELPER_HASHES="
3652e203c65d54777ee2bf392bfdb6f6fbbbf344066229bf69ef123d09b5d6bb
84bdfca2236116329e3d19d101532fc5f1b561d1203bd765b737401895194ed7
f1c61a2523e1b18df73311420bca78d374ffc36ed1e96a7bd94e491aafffd539
9ba1ec3458ac5396aa8a8219849a86e9435cb7ec91f9a037b9cc56982fdc2e78
ce3f67c5af50951ba919ccf1b6eba7d3609a3cb5f16d11572d476973deb5debd
c868c150a5a70ff88a9873b6432d85abfb2ca176661a9b7b64abaea2344e9bff"
KNOWN_RULE_HASHES="
1aa5daa54c11ff0c218555a338a18c77e0d99e6eb85b48c5aca2c0f8651217be
6275456fb8587ed5afaadbe56032cc0f1ff1e7540f75689dc2587162c77e1b7d"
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
          /usr/bin/rmdir /usr/bin/stat /usr/bin/id; do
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

# Refuse a symlinked component under HOME for the directories we write into:
# checks the leaf itself (missing components are fine) so a symlinked ~/.local
# or ~/.config/hypr cannot relocate every destination.
refuse_symlink_dirs() {
  local d
  for d in "$HOME_DIR/.local" "$HOME_DIR/.local/bin" "$HOME_DIR/.local/state" \
           "$STATE_DIR" "$HOME_DIR/.config" "$HOME_DIR/.config/hypr"; do
    [ ! -L "$d" ] || die "refusing symlinked directory: $d"
  done
}

# MANAGED_PY: one file object per ownership decision. Hashes and writes go
# through O_NOFOLLOW descriptors, state updates use an O_EXCL temp in a verified
# directory, backups use O_EXCL, and delete is unlinkat on a verified parent
# dirfd after an inode check. argv: action src dest mode label force state_dir
# state_file known_hashes. Exit: 0 done, 10 kept modified/unrelated,
# 11 kept non-regular, 1 unsafe/error.
read -r -d '' MANAGED_PY <<'PYEOF' || true
import hashlib, os, stat, sys

action, src, dest, mode_s, label, force_s, state_dir, state_file, known_s = sys.argv[1:10]
mode = int(mode_s, 8)
force = force_s == "1"
known = set(x for x in known_s.split() if x)
uid = os.geteuid()
state_name = os.path.basename(state_file)

def uerr(msg):
    print(msg, file=sys.stderr)
    raise SystemExit(1)

def split(path):
    d, n = os.path.split(path)
    return d or ".", n

def open_dir(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as e:
        uerr("refusing directory %s: %s" % (path, e))
    st = os.fstat(fd)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != uid:
        os.close(fd)
        uerr("refusing unsafe directory: %s" % path)
    return fd

def open_regular(name, dfd):
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=dfd)
    except FileNotFoundError:
        return None
    except OSError as e:
        uerr("refusing non-regular target %s: %s" % (name, e))
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_uid != uid:
        os.close(fd)
        uerr("refusing non-regular or foreign target: %s" % name)
    return fd, st

def hash_fd(fd):
    h = hashlib.sha256()
    os.lseek(fd, 0, os.SEEK_SET)
    while True:
        b = os.read(fd, 65536)
        if not b:
            break
        h.update(b)
    os.lseek(fd, 0, os.SEEK_SET)
    return h.hexdigest()

def write_all(fd, data):
    off = 0
    while off < len(data):
        off += os.write(fd, data[off:])

def ensure_state_dir():
    if os.path.lexists(state_dir):
        st = os.lstat(state_dir)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode) or st.st_uid != uid:
            uerr("refusing unsafe state dir: %s" % state_dir)
        if st.st_mode & 0o077:
            os.chmod(state_dir, 0o700)
    else:
        os.makedirs(state_dir, mode=0o700, exist_ok=True)
    return open_dir(state_dir)

def read_state():
    if not os.path.lexists(state_dir):
        return []
    dfd = open_dir(state_dir)
    try:
        o = open_regular(state_name, dfd)
        if o is None:
            return []
        fd, _ = o
        try:
            data = b""
            os.lseek(fd, 0, os.SEEK_SET)
            while True:
                b = os.read(fd, 65536)
                if not b:
                    break
                data += b
        finally:
            os.close(fd)
    finally:
        os.close(dfd)
    entries = []
    for line in data.decode("utf-8", "surrogateescape").splitlines():
        h, sep, p = line.partition("\t")
        if sep and p:
            entries.append((h, p))
    return entries

def save_state(entries):
    if entries:
        dfd = ensure_state_dir()
        tmp = ".installed-files.tmp.%d.%s" % (os.getpid(), os.urandom(8).hex())
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                         0o600, dir_fd=dfd)
            try:
                payload = "".join("%s\t%s\n" % (h, p) for h, p in entries)
                write_all(fd, payload.encode("utf-8", "surrogateescape"))
                os.fsync(fd)
            finally:
                os.close(fd)
            os.replace(tmp, state_name, src_dir_fd=dfd, dst_dir_fd=dfd)
        finally:
            os.close(dfd)
        return
    if not os.path.lexists(state_dir):
        return
    dfd = open_dir(state_dir)
    try:
        try:
            os.unlink(state_name, dir_fd=dfd)
        except FileNotFoundError:
            pass
    finally:
        os.close(dfd)
    try:
        os.rmdir(state_dir)
    except OSError:
        pass

def record_hash(h):
    entries = [(eh, ep) for eh, ep in read_state() if ep != dest]
    entries.append((h, dest))
    save_state(entries)

def drop_record():
    save_state([(eh, ep) for eh, ep in read_state() if ep != dest])

def backup(dfd, dname, srcfd, st):
    n = 0
    while True:
        bname = dname + (".bak" if n == 0 else ".bak.%d" % n)
        try:
            out = os.open(bname, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                          0o600, dir_fd=dfd)
            break
        except FileExistsError:
            n += 1
    try:
        os.fchmod(out, st.st_mode & 0o7777)
        os.lseek(srcfd, 0, os.SEEK_SET)
        while True:
            b = os.read(srcfd, 65536)
            if not b:
                break
            write_all(out, b)
        os.fsync(out)
    finally:
        os.close(out)
    print("backed up %s to %s" % (dest, os.path.join(os.path.dirname(dest), bname)))

def write_new(srcfd, dfd, dname):
    tmp = ".bitwarden-dropdown.tmp.%d.%s" % (os.getpid(), os.urandom(8).hex())
    os.lseek(srcfd, 0, os.SEEK_SET)
    out = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                  mode, dir_fd=dfd)
    try:
        while True:
            b = os.read(srcfd, 65536)
            if not b:
                break
            write_all(out, b)
        os.fchmod(out, mode)
        os.fsync(out)
    finally:
        os.close(out)
    os.replace(tmp, dname, src_dir_fd=dfd, dst_dir_fd=dfd)

def unlink_same(dfd, dname, st):
    now = os.stat(dname, dir_fd=dfd, follow_symlinks=False)
    if now.st_dev != st.st_dev or now.st_ino != st.st_ino:
        uerr("target changed during ownership check: %s" % dest)
    os.unlink(dname, dir_fd=dfd)

if action == "install":
    # Validate/create the ownership record before touching the target, so a
    # symlinked/unsafe state dir fails closed instead of after a partial write.
    _sdfd = ensure_state_dir()
    os.close(_sdfd)
    ddir, dname = split(dest)
    try:
        sfd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as e:
        uerr("refusing source %s: %s" % (src, e))
    try:
        if not stat.S_ISREG(os.fstat(sfd).st_mode):
            uerr("refusing non-regular source: %s" % src)
        src_hash = hash_fd(sfd)
        dfd = open_dir(ddir)
        try:
            o = open_regular(dname, dfd)
            if o is None:
                write_new(sfd, dfd, dname)
                record_hash(src_hash)
                print("%s installed: %s" % (label, dest))
                raise SystemExit(0)
            fd, st = o
            try:
                cur = hash_fd(fd)
                if cur == src_hash:
                    record_hash(src_hash)
                    print("%s already up to date: %s" % (label, dest))
                    raise SystemExit(0)
                owned = dict((p, h) for h, p in read_state()).get(dest)
                if not force and not (owned == cur or cur in known):
                    print("keeping modified or unrelated %s (not overwritten): %s"
                          % (label, dest))
                    print("  re-run with --force to replace it (a backup is written first)")
                    raise SystemExit(10)
                backup(dfd, dname, fd, st)
            finally:
                os.close(fd)
            write_new(sfd, dfd, dname)
            record_hash(src_hash)
            print("%s installed: %s" % (label, dest))
        finally:
            os.close(dfd)
    finally:
        os.close(sfd)
elif action == "remove":
    ddir, dname = split(dest)
    try:
        st_l = os.lstat(dest)
    except FileNotFoundError:
        raise SystemExit(0)
    if not stat.S_ISREG(st_l.st_mode):
        print("keeping non-regular %s (not removed): %s" % (label, dest))
        raise SystemExit(11)
    dfd = open_dir(ddir)
    try:
        o = open_regular(dname, dfd)
        if o is None:
            raise SystemExit(0)
        fd, st = o
        try:
            cur = hash_fd(fd)
            owned = dict((p, h) for h, p in read_state()).get(dest)
            if owned is not None and owned == cur:
                unlink_same(dfd, dname, st)
                drop_record()
                print("%s removed: %s" % (label, dest))
                raise SystemExit(0)
            if force:
                backup(dfd, dname, fd, st)
                unlink_same(dfd, dname, st)
                drop_record()
                print("%s removed (forced): %s" % (label, dest))
                raise SystemExit(0)
            print("keeping modified or unrelated %s (not removed): %s" % (label, dest))
            print("  re-run with --force to remove it (a backup is written first)")
            raise SystemExit(10)
        finally:
            os.close(fd)
    finally:
        os.close(dfd)
else:
    uerr("unknown managed action: %s" % action)
PYEOF

# Install/remove a plugin-owned file through the fd-based helper above. Kept
# files (exit 10/11) are reported by the helper; the caller only records the
# keybind consequence for a kept helper.
managed_file() {
  local action="$1" src="$2" dest="$3" mode="$4" label="$5" known="" rc=0
  case "$dest" in
    "$BIN_DST") known="$KNOWN_HELPER_HASHES" ;;
    "$RULES_DST") known="$KNOWN_RULE_HASHES" ;;
  esac
  "$PYTHON3" -I -E -s -c "$MANAGED_PY" "$action" "$src" "$dest" "$mode" \
    "$label" "$FORCE" "$STATE_DIR" "$STATE_FILE" "$known" || rc=$?
  case "$rc" in
    0) ;;
    10|11) if [ "$label" = "toggle helper" ]; then HELPER_KEPT=1; fi ;;
    *) die "managed $action failed for $dest (exit $rc)" ;;
  esac
}

install_owned_file() { managed_file install "$1" "$2" "$3" "$4"; }
remove_owned_file() { managed_file remove "$1" "$2" 644 "$3"; }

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
  refuse_symlink_dirs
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
  refuse_symlink_dirs
  for f in "$BIN_DST" "$RULES_DST" "$HYPR_LUA" "$BIND_LUA" "$STATE_FILE"; do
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
