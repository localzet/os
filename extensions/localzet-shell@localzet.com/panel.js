import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Shell from 'gi://Shell';
import St from 'gi://St';
import Clutter from 'gi://Clutter';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {ExecutiveQuickActions} from './quick-actions.js';
import {
    hasStageAllocation,
    wallpaperGlassUnavailableReason,
    wallpaperPath,
    WallpaperGlass,
} from './wallpaper-glass.js';

const BASE = 'localzet-panel';
const GLASS = 'localzet-panel-glass';
const EFFECT = 'localzet-panel-background-blur';
const SURFACE = 'localzet-system-surface';

// Real compositor blur is wallpaper-only. Any visible application window,
// unsupported desktop state or accessibility preference restores opacity.
export class AuroraPanel {
    constructor(dock, path) {
        this._dock = dock;
        this._path = path;
        this._navigation = null;
        this._panel = Main.panel;
        this._effect = null;
        this._surfaces = [];
        this._quickActions = null;
        this._settings = new Gio.Settings({schema_id: 'org.gnome.desktop.a11y.interface'});
        this._background = new Gio.Settings({schema_id: 'org.gnome.desktop.background'});
        this._interface = new Gio.Settings({schema_id: 'org.gnome.desktop.interface'});
        this._wallpaper = wallpaperPath();
        this._panelBlurIdle = 0;
        this._lastPanelFallbackReason = null;
        this._contrastId = this._settings.connect('changed::high-contrast', () => this._refresh());
        this._glassEnabled = GLib.getenv('LOCALZET_DISABLE_GLASS') !== '1';
        this._connections = [];
        const watch = (object, signal, delay = 180) => {
            try {
                this._connections.push([object, object.connect(signal,
                    () => this._schedulePanelBlurRefresh(delay))]);
            } catch (_) {
                // Older/alternate GNOME sessions may not expose an optional signal.
            }
        };
        watch(this._background, 'changed');
        watch(this._interface, 'changed::color-scheme');
        watch(this._interface, 'changed::enable-animations');
        watch(global.display, 'window-created');
        watch(global.display, 'window-closed');
        watch(global.display, 'notify::focus-window');
        watch(global.workspace_manager, 'active-workspace-changed');
        watch(Main.layoutManager, 'monitors-changed');
        watch(Main.overview, 'showing', 0);
        watch(Main.overview, 'hidden');
        watch(Main.sessionMode, 'updated');
        this._allocationId = this._panel.connect('notify::allocation', () => {
            if (!this._effect && this._glassEnabled)
                this._schedulePanelBlurRefresh(0);
        });
        try {
            this._refresh();
        } catch (error) {
            this.destroy();
            throw error;
        }
    }

    _clearPanelBlur(reason = null) {
        if (this._effect) {
            try {
                this._panel.remove_effect(this._effect);
            } catch (_) {
                // Mutter may already be disposing the panel actor.
            }
            this._effect = null;
        }
        if (this._panel) {
            try { this._panel.remove_style_class_name(GLASS); } catch (_) {}
        }
        if (reason && reason !== this._lastPanelFallbackReason)
            console.log('Localzet Glass: panel opaque fallback reason=' + reason);
        this._lastPanelFallbackReason = reason;
    }

    _schedulePanelBlurRefresh(delay = 180) {
        if (!this._panel || !this._glassEnabled)
            return;
        if (this._panelBlurIdle)
            GLib.source_remove(this._panelBlurIdle);
        this._panelBlurIdle = GLib.timeout_add(GLib.PRIORITY_DEFAULT, Math.max(1, delay), () => {
            this._panelBlurIdle = 0;
            if (this._panel)
                this._refreshPanelBlur();
            return GLib.SOURCE_REMOVE;
        });
    }

    _refreshPanelBlur() {
        if (!this._panel)
            return;
        if (!this._glassEnabled) {
            this._clearPanelBlur();
            return;
        }
        const reason = wallpaperGlassUnavailableReason(
            this._background, this._interface, this._settings, this._wallpaper);
        if (reason) {
            this._clearPanelBlur(reason);
            return;
        }
        const restoring = this._lastPanelFallbackReason !== null;
        this._lastPanelFallbackReason = null;
        this._installPanelBlur();
        if (restoring && this._effect)
            console.log('Localzet Glass: panel background effect restored');
    }

    _clear() {
        this._quickActions?.destroy();
        this._quickActions = null;
        this._navigation?.destroy();
        this._navigation = null;
        for (const {actor, menu, signal, glass} of this._surfaces) {
            glass?.destroy();
            if (signal)
                menu.disconnect(signal);
            actor.remove_style_class_name(SURFACE);
        }
        this._surfaces = [];
        this._clearPanelBlur();
        this._panel.remove_style_class_name(BASE);
    }

