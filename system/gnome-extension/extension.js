// Hides the pointer when it is left alone and shows it when it moves.
// Enabled by FreeTVLauncher (modules/cursor.py).
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const POLL_MS = 200;

function seconds() {
    try {
        const path = GLib.build_filenamev([GLib.get_user_config_dir(), 'FreeTVLauncher', 'cursor_seconds']);
        const [, bytes] = GLib.file_get_contents(path);
        return parseInt(new TextDecoder().decode(bytes), 10) || 3;
    } catch {
        return 3;
    }
}

export default class CursorHide extends Extension {
    enable() {
        const wait = seconds() * 1000000;
        this._tracker = global.backend.get_cursor_tracker?.() ??
            Meta.CursorTracker.get_for_display(global.display);
        this._hidden = false;
        let [x, y] = global.get_pointer();
        let since = GLib.get_monotonic_time();
        this._timer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, POLL_MS, () => {
            const [nx, ny] = global.get_pointer();
            if (nx !== x || ny !== y) {
                [x, y] = [nx, ny];
                since = GLib.get_monotonic_time();
                this._set(false);
            } else if (GLib.get_monotonic_time() - since >= wait) {
                this._set(true);
            }
            return GLib.SOURCE_CONTINUE;
        });
    }

    disable() {
        GLib.source_remove(this._timer);
        this._set(false);
        this._tracker = null;
    }

    _set(hidden) {
        if (hidden === this._hidden)
            return;
        this._hidden = hidden;
        // GNOME 49 replaced the visibility switch with an inhibitor
        if (this._tracker.inhibit_cursor_visibility) {
            if (hidden)
                this._tracker.inhibit_cursor_visibility();
            else
                this._tracker.uninhibit_cursor_visibility();
        } else {
            this._tracker.set_pointer_visible(!hidden);
        }
    }
}
