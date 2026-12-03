import Clutter from 'gi://Clutter';
import Shell from 'gi://Shell';
import St from 'gi://St';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

function applicationCount(count) {
    const tail = count % 100;
    const last = count % 10;
    const noun = tail >= 11 && tail <= 14
        ? 'приложений'
        : last === 1 ? 'приложение'
            : last >= 2 && last <= 4 ? 'приложения' : 'приложений';
    return `${count} ${noun}`;
}

// Dock buttons always launch existing apps. Optional apps only appear when
// actually installed; there are no placeholders or inert icons.
export class LocalzetDock {
    constructor(settings) {
        this._appSystem = Shell.AppSystem.get_default();
        this._settings = settings;
        this._pinnedAppsChanged = settings?.connect(
            'changed::pinned-apps', () => this._rebuild()) || 0;
        this._layoutChanged = settings?.connect(
            'changed::desktop-layout', () => this._rebuild()) || 0;
        this._layout = null;
        this._appStateSignals = [];
        this._appWindowSignals = [];
        this._actor = new St.BoxLayout({
            style_class: 'localzet-dock',
            vertical: false,
            reactive: true,
            track_hover: true,
        });
        const backgroundMode = Shell.BlurMode?.BACKGROUND;
        if (typeof Shell.BlurEffect === 'function' && backgroundMode !== undefined) {
            try {
                this._actor.add_effect_with_name('localzet-dock-blur', new Shell.BlurEffect({
                    mode: backgroundMode,
                    radius: 18,
                }));
            } catch (error) {
                console.warn('Localzet Dock: background blur unavailable: ' + error);
            }
        }

        this._monitorsChanged = Main.layoutManager.connect(
            'monitors-changed', () => this._rebuild());
        this._appsChanged = this._appSystem.connect(
            'installed-changed', () => this._rebuild());
        this._appSystemStateChanged = this._appSystem.connect(
            'app-state-changed', () => {
                if (this._layout === 'windows')
                    this._rebuild();
            });
        this._overviewShowing = Main.overview.connect(
            'showing', () => this._actor?.hide());
        this._overviewHidden = Main.overview.connect(
            'hidden', () => this._actor?.show());

        Main.layoutManager.addChrome(this._actor, {
            affectsStruts: false,
            trackFullscreen: true,
        });
        this._rebuild();
        if (Main.overview.visible)
            this._actor.hide();
    }

    _addButton(icon, callback, title, app = null) {
        const content = new St.BoxLayout({
            style_class: 'localzet-dock-content',
            vertical: true,
            x_align: Clutter.ActorAlign.CENTER,
        });
        content.add_child(icon);
        const indicator = new St.Widget({
            style_class: 'localzet-dock-indicator',
            visible: false,
            x_align: Clutter.ActorAlign.CENTER,
        });
        content.add_child(indicator);
        const button = new St.Button({
            style_class: 'localzet-dock-button',
            can_focus: true,
            reactive: true,
            track_hover: true,
            child: content,
        });
        button.accessible_name = title;
        button.connect('clicked', () => {
            try {
                callback();
            } catch (error) {
                console.error('Localzet Dock: ' + title + ': ' + error);
            }
        });
        if (app) {
            const updateState = () => {
                const running = app.state === Shell.AppState.RUNNING;
                indicator.visible = running;
                let windowCount = 0;
                if (running && this._layout === 'windows') {
                    try {
                        windowCount = app.get_windows().length;
                    } catch (_error) {
                        windowCount = 0;
                    }
                }
                button.accessible_name = running && windowCount > 0
                    ? `${title}, запущено, окон: ${windowCount}`
                    : running ? `${title}, запущено` : title;
            };
            this._appStateSignals.push([app, app.connect('notify::state', updateState)]);
            if (this._layout === 'windows') {
                this._appWindowSignals.push([
                    app,
                    app.connect('windows-changed', () => this._rebuild()),
                ]);
            }
            updateState();
        }
        this._actor.add_child(button);
    }

