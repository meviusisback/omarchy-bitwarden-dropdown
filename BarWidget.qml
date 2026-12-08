import QtQuick
import Quickshell
import Quickshell.Io
import qs.Commons
import qs.Commons as Commons
import qs.Ui
import "ActiveMark.js" as ActiveMark

// Bar widget for the Bitwarden dropdown. Single shield button: click toggles
// the real Bitwarden app on special:bitwarden; the icon tracks visibility
// polled every 2s. No secrets ever reach this process: the poll prints
// VISIBLE=[01] and the toggle takes no input. The Bitwarden app owns the
// login and the vault -- this widget never touches credential files.
Panel {
  id: root

  moduleName: "meviusisback.bitwarden"
  ipcTarget: "meviusisback.bitwarden"
  manageIpc: false

  implicitWidth: button.implicitWidth
  implicitHeight: button.implicitHeight

  readonly property color foreground: bar ? bar.foreground : Commons.Color.foreground
  readonly property color accent: Commons.Color.accent

  // The slot draws with the bar's own ink, never the theme text: the inherited
  // Ui/WidgetButton.qml:12 default binds foreground to bar.barForeground, the one
  // bar colour adapted to what the bar is drawn over (Ui/PluginBarApi.qml:15).
  // This file only owns the shown mark.
  readonly property color barInk: bar ? bar.barForeground : Commons.Color.foreground

  // What the slot is drawn on, as far as the facade can tell. Two cases hide
  // here and they are not one. A CLEAR bar is detectable — the shell sets
  // transparent for background "none" (plugins/bar/Bar.qml:841), or a fill is
  // configured below full alpha — and leaves no nameable surface, so the mark
  // keeps the ink. A GLASSY bar is not detectable at all: Bar.qml:845 keeps it a
  // separate flag and :126/:2172 paint it at min(alpha, 0.35) while the facade
  // still reports the theme's opaque background, so the tint is computed against
  // a colour the bar never paints. That is the residue, not a solved case.
  readonly property color barSurface:
    bar && !bar.transparent && bar.background.a >= 0.99 ? bar.background : "transparent"

  // Shown mark: the accent's hue, walked toward the bar ink until it holds its
  // floor on the surface it lands on. The accent alone is chosen against the
  // theme background, so on a clear or pale bar it can vanish (Frost #9bb0c2
  // over #8a9bab is 1.28:1). See ActiveMark.js.
  readonly property color activeInk: ActiveMark.derive(root.accent, root.barInk, root.barSurface)

  readonly property string fontFamily: bar ? bar.fontFamily : Style.font.family

  property bool appVisible: false
  property bool busy: false

  function scriptPath() {
    // bitwarden-dropdown ships next to this file inside the plugin folder.
    // plugin dir comes from `omarchy plugin add` (fixed path, no spaces).
    // decodeURIComponent handles a path containing space/#/% (Qt.resolvedUrl
    // percent-encodes); stripping file:// alone would produce a wrong path.
    return decodeURIComponent(Qt.resolvedUrl("bitwarden-dropdown").toString()).replace(/^file:\/\//, "")
  }

  // Every automatic process starts with a CLEARED environment plus an explicit
  // allowlist. DISPLAY is load-bearing: Bitwarden is Electron, and under
  // env -i without XDG_SESSION_TYPE it resolves X11 first -- no DISPLAY means
  // "Missing X server" and the app exits before mapping any window (verified
  // on host). LANG/LC_ALL keep the app in the user's locale (env -i drops it).
  // Residual: allowlisted values are visible in /proc cmdline to local users;
  // the socket dir itself (0700) remains the real boundary, and no secrets
  // pass here.
  readonly property var cliEnvPassthrough: [
    "XDG_RUNTIME_DIR", "HYPRLAND_INSTANCE_SIGNATURE", "WAYLAND_DISPLAY",
    "DBUS_SESSION_BUS_ADDRESS", "DISPLAY", "LANG", "LC_ALL"
  ]

  function cliArgv(args) {
    const argv = ["/usr/bin/env", "-i", "HOME=" + (Quickshell.env("HOME") || "")]
    for (const name of root.cliEnvPassthrough) {
      const value = Quickshell.env(name) || ""
      if (value !== "") argv.push(name + "=" + value)
    }
    return argv.concat([root.scriptPath()], args)
  }

  // Single-flight poll: skip the tick while the previous poll is alive or a
  // toggle is running. The status verb answers in well under the 2s interval.
  function refresh() {
    if (statusProc.running || busy) return
    statusProc.running = true
  }

  function runToggle() {
    if (busy) return
    busy = true
    pollTimer.running = false
    actionProc.command = root.cliArgv(["toggle"])
    actionProc.running = true
  }

  Process {
    id: statusProc
    command: root.cliArgv(["status"])
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        // Strict shape only: anything else fails closed to inactive, and the
        // raw output is never logged or rendered anywhere. Cap the read before
        // comparing (defence-in-depth: the script prints one line by design,
        // but an unexpected child must never grow an unbounded buffer).
        const line = (text || "").trim().slice(0, 64)
        root.appVisible = (line === "VISIBLE=1")
      }
    }
    stderr: StdioCollector {
    }
    // Recovery if the poll itself fails to spawn or exit: never wedge the icon.
    // Success keeps the parsed value; only a real failure clears to inactive.
    onExited: function(exitCode) {
      if (exitCode !== 0) root.appVisible = false
    }
  }

  Process {
    id: actionProc
    stdout: StdioCollector {
      waitForEnd: true
      onStreamFinished: {
        root.busy = false
        pollTimer.running = true
        root.refresh()
      }
    }
    stderr: StdioCollector {
    }
    // stdout always closes at process end, but a failed spawn might not: the
    // exit signal is the authoritative busy-clear.
    onExited: {
      root.busy = false
      pollTimer.running = true
      root.refresh()
    }
  }

  // Watchdog: worst LEGITIMATE toggle under a DEGRADED compositor is ~182s.
  // Each hypr_cap 1 (timeout -k 1 1) bounds a child at ~2s (SIGTERM at 1s +
  // SIGKILL after 1s for a TERM-ignoring hyprctl), so the Electron launch
  // wait alone is ~60 x 2.5 = 150s, plus pre/post-loop work + show retries +
  // geometry (~32s). Measured healthy runtime is ~30s cold, <1s hide/show.
  // Past 200s the action is treated as stuck: terminate it and recover instead
  // of leaving the button disabled with polling suspended. (The blind window
  // only reaches 200s if the compositor is genuinely wedged.)
  Timer {
    id: toggleWatchdog
    interval: 200000
    repeat: false
    running: root.busy
    onTriggered: {
      actionProc.running = false
      root.busy = false
      pollTimer.running = true
      root.refresh()
    }
  }

  Timer {
    id: pollTimer
    interval: 2000
    repeat: true
    running: true
    triggeredOnStart: true
    onTriggered: root.refresh()
  }

  IpcHandler {
    target: "meviusisback.bitwarden"
    function toggle(): void { root.runToggle() }
    function status(): void { root.refresh() }
  }

  BarIconButton {
    id: button
    anchors.fill: parent
    bar: root.bar
    enabled: !root.busy
    text: "\uf132"
    tooltipText: root.appVisible
      ? "Bitwarden: shown (SUPER + SHIFT + B to hide)"
      : "Bitwarden: hidden (SUPER + SHIFT + B to show)"
    active: root.appVisible
    useActiveColor: true
    activeColor: root.activeInk

    onPressed: function(buttonCode) {
      if (buttonCode === Qt.LeftButton) root.runToggle()
    }
  }

  // The bar's own open-panel mark (plugins/bar/Bar.qml:3344-3371): a rounded
  // dash on the slot's inner edge, the vocabulary the bar already uses for a
  // module whose panel is up. Same geometry, drawn in the derived mark colour -
  // and it is a shape, so "shown" still reads where the tint has to fall back
  // to the bar ink.
  Rectangle {
    id: openMark

    readonly property int inset: Style.space(2)

    visible: opacity > 0
    opacity: root.appVisible ? 0.9 : 0
    color: root.activeInk
    radius: Math.min(width, height) / 2
    width: root.bar && root.bar.vertical
      ? Style.space(2)
      : Math.max(Style.space(10), Math.round(root.width * 0.55))
    height: root.bar && root.bar.vertical
      ? Math.max(Style.space(10), Math.round(root.height * 0.55))
      : Style.space(2)
    x: root.bar && root.bar.vertical
      ? (root.bar.position === "left" ? parent.width - width - inset : inset)
      : Math.floor((parent.width - width) / 2)
    y: root.bar && root.bar.vertical
      ? Math.floor((parent.height - height) / 2)
      : (root.bar && root.bar.position === "top" ? parent.height - height - inset : inset)
    z: 50

    Behavior on opacity {
      NumberAnimation { duration: Style.duration(120) }
    }
  }

  Component.onCompleted: root.refresh()
  Component.onDestruction: {
    statusProc.running = false
    actionProc.running = false
  }
}
