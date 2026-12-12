// The panels of the desktop, out of sight: loaded in KWin while the launcher has the
// screen. KWin puts them over a full screen window that loses the focus, such as a game
// under our pause menu. Transparent, and no longer above the other windows: they can be
// neither seen nor clicked. app_window.py puts them back.
function hide(w) {
    if (!w || !w.dock || w.keepBelow)       // one that goes below the windows is never over them
        return;
    w.keepBelow = true;
    w.opacity = 0;
}

(workspace.windowAdded || workspace.clientAdded).connect(hide);     // Plasma may start later, or again
(workspace.windowList ? workspace.windowList() : workspace.clientList()).forEach(hide);
