-- BEGIN meviusisback.bitwarden-dropdown (generated; do not edit)
-- Bitwarden as a dropdown overlay on its own special workspace.
-- This rule deliberately does NOT assign a workspace: a class match alone must
-- never admit a window to the dropdown. The toggle script verifies the process,
-- captures that window's compositor address in the same read, and moves only
-- that address to special:bitwarden before showing it. A different window with
-- the same class is never routed or shown by this plugin.
-- The rule still gives the verified app its dropdown look at first map: float +
-- centering + border. The SIZE is deliberately NOT forced -- Bitwarden
-- (Electron) sizes/reflows its own window, and forcing a fixed box (e.g.
-- 70%x50%) clipped the app's content at the bottom. The toggle script only
-- moves/shows/hides the captured window; it never resizes.
-- NOTE: move={"center","36"}'s y is effectively inert here (the window lands
-- vertically centered); kept for parity with the ente-auth template.
o.window("Bitwarden", {
  float = true,
  move = { "center", "36" },
  animation = "slide top",
  border_size = 3,
  rounding = 8,
})
-- END meviusisback.bitwarden-dropdown