    _rebuild() {
        if (!this._actor)
            return;
        const selectedLayout = this._settings?.get_string('desktop-layout') || 'localzet';
        const layouts = ['localzet', 'windows', 'macos'];
        const layout = layouts.includes(selectedLayout) ? selectedLayout : 'localzet';
        if (this._layout !== layout) {
            if (this._layout)
                this._actor.remove_style_class_name(`localzet-dock-${this._layout}`);
            this._actor.add_style_class_name(`localzet-dock-${layout}`);
            this._layout = layout;
        }
        this._clearAppStateSignals();
        this._actor.destroy_all_children();
        const iconSize = layout === 'macos' ? 44 : layout === 'windows' ? 36 : 38;
        this._addButton(new St.Icon({
            icon_name: 'view-app-grid-symbolic', icon_size: iconSize,
        }), () => Main.overview.show(), 'Приложения');

        const installed = new Set();
        const apps = [];
        const pinned = this._settings?.get_strv('pinned-apps') || [];
        for (const id of pinned) {
            const app = this._appSystem.lookup_app(id);
            if (!this._isVisibleInstalledApp(app) || installed.has(app.get_id()))
                continue;
            installed.add(app.get_id());
            apps.push(app);
        }
        if (layout === 'windows') {
            let runningApps = [];
            try {
                runningApps = this._appSystem.get_running();
            } catch (error) {
                console.warn('Localzet Dock: running applications unavailable: ' + error);
            }
            for (const app of runningApps) {
                if (!this._isVisibleInstalledApp(app) || installed.has(app.get_id()))
                    continue;
                installed.add(app.get_id());
                apps.push(app);
            }
        }
        const monitor = Main.layoutManager.primaryMonitor;
        const horizontalMargin = Math.min(
            layout === 'windows' ? 24 : 12,
            Math.floor(Math.max(0, (monitor?.width || 800) - 1) / 2),
        );
        const availableWidth = Math.max(
            1, (monitor?.width || 800) - horizontalMargin * 2,
        );
        const slotWidth = layout === 'macos' ? 60 : 52;
        const appSlots = Math.max(
            1, Math.floor((availableWidth - 18) / slotWidth) - 1,
        );
        const hasOverflow = apps.length > appSlots;
        const visibleAppCount = hasOverflow
            ? Math.max(0, appSlots - 1)
            : Math.min(apps.length, appSlots);
        for (const app of apps.slice(0, visibleAppCount)) {
            this._addButton(app.create_icon_texture(iconSize),
                () => this._activateApp(app), app.get_name(), app);
        }
        if (hasOverflow) {
            const hiddenCount = apps.length - visibleAppCount;
            const label = new St.Label({
                text: `+${hiddenCount}`,
                style_class: 'localzet-dock-overflow-label',
                y_align: Clutter.ActorAlign.CENTER,
            });
            this._addButton(
                label,
                () => Main.overview.show(),
                `Ещё ${applicationCount(hiddenCount)}, открыть обзор GNOME`,
            );
        }
        this._place();
    }

    _activateApp(app) {
        if (this._layout === 'windows') {
            let windows = [];
            try {
                windows = [...app.get_windows()].sort(
                    (left, right) => left.get_stable_sequence()
                        - right.get_stable_sequence(),
                );
            } catch (_error) {
                // Fall back to the app's normal activation path.
            }
            const focusedWindow = global.display.focus_window;
            const focusedIndex = windows.indexOf(focusedWindow);
            if (focusedIndex >= 0 && windows.length > 1) {
                windows[(focusedIndex + 1) % windows.length]
                    .activate(global.get_current_time());
                return;
            }
        }
        app.activate();
    }

    _isVisibleInstalledApp(app) {
        try {
            const appInfo = app?.get_app_info();
            return !!appInfo && appInfo.should_show();
        } catch (_error) {
            return false;
        }
    }

    _place() {
        if (!this._actor)
            return;
        const monitor = Main.layoutManager.primaryMonitor;
        if (!monitor)
            return;
        const [, preferredWidth] = this._actor.get_preferred_width(-1);
        const horizontalMargin = Math.min(
            this._layout === 'windows' ? 24 : 12,
            Math.floor(Math.max(0, monitor.width - 1) / 2),
        );
        const width = Math.min(
            monitor.width - horizontalMargin * 2,
            Math.max(90, Math.ceil(preferredWidth)),
        );
        const geometry = {
            localzet: {height: 64, bottom: 24},
            windows: {height: 60, bottom: 12},
            macos: {height: 78, bottom: 10},
        }[this._layout || 'localzet'];
        const height = geometry.height;
        const x = this._layout === 'windows'
            ? monitor.x + horizontalMargin
            : monitor.x + Math.round((monitor.width - width) / 2);
        this._actor.set_size(width, height);
        this._actor.set_position(
            x,
            monitor.y + monitor.height - height - geometry.bottom,
        );
    }

    destroy() {
        this._clearAppStateSignals();
        if (this._monitorsChanged) {
            Main.layoutManager.disconnect(this._monitorsChanged);
            this._monitorsChanged = 0;
        }
        if (this._appsChanged) {
            this._appSystem.disconnect(this._appsChanged);
            this._appsChanged = 0;
        }
        if (this._appSystemStateChanged) {
            this._appSystem.disconnect(this._appSystemStateChanged);
            this._appSystemStateChanged = 0;
        }
        if (this._pinnedAppsChanged) {
            this._settings.disconnect(this._pinnedAppsChanged);
            this._pinnedAppsChanged = 0;
        }
        if (this._layoutChanged) {
            this._settings.disconnect(this._layoutChanged);
            this._layoutChanged = 0;
        }
        if (this._overviewShowing) {
            Main.overview.disconnect(this._overviewShowing);
            this._overviewShowing = 0;
        }
        if (this._overviewHidden) {
            Main.overview.disconnect(this._overviewHidden);
            this._overviewHidden = 0;
        }
        this._actor?.destroy();
        this._actor = null;
        this._settings = null;
    }

    _clearAppStateSignals() {
        for (const [app, signal] of this._appStateSignals) {
            app.disconnect(signal);
        }
        this._appStateSignals = [];
        for (const [app, signal] of this._appWindowSignals) {
            app.disconnect(signal);
        }
        this._appWindowSignals = [];
    }
}
