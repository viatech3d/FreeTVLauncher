// A password dialog stays in front: the launcher and apps in full screen would
// cover it, so while it is open the focus they take goes back to the dialog.
// The window in full screen behind it is kept over the panels meanwhile: once it
// loses the focus they would show, and could be clicked.
const PROMPT = /polkit|askpass|pinentry|gcr-prompter|kdesu|lxqt-sudo/i;
let covering = null;            // {window, keepAbove: as it was}

function windows() {
    return workspace.windowList ? workspace.windowList() : workspace.clientList();
}

function isPrompt(w) {
    return !!w && (PROMPT.test(String(w.resourceClass)) || PROMPT.test(String(w.desktopFileName)));
}

function focus(w) {
    w.minimized = false;
    if (workspace.activeWindow !== undefined)
        workspace.activeWindow = w;
    else
        workspace.activeClient = w;
}

function cover() {
    if (covering)
        return;
    const stack = workspace.stackingOrder || windows();     // bottom to top
    for (let i = stack.length - 1; i >= 0; i--) {
        const w = stack[i];
        if (w.fullScreen && w.normalWindow && !w.minimized && !isPrompt(w)) {
            covering = {window: w, keepAbove: w.keepAbove};
            w.keepAbove = true;
            return;
        }
    }
}

function added(w) {
    if (isPrompt(w)) {
        cover();
        w.keepAbove = true;
        focus(w);
    }
}

function removed(w) {
    if (!covering)
        return;
    if (covering.window === w) {
        covering = null;
    } else if (isPrompt(w) && !windows().some(other => other !== w && isPrompt(other))) {
        covering.window.keepAbove = covering.keepAbove;
        covering = null;
    }
}

function activated(w) {
    if (!w || isPrompt(w) || !(w.fullScreen || w.caption === "FreeTVLauncher"))
        return;
    const prompt = windows().find(isPrompt);
    if (prompt)
        focus(prompt);
}

(workspace.windowAdded || workspace.clientAdded).connect(added);
(workspace.windowRemoved || workspace.clientRemoved).connect(removed);
(workspace.windowActivated || workspace.clientActivated).connect(activated);
windows().forEach(added);