    _refresh() {
        this._clear();
        const quickSettings = this._panel.statusArea.quickSettings;
        if (quickSettings && Main.sessionMode.allowSettings && !Main.sessionMode.isLocked)
            this._quickActions = new ExecutiveQuickActions(quickSettings);
        if (this._settings.get_boolean('high-contrast')) {
            if (this._glassEnabled)
                console.log('Localzet Glass: panel opaque fallback reason=high-contrast');
            return; // Respect native GNOME high-contrast styling.
        }
        this._panel.add_style_class_name(BASE);
        this._installNavigation();
        // Style only real upstream menus, leaving their input, authentication,
        // accessibility, network, volume and notification semantics intact.
        for (const name of ['quickSettings', 'dateMenu']) {
            const menu = this._panel.statusArea[name]?.menu;
            if (menu?.actor) {
                menu.actor.add_style_class_name(SURFACE);
                const signal = this._glassEnabled ? menu.connect('open-state-changed', (_menu, open) => {
                    if (open)
                        console.log('Localzet Surfaces: opened ' + name);
                }) : 0;
                const glass = this._glassEnabled && menu.box ? new WallpaperGlass(menu, name) : null;
                this._surfaces.push({actor: menu.actor, menu, signal, glass});
            }
        }
        if (this._glassEnabled)
            console.log('Localzet Surfaces: native menus=' + this._surfaces.length);
        this._refreshPanelBlur();
    }

    _installPanelBlur() {
        if (!this._glassEnabled || this._effect ||
            this._settings.get_boolean('high-contrast') ||
            !hasStageAllocation(this._panel))
            return;

        // Revalidate immediately before attaching the effect. In particular,
        // never sample a maximized/visible application window behind the panel.
        const reason = wallpaperGlassUnavailableReason(
            this._background, this._interface, this._settings, this._wallpaper);
        if (reason) {
            this._clearPanelBlur(reason);
            return;
        }

        try {
            const effect = new Shell.BlurEffect({
                radius: 28,
                brightness: 0.85,
                mode: Shell.BlurMode.BACKGROUND,
            });
            this._panel.add_effect_with_name(EFFECT, effect);
            effect.queue_repaint();
            this._effect = effect;
            this._panel.add_style_class_name(GLASS);
            console.log('Localzet Glass: panel background effect active allocated=' +
                Math.round(this._panel.get_width()) + 'x' +
                Math.round(this._panel.get_height()) + ' enabled=' + effect.get_enabled());
        } catch (error) {
            this._clearPanelBlur();
            console.warn('Localzet Glass: opaque fallback: ' + error);
        }
    }

    _installNavigation() {
        // Keep the native Activities button, clock and quick settings intact.
        // The brand shortcut invokes the SAME command hub as the dock.
        const item = new PanelMenu.Button(0.0, 'Localzet — приложения', true);
        item.add_style_class_name('localzet-panel-navigation');
        const content = new St.BoxLayout({style_class: 'localzet-panel-brand',
            y_align: Clutter.ActorAlign.CENTER});
        const brand = Gio.File.new_for_path(GLib.build_filenamev([this._path, 'icons', 'launcher.svg']));
        const icon = brand.query_exists(null)
            ? new St.Icon({gicon: new Gio.FileIcon({file: brand}), icon_size: 16})
            : new St.Icon({icon_name: 'view-app-grid-symbolic', icon_size: 16});
        content.add_child(icon);
        content.add_child(new St.Label({text: 'Localzet', y_align: Clutter.ActorAlign.CENTER}));
        item.add_child(content);
        const activate = () => {
            if (Main.overview.visible)
                Main.overview.hide();
            else
                this._dock.toggleLauncher();
        };
        item.connect('button-press-event', (_actor, event) => {
            if (event.get_button() !== 1)
                return Clutter.EVENT_PROPAGATE;
            activate();
            return Clutter.EVENT_STOP;
        });
        item.connect('key-press-event', (_actor, event) => {
            if (![Clutter.KEY_Return, Clutter.KEY_KP_Enter, Clutter.KEY_space].includes(event.get_key_symbol()))
                return Clutter.EVENT_PROPAGATE;
            activate();
            return Clutter.EVENT_STOP;
        });
        this._navigation = item;
        this._panel.addToStatusArea('localzetExecutive', item, 1, 'left');
        if (this._glassEnabled)
            console.log('Localzet Panel: executive navigation ready');
    }

    destroy() {
        if (this._panelBlurIdle)
            GLib.source_remove(this._panelBlurIdle);
        this._panelBlurIdle = 0;
        for (const [object, id] of this._connections) {
            try { object.disconnect(id); } catch (_) {}
        }
        this._connections = [];
        this._settings.disconnect(this._contrastId);
        this._panel.disconnect(this._allocationId);
        this._clear();
        this._panel = null;
        this._settings = null;
        this._background = null;
        this._interface = null;
    }
}
