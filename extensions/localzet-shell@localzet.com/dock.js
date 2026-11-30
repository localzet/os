import Shell from 'gi://Shell';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import St from 'gi://St';
import Clutter from 'gi://Clutter';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {AuroraLauncher} from './launcher.js';
import {hasStageAllocation, wallpaperGlassUnavailableReason, wallpaperPath} from './wallpaper-glass.js';

export class LocalzetDock {
    constructor(path) {
        this._path = path;
        this._settings = new Gio.Settings({schema_id: 'org.gnome.desktop.a11y.interface'});
        this._favorites = new Gio.Settings({schema_id: 'org.gnome.shell'});
        this._background = new Gio.Settings({schema_id: 'org.gnome.desktop.background'});
        this._interface = new Gio.Settings({schema_id: 'org.gnome.desktop.interface'});
        this._materialPath = wallpaperPath();
        this._materialActive = false;
        this._lastMaterialReason = null;
        this._glassEffect = null;
        this._materialIdle = 0;
        this._materialRefreshPending = false;
        this._anchorGeometrySource = 0;
        this._appSystem = Shell.AppSystem.get_default();
        this._tracker = Shell.WindowTracker.get_default();
        this._rows = new Map();
        this._idle = 0;
        this._actor = new St.BoxLayout({
            style_class: 'localzet-dock', reactive: true, track_hover: true,
        });
        this._actorDestroyed = false;
        this._destroyed = false;
        this._actorDestroyId = this._actor.connect('destroy', () => {
            this._actorDestroyed = true;
            this._actor = null;
            this._glassEffect = null;
            this._materialActive = false;
            this._materialRefreshPending = false;
        });
        this._anchor = new St.Button({
            style_class: 'localzet-dock-button localzet-dock-launcher', can_focus: true, reactive: true,
            track_hover: true, accessible_name: 'Приложения',
        });
        this._anchor.set_child(this._launcherIcon());
        this._anchorGeometryId = this._anchor.connect('notify::allocation', () => this._logAnchorBounds());
        this._actor.add_child(this._anchor);
        this._divider = new St.Widget({style_class: 'localzet-dock-divider', y_align: Clutter.ActorAlign.CENTER});
        this._actor.add_child(this._divider);
        // Anchor the popup to the whole centered dock, not its first button.
        this._launcher = new AuroraLauncher(this._actor);
        this._anchor.connect('clicked', () => this._launcher.toggle());
        this._scroll = new St.ScrollView({style_class: 'localzet-dock-scroll',
            overlay_scrollbars: true, x_expand: true});
        this._apps = new St.BoxLayout({style_class: 'localzet-dock-apps'});
        this._scroll.set_child(this._apps);
        this._scroll.set_policy(St.PolicyType.AUTOMATIC, St.PolicyType.NEVER);
        this._actor.add_child(this._scroll);
        this._trash = new St.Button({
            child: new St.Icon({icon_name: 'user-trash', icon_size: 28}),
            style_class: 'localzet-dock-button localzet-dock-trash',
            accessible_name: 'Корзина', can_focus: true, reactive: true, track_hover: true,
        });
        this._trash.connect('clicked', () => {
            try {
                const context = global.create_app_launch_context(0, -1);
                const app = this._appSystem.lookup_app('org.gnome.Nautilus.desktop');
                if (!app)
                    throw new Error('Nautilus unavailable');
                app.get_app_info().launch([Gio.File.new_for_uri('trash:///')], context);
                console.log('Localzet Dock: trash opened');
            } catch (error) {
                console.error('Localzet Dock: trash open failed: ' + error);
                Main.notify('Корзина', 'Не удалось открыть корзину');
            }
        });
        this._actor.add_child(this._trash);

        this._connections = [
            [this._background, this._background.connect('changed', () => this._refreshMaterial())],
            [this._interface, this._interface.connect('changed::color-scheme', () => this._refreshMaterial())],
            [this._interface, this._interface.connect('changed::enable-animations', () => this._scheduleMaterialRefresh())],
            [Main.sessionMode, Main.sessionMode.connect('updated', () => { this._scheduleMaterialRefresh(); this._schedule(); })],
            [global.workspace_manager, global.workspace_manager.connect('active-workspace-changed', () => { this._scheduleMaterialRefresh(); this._schedule(); })],
            [this._actor, this._actor.connect('notify::allocation', () => { this._refreshMaterial(); this._logAnchorBounds(); })],
            [this._settings, this._settings.connect('changed::high-contrast', () => {
                this._anchor.set_child(this._launcherIcon());
                this._trash.set_child(new St.Icon({
                    icon_name: this._settings.get_boolean('high-contrast') ? 'user-trash-symbolic' : 'user-trash',
                    icon_size: 28,
                }));
                this._scheduleMaterialRefresh();
                this._schedule();
            })],
            [this._favorites, this._favorites.connect('changed::favorite-apps', () => this._schedule())],
            [this._appSystem, this._appSystem.connect('installed-changed', () => this._schedule())],
            [this._appSystem, this._appSystem.connect('app-state-changed', () => this._schedule())],
            [this._tracker, this._tracker.connect('notify::focus-app', () => this._schedule())],
            [global.display, global.display.connect('notify::focus-window', () => { this._scheduleMaterialRefresh(); this._schedule(); })],
            [global.display, global.display.connect('window-created', () => { this._scheduleMaterialRefresh(); this._schedule(); })],
            [Main.layoutManager, Main.layoutManager.connect('monitors-changed', () => { this._scheduleMaterialRefresh(); this._place(); })],
            [Main.overview, Main.overview.connect('showing', () => {
                this._launcher.close(); this._clearMaterial(); this._actor.hide();
            })],
            [Main.overview, Main.overview.connect('hidden', () => { console.log('Localzet Dock: overview hidden'); this._actor.show(); this._scheduleMaterialRefresh(); this._schedule(); })],
        ];
        // Reserve a full-width bottom strip through Mutter's native workarea.
        // The floating visual actor remains independent and fullscreen-aware.
        this._strut = new St.Widget({reactive: false, opacity: 0, can_focus: false});
        Main.layoutManager.addChrome(this._strut, {affectsStruts: true, trackFullscreen: false});
        Main.layoutManager.addChrome(this._actor, {affectsStruts: false, trackFullscreen: true});
        this._reconcile();
        if (Main.overview.visible)
            this._actor.hide();
        else
            console.log('Localzet Dock: overview hidden');
    }

