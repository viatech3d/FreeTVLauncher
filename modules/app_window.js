// Loaded in KWin while an app opened from the launcher is running.
const seen = new Set();

function fill(window) {
    if (!window || !window.managed || !window.normalWindow || window.transient || seen.has(window))
        return;
    seen.add(window);
    if (window.caption === "FreeTVLauncher")
        return;
    // some apps restore their own size right after opening: insist a few times
    let tries = 5;
    window.fullScreenChanged.connect(function () {
        if (!window.fullScreen && tries-- > 0)
            window.fullScreen = true;
    });
    window.fullScreen = true;
}

(workspace.windowAdded || workspace.clientAdded).connect(fill);
// apps already running only show their window again
(workspace.windowActivated || workspace.clientActivated).connect(fill);