    _launcherIcon() {
        const fallback = () => new St.Icon({icon_name: 'view-app-grid-symbolic', icon_size: 25});
        if (this._settings.get_boolean('high-contrast'))
            return fallback();
        const file = Gio.File.new_for_path(GLib.build_filenamev([this._path, 'icons', 'launcher.svg']));
        return file.query_exists(null) ? new St.Icon({gicon: new Gio.FileIcon({file}), icon_size: 25}) : fallback();
    }

    _schedule() {
        if (this._destroyed || !this._actor || this._actorDestroyed || this._idle)
            return;
        this._idle = GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
            this._idle = 0;
            this._reconcile();
            return GLib.SOURCE_REMOVE;
        });
    }

    _scheduleMaterialRefresh(delay = 180) {
        if (this._destroyed || !this._actor || this._actorDestroyed)
            return;
        // Never leave a wallpaper effect over a newly created application window.
        this._clearMaterial();
        this._materialRefreshPending = true;
        if (this._materialIdle)
            GLib.source_remove(this._materialIdle);
        this._materialIdle = GLib.timeout_add(GLib.PRIORITY_DEFAULT, delay, () => {
            this._materialIdle = 0;
            this._materialRefreshPending = false;
            this._refreshMaterial();
            return GLib.SOURCE_REMOVE;
        });
    }

    _windows(app) {
        return app.get_windows().filter(window => !window.skip_taskbar);
    }

    _activate(app) {
        const windows = this._windows(app);
        const focus = global.display.focus_window;
        const index = windows.indexOf(focus);
        if (index >= 0 && windows.length > 1) {
            Main.activateWindow(windows[(index + 1) % windows.length]);
        } else {
            app.activate();
        }
    }

    _newRow(app) {
        const icon = app.create_icon_texture(28);
        const dot = new St.Widget({style_class: 'localzet-dock-indicator',
            x_align: Clutter.ActorAlign.CENTER});
        const content = new St.BoxLayout({vertical: true, style_class: 'localzet-dock-item-content',
            x_align: Clutter.ActorAlign.CENTER});
        content.add_child(icon);
        content.add_child(dot);
        const button = new St.Button({child: content, style_class: 'localzet-dock-button',
            reactive: true, can_focus: true, track_hover: true, accessible_name: app.get_name()});
        button.connect('clicked', () => {
            try {
                this._activate(app);
            } catch (error) {
                console.error('Localzet Dock: activate failed: ' + error);
            }
        });
        const windowsId = app.connect('windows-changed', () => this._schedule());
        this._apps.add_child(button);
        return {app, button, dot, windowsId};
    }

    _removeRow(id) {
        const row = this._rows.get(id);
        if (!row)
            return;
        try { row.app.disconnect(row.windowsId); } catch (_) {}
        try { row.button.destroy(); } catch (_) {}
        this._rows.delete(id);
    }

    _reconcile() {
        if (this._destroyed || !this._actor || this._actorDestroyed)
            return;
        const wanted = new Map();
        const favorites = new Set(this._favorites.get_strv('favorite-apps'));
        for (const id of favorites) {
            const app = this._appSystem.lookup_app(id);
            if (app && app.get_app_info()?.should_show())
                wanted.set(id, app);
        }
        for (const app of this._appSystem.get_running()) {
            if (this._windows(app).length && app.get_app_info()?.should_show())
                wanted.set(app.get_id(), app);
        }
        for (const id of this._rows.keys()) {
            if (!wanted.has(id))
                this._removeRow(id);
        }
        let index = 0;
        for (const [id, app] of wanted) {
            if (!this._rows.has(id))
                this._rows.set(id, this._newRow(app));
            const row = this._rows.get(id);
            this._apps.set_child_at_index(row.button, index++);
            row.button[favorites.has(id) ? 'add_style_class_name' : 'remove_style_class_name']('localzet-dock-favorite');
        }
        this._divider.visible = this._rows.size > 0;
        this._actor[this._settings.get_boolean('high-contrast') ? 'add_style_class_name' : 'remove_style_class_name']('localzet-dock-high-contrast');
        this._updateIndicators();
        this._place();
    }

    _updateIndicators() {
        const focus = this._tracker.focus_app;
        let running = 0;
        let focused = 0;
        for (const row of this._rows.values()) {
            const count = this._windows(row.app).length;
            const active = count > 0 && row.app === focus;
            if (count)
                running++;
            if (active)
                focused++;
            row.dot[count ? 'add_style_class_name' : 'remove_style_class_name']('running');
            row.dot[active ? 'add_style_class_name' : 'remove_style_class_name']('focused');
            row.button[active ? 'add_style_class_name' : 'remove_style_class_name']('localzet-dock-focused');
            row.button.accessible_name = row.app.get_name() + (count ? ' · ' + count + ' окон' : '');
        }
        if (GLib.getenv('LOCALZET_EXPERIMENTAL_GLASS') === '1')
            console.log('Localzet Dock: running=' + running + ' items=' + this._rows.size + ' focused=' + focused);
    }

    _place() {
        if (this._destroyed || !this._actor || this._actorDestroyed || !this._anchor || !this._strut)
            return;
        const monitor = Main.layoutManager.primaryMonitor;
        if (!monitor)
            return;
        // Size from the actual themed actor requisitions, not an assumed
        // width per app. Show horizontal scrolling only on real overflow.
        const [, anchorWidth] = this._anchor.get_preferred_width(-1);
        const [, appWidth] = this._apps.get_preferred_width(-1);
        const [, dividerWidth] = this._divider.get_preferred_width(-1);
        const [, trashWidth] = this._trash.get_preferred_width(-1);
        const natural = Math.max(64, Math.ceil(anchorWidth + appWidth + trashWidth + (this._divider.visible ? dividerWidth : 0) + 44));
        const width = Math.min(monitor.width - 24, natural);
        this._scroll.set_policy(natural > width ? St.PolicyType.AUTOMATIC : St.PolicyType.NEVER,
            St.PolicyType.NEVER);
        const height = 48;
        this._actor.set_size(width, height);
        const x = monitor.x + Math.round((monitor.width - width) / 2);
        const y = monitor.y + monitor.height - height - 10;
        this._actor.set_position(x, y);
        this._strut.set_position(monitor.x, y - 6);
        this._strut.set_size(monitor.width, height + 16);
        this._refreshMaterial();
        this._logAnchorBounds();
        if (GLib.getenv('LOCALZET_EXPERIMENTAL_GLASS') === '1')
            console.log('Localzet Launcher: dock=' + x + ',' + y + ',' + width + ',' + height);
    }

    _logAnchorBounds() {
        if (this._destroyed || !this._anchor || this._actorDestroyed ||
            this._anchorGeometrySource)
            return;
        // Allocation can be delivered before the actor is mapped. Retry for
        // a bounded two seconds so the installed-session probe receives real
        // Mutter coordinates rather than silently losing its launcher anchor.
        let attempts = 0;
        this._anchorGeometrySource = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 50, () => {
            if (this._destroyed || !this._anchor || this._actorDestroyed) {
                this._anchorGeometrySource = 0;
                return GLib.SOURCE_REMOVE;
            }
            const mapped = this._anchor.get_stage() !== null && this._anchor.is_mapped();
            const [x, y] = this._anchor.get_transformed_position();
            const [w, h] = this._anchor.get_transformed_size();
            if (!mapped || w <= 0 || h <= 0) {
                attempts++;
                if (attempts < 40)
                    return GLib.SOURCE_CONTINUE;
                this._anchorGeometrySource = 0;
                console.warn('Localzet Launcher: anchor geometry unavailable after 40 mapped-allocation checks');
                return GLib.SOURCE_REMOVE;
            }
            this._anchorGeometrySource = 0;
            console.log('Localzet Launcher: button=' + [x, y, w, h].map(Math.round).join(','));
            return GLib.SOURCE_REMOVE;
        });
    }

    _clearMaterial() {
        const wasActive = !!this._glassEffect || this._materialActive;
        const actor = this._actorDestroyed ? null : this._actor;
        if (this._glassEffect && actor) {
            try {
                actor.remove_effect(this._glassEffect);
            } catch (_) {
                // Parent chrome can destroy the dock before extension teardown.
            }
        }
        this._glassEffect = null;
        this._materialActive = false;
        if (actor) {
            try {
                actor.remove_style_class_name('localzet-dock-wallpaper');
            } catch (_) {
                // A disposed Clutter actor must never abort shell teardown.
            }
        }
        if (wasActive)
            console.log('Localzet Dock: material=opaque');
    }

    _refreshMaterial() {
        if (this._destroyed || !this._actor || this._actorDestroyed || this._materialRefreshPending)
            return;
        const reason = wallpaperGlassUnavailableReason(
            this._background, this._interface, this._settings, this._materialPath);
        const active = reason === null;
        if (!active && this._lastMaterialReason !== reason)
            console.log('Localzet Dock: opaque fallback reason=' + reason);
        this._lastMaterialReason = active ? null : reason;
        if (active && !this._glassEffect) {
            // Mutter 50 can silently skip BACKGROUND effects before the dock
            // has a mapped, non-zero allocation. notify::allocation retries.
            if (!hasStageAllocation(this._actor))
                return;
            try {
                const effect = new Shell.BlurEffect({
                    name: 'localzet-dock-background-blur',
                    radius: 28,
                    brightness: 0.85,
                    mode: Shell.BlurMode.BACKGROUND,
                });
                this._actor.add_effect_with_name('localzet-dock-background-blur', effect);
                effect.queue_repaint();
                this._glassEffect = effect;
                this._actor.add_style_class_name('localzet-dock-wallpaper');
                this._materialActive = true;
                console.log('Localzet Dock: material=compositor mode=' + effect.get_mode() +
                    ' radius=' + effect.get_radius() + ' allocated=' +
                    Math.round(this._actor.get_width()) + 'x' +
                    Math.round(this._actor.get_height()) + ' enabled=' + effect.get_enabled());
            } catch (error) {
                this._clearMaterial();
                console.warn('Localzet Dock: opaque fallback: ' + error);
            }
        } else if (!active && (this._glassEffect || this._materialActive)) {
            this._clearMaterial();
            console.log('Localzet Dock: material=opaque');
        }
    }

    toggleLauncher() {
        if (!this._destroyed && this._actor && !this._actorDestroyed && this._actor.visible)
            this._launcher.toggle();
    }

    destroy() {
        if (this._destroyed)
            return;
        this._destroyed = true;
        if (this._idle)
            GLib.source_remove(this._idle);
        if (this._materialIdle)
            GLib.source_remove(this._materialIdle);
        if (this._anchorGeometrySource)
            GLib.source_remove(this._anchorGeometrySource);
        if (this._anchorGeometryId && this._anchor) {
            try { this._anchor.disconnect(this._anchorGeometryId); } catch (_) {}
        }
        if (this._actorDestroyId && this._actor) {
            try { this._actor.disconnect(this._actorDestroyId); } catch (_) {}
        }
        this._actorDestroyId = 0;
        this._materialIdle = 0;
        this._anchorGeometrySource = 0;
        this._anchorGeometryId = 0;
        this._materialRefreshPending = false;
        this._clearMaterial();
        for (const [object, id] of this._connections) {
            try { object.disconnect(id); } catch (_) {}
        }
        this._connections = [];
        this._launcher.destroy();
        for (const id of this._rows.keys())
            this._removeRow(id);
        if (this._strut) {
            try { this._strut.destroy(); } catch (_) {}
            this._strut = null;
        }
        if (this._actor) {
            try { this._actor.destroy(); } catch (_) {}
            this._actor = null;
        }
    }
}
