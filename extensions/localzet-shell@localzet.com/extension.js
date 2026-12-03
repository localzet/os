import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Shell from 'gi://Shell';
import St from 'gi://St';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import {LocalzetDock} from './dock.js';
import {MediaCapsule} from './media-capsule.js';

// Localzet design tokens are mirrored in stylesheet.css; blur uses a Shell effect.
const MAX_VISIBLE_APPS = 8;
const APPEARANCE_CLASSES = ['localzet-theme-blue', 'localzet-theme-purple', 'localzet-theme-black'];
const DESKTOP_LAYOUT_CLASSES = [
    'localzet-layout-localzet',
    'localzet-layout-windows',
    'localzet-layout-macos',
];
const VISUAL_TEST_MODE = '/usr/lib/localzet/localzet-visual-test-mode';
const VISUAL_TEST_INTERFACE = `
<node>
  <interface name="org.localzet.VisualTest">
    <method name="OpenLauncher">
      <arg name="ready" type="b" direction="out" />
    </method>
    <method name="OpenQuickSettings">
      <arg name="ready" type="b" direction="out" />
    </method>
    <method name="OpenMediaCapsule">
      <arg name="ready" type="b" direction="out" />
    </method>
    <method name="PopupState">
      <arg name="popup" type="s" direction="in" />
      <arg name="state" type="s" direction="out" />
    </method>
    <method name="MediaControl">
      <arg name="control" type="s" direction="in" />
      <arg name="requested" type="b" direction="out" />
    </method>
    <method name="FindWindow">
      <arg name="app" type="s" direction="in" />
      <arg name="title" type="s" direction="out" />
    </method>
    <method name="CloseWindow">
      <arg name="app" type="s" direction="in" />
      <arg name="requested" type="b" direction="out" />
    </method>
    <method name="GlassWindowState">
      <arg name="app" type="s" direction="in" />
      <arg name="state" type="s" direction="out" />
    </method>
  </interface>
</node>`;
const VISUAL_TEST_WINDOW_CLASSES = {
    settings: ['com.localzet.settings', 'localzet-settings'],
    files: ['org.gnome.nautilus', 'nautilus'],
    terminal: ['org.gnome.ptyxis', 'ptyxis'],
};

function openMenuAndReport(menu) {
    if (!menu)
        return false;
    menu.open();
    return menu.isOpen === true;
}

function popupState(popup, launcherMenu, mediaCapsule) {
    const menu = popup === 'launcher'
        ? launcherMenu
        : popup === 'media'
            ? mediaCapsule?.menu
            : popup === 'quick_settings'
                ? Main.panel.statusArea.quickSettings?.menu
                : null;
    if (!menu?.actor)
        return {available: false};

    const [x, y] = menu.actor.get_transformed_position();
    const [width, height] = menu.actor.get_transformed_size();
    const state = {
        available: true,
        is_open: menu.isOpen === true,
        visible: menu.actor.visible === true,
        opacity: menu.actor.opacity,
        x,
        y,
        width,
        height,
    };
    if (popup === 'media') {
        state.controls = mediaCapsule?.controlState() ?? null;
        state.island = mediaCapsule?.islandState() ?? null;
    }
    return state;
}

function findVisualTestWindowActor(app) {
    const expectedClasses = VISUAL_TEST_WINDOW_CLASSES[app];
    if (!expectedClasses)
        return null;
    const activeWorkspace = global.workspace_manager.get_active_workspace();
    const focusedWindow = global.display.focus_window;

    for (const actor of global.get_window_actors()) {
        const window = actor.meta_window;
        if (!window || !actor.visible || window.minimized)
            continue;
        if (window.get_workspace() !== activeWorkspace || focusedWindow !== window)
            continue;
        const wmClass = String(window.get_wm_class() || '').toLowerCase();
        if (expectedClasses.some(candidate => wmClass === candidate))
            return actor;
    }
    return null;
}

function findVisualTestWindow(app) {
    const actor = findVisualTestWindowActor(app);
    if (!actor)
        return '';
    const window = actor.meta_window;
    return window.get_title() || window.get_wm_class() || '';
}

function findWindowSurfaceActor(windowActor) {
    const texture = windowActor.get_texture();
    if (!texture)
        return null;

    const pending = [...windowActor.get_children()];
    const visited = new Set();
    while (pending.length) {
        const actor = pending.shift();
        if (visited.has(actor))
            continue;
        visited.add(actor);
        const typeName = actor.constructor?.$gtype?.name || '';
        if (typeName.startsWith('MetaSurfaceActor'))
            return actor;
        if (typeof actor.get_content === 'function'
                && actor.get_content() === texture) {
            return actor;
        }
        if (typeof actor.get_children === 'function')
            pending.push(...actor.get_children());
    }
    return null;
}

function closeVisualTestWindow(app) {
    const actor = findVisualTestWindowActor(app);
    if (!actor)
        return false;
    actor.meta_window.delete(global.get_current_time());
    return true;
}

function glassWindowState(
    app, interfaceSettings, windowGlassActors, windowGlassFailures,
    windowGlassFirstFrames,
) {
    const actor = findVisualTestWindowActor(app);
    if (!actor)
        return JSON.stringify({app, ready: false});

    const glass = windowGlassActors.get(actor);
    const texture = actor.get_texture();
    const surface = findWindowSurfaceActor(actor);
    const effect = glass?.blurActor.get_effect('localzet-window-blur');
    const wmClass = String(actor.meta_window.get_wm_class() || '').toLowerCase();
    const gtkTheme = interfaceSettings.get_string('gtk-theme');
    const [windowX, windowY] = actor.get_transformed_position();
    const [windowWidth, windowHeight] = actor.get_transformed_size();
    return JSON.stringify({
        app,
        ready: true,
        wm_class: actor.meta_window.get_wm_class(),
        recognized_window_class: GLASS_WINDOW_CLASSES.has(wmClass),
        gtk_theme: gtkTheme,
        aurora_gtk_theme: gtkTheme.startsWith('Localzet-Aurora-'),
        blur_api: {
            effect_type: typeof Shell.BlurEffect,
            background_mode: Shell.BlurMode?.BACKGROUND ?? null,
        },
        attach_failure: windowGlassFailures.get(actor) ?? null,
        waiting_for_first_frame: windowGlassFirstFrames.has(actor),
        attached: !!glass,
        window_opacity: actor.opacity,
        window_bounds: {
            x: windowX,
            y: windowY,
            width: windowWidth,
            height: windowHeight,
        },
        stage_size: [global.stage.width, global.stage.height],
        surface_texture_type: texture?.constructor?.$gtype?.name ?? null,
        surface_actor_type: surface?.constructor?.$gtype?.name ?? null,
        window_actor_child_types: actor.get_children().map(
            child => child.constructor?.$gtype?.name ?? 'unknown',
        ),
        surface: surface ? {
            opacity: surface.get_opacity(),
            position: surface.get_position(),
            size: surface.get_size(),
            original_opacity: glass?.originalOpacities.get(surface) ?? null,
        } : null,
        blur: glass ? {
            visible: glass.blurActor.visible,
            mapped: glass.blurActor.mapped,
            x: glass.blurActor.x,
            y: glass.blurActor.y,
            width: glass.blurActor.width,
            height: glass.blurActor.height,
            background_mode: Shell.BlurMode?.BACKGROUND ?? null,
            mode: effect?.mode ?? null,
            radius: effect?.radius ?? null,
        } : null,
        fallback: glass ? {
            active: glass.fallback,
            theme: glass.fallbackTheme,
        } : null,
    });
}

function addGlassBlur(actor, name, radius = 18) {
    const backgroundMode = Shell.BlurMode?.BACKGROUND;
    if (typeof Shell.BlurEffect !== 'function' || backgroundMode === undefined)
        return false;
    try {
        actor.add_effect_with_name(name, new Shell.BlurEffect({
            mode: backgroundMode,
            radius,
        }));
        return true;
    } catch (error) {
        console.warn('Localzet Shell: background blur unavailable: ' + error);
        return false;
    }
}

// A restrained native-surface fade exposes wallpaper blur while keeping content legible.
const GLASS_WINDOW_ALPHA = 0.94;

function setGlassSurfaceOpacity(actor, originalOpacities) {
    const surface = findWindowSurfaceActor(actor);
    if (!surface)
        return;
    if (!originalOpacities.has(surface))
        originalOpacities.set(surface, surface.get_opacity());
    surface.set_opacity(Math.round(
        originalOpacities.get(surface) * GLASS_WINDOW_ALPHA,
    ));
}

function restoreGlassSurfaceOpacity(originalOpacities) {
    for (const [child, opacity] of originalOpacities) {
        try {
            child.set_opacity(opacity);
        } catch (_error) {
            // A window child may already have been destroyed.
        }
    }
    originalOpacities.clear();
}

const GLASS_WINDOW_CLASSES = new Set([
    'nautilus', 'org.gnome.nautilus',
    'ptyxis', 'org.gnome.ptyxis',
    'localzet-settings', 'com.localzet.settings',
    'gnome-control-center',
]);

export default class LocalzetShell extends Extension {
    enable() {
        if (this._indicator)
            return;

        this._settings = this.getSettings();
        this._interfaceSettings = new Gio.Settings({
            schema_id: 'org.gnome.desktop.interface',
        });
        this._windowGlassActors = new Map();
        this._windowGlassFailures = new Map();
        this._windowGlassFirstFrames = new Map();
        this._windowGlassSources = new Set();
        this._windowCreated = global.display.connect(
            'window-created', (_display, window) => this._scheduleWindowGlass(window));
        this._focusWindowChanged = global.display.connect(
            'notify::focus-window', () => this._syncWindowGlass());
        this._gtkThemeChanged = this._interfaceSettings.connect(
            'changed::gtk-theme', () => this._syncWindowGlass());
        this._visualTestNameOwner = 0;
        this._visualTestObject = null;
        this._appearanceChanged = this._settings.connect(
            'changed::appearance', () => this._applyAppearance());
        this._desktopLayoutChanged = this._settings.connect(
            'changed::desktop-layout', () => this._applyDesktopLayout());
        this._applyAppearance();
        this._applyDesktopLayout();

        Main.panel.add_style_class_name('localzet-panel');
        addGlassBlur(Main.panel, 'localzet-panel-blur');
        this._quickSettingsBox = Main.panel.statusArea.quickSettings?.menu?.box || null;
        if (this._quickSettingsBox) {
            this._quickSettingsBox.add_style_class_name('localzet-quick-settings');
            addGlassBlur(this._quickSettingsBox, 'localzet-quick-settings-blur', 20);
        }
        this._syncWindowGlass();

        this._indicator = new PanelMenu.Button(0.0, 'Localzet OS', false);
        this._indicator.add_style_class_name('localzet-indicator');
        this._indicator.accessible_name = 'Localzet OS';

        const mark = new St.BoxLayout({
            style_class: 'localzet-brand',
            vertical: false,
        });
        mark.add_child(new St.Icon({
            gicon: new Gio.FileIcon({
                file: this.dir.get_child('localzet-brand.svg'),
            }),
            style_class: 'system-status-icon localzet-brand-icon',
        }));
        mark.add_child(new St.Label({
            text: 'Localzet',
            y_align: Clutter.ActorAlign.CENTER,
            style_class: 'localzet-brand-label',
        }));
        this._indicator.add_child(mark);
        this._indicator.menu.box.add_style_class_name('localzet-launcher');
        addGlassBlur(this._indicator.menu.box, 'localzet-launcher-blur');

        const heading = new PopupMenu.PopupMenuItem('LOCALZET OS', {
            reactive: false,
            can_focus: false,
        });
        heading.add_style_class_name('localzet-menu-heading');
        this._indicator.menu.addMenuItem(heading);

        const searchItem = new PopupMenu.PopupBaseMenuItem({
            reactive: false,
            can_focus: false,
        });
        searchItem.add_style_class_name('localzet-search-container');
        this._search = new St.Entry({
            hint_text: 'Найти приложение…',
            style_class: 'localzet-search',
            can_focus: true,
            x_expand: true,
        });
        this._search.set_primary_icon(new St.Icon({
            icon_name: 'system-search-symbolic',
            style_class: 'localzet-search-icon',
        }));
        searchItem.add_child(this._search);
        this._indicator.menu.addMenuItem(searchItem);

        const label = new PopupMenu.PopupMenuItem('ПРИЛОЖЕНИЯ', {
            reactive: false,
            can_focus: false,
        });
        label.add_style_class_name('localzet-section-label');
        this._indicator.menu.addMenuItem(label);
        this._appsSection = new PopupMenu.PopupMenuSection();
        this._indicator.menu.addMenuItem(this._appsSection);

        this._indicator.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        this._addAction('Обзор рабочих столов', 'view-grid-symbolic',
            () => Main.overview.show());
        this._addAction('Файлы', 'folder-symbolic',
            () => this._launch(['nautilus']));
        this._addAction('Терминал', 'utilities-terminal-symbolic',
            () => this._launch(['ptyxis']));
        this._addAction('Оформление', 'preferences-system-symbolic',
            () => this._launch(['localzet-settings', '--page', 'appearance']));

        this._phoneAction = this._addAction('Связь с телефоном', 'phone-symbolic',
            () => Shell.AppSystem.get_default().lookup_app('com.localzet.Connect.desktop')?.activate());
        this._phoneAction.visible = !!Shell.AppSystem.get_default().lookup_app('com.localzet.Connect.desktop');

        this._search.clutter_text.connect('notify::text', () => {
            this._updateApps(this._search.get_text());
        });
        this._indicator.menu.connect('open-state-changed', (_menu, open) => {
            if (!open)
                return;
            this._phoneAction.visible = !!Shell.AppSystem.get_default().lookup_app('com.localzet.Connect.desktop');
            this._search.set_text('');
            this._updateApps('');
            global.stage.set_key_focus(this._search.clutter_text);
        });
        this._updateApps('');
        Main.panel.addToStatusArea(this.uuid, this._indicator, 0, 'left');
        this._dock = new LocalzetDock(this._settings);
        this._mediaCapsule = new MediaCapsule();
        this._enableVisualTestControl();
    }

    _enableVisualTestControl() {
        if (!GLib.file_test(VISUAL_TEST_MODE, GLib.FileTest.EXISTS))
            return;

        this._visualTestNameOwner = Gio.bus_own_name(
            Gio.BusType.SESSION,
            'org.localzet.VisualTest',
            Gio.BusNameOwnerFlags.NONE,
            connection => {
                this._visualTestObject = Gio.DBusExportedObject.wrapJSObject(
                    VISUAL_TEST_INTERFACE,
                    {
                        OpenLauncher: () => openMenuAndReport(this._indicator?.menu),
                        OpenQuickSettings: () => openMenuAndReport(
                            Main.panel.statusArea.quickSettings?.menu,
                        ),
                        OpenMediaCapsule: () => this._mediaCapsule?.open() || false,
                        PopupState: popup => JSON.stringify(
                            popupState(
                                popup,
                                this._indicator?.menu,
                                this._mediaCapsule,
                            ),
                        ),
                        MediaControl: control =>
                            this._mediaCapsule?.activateControl(control) || false,
                        FindWindow: app => findVisualTestWindow(app),
                        CloseWindow: app => closeVisualTestWindow(app),
                        GlassWindowState: app => glassWindowState(
                            app, this._interfaceSettings, this._windowGlassActors,
                            this._windowGlassFailures, this._windowGlassFirstFrames,
                        ),
                    },
                );
                this._visualTestObject.export(connection, '/org/localzet/VisualTest');
            },
            null,
            (_connection, name) => console.warn(
                `Localzet Shell: visual test bus name ${name} is unavailable`,
            ),
        );
    }

    _applyAppearance() {
        if (!this._settings)
            return;
        const uiGroup = Main.layoutManager.uiGroup;
        for (const appearance of APPEARANCE_CLASSES)
            uiGroup.remove_style_class_name(appearance);
        const selected = this._settings.get_string('appearance');
        const appearance = APPEARANCE_CLASSES.includes(`localzet-theme-${selected}`)
            ? `localzet-theme-${selected}`
            : 'localzet-theme-blue';
        uiGroup.add_style_class_name(appearance);
    }

    _applyDesktopLayout() {
        if (!this._settings)
            return;
        for (const layout of DESKTOP_LAYOUT_CLASSES)
            Main.panel.remove_style_class_name(layout);
        const selected = this._settings.get_string('desktop-layout');
        const layout = DESKTOP_LAYOUT_CLASSES.includes(`localzet-layout-${selected}`)
            ? selected
            : 'localzet';
        Main.panel.add_style_class_name(`localzet-layout-${layout}`);
    }

    _updateApps(rawQuery) {
        if (!this._appsSection)
            return;
        this._appsSection.removeAll();
        const query = String(rawQuery || '').trim().toLocaleLowerCase();
        let installed = [];
        try {
            installed = Shell.AppSystem.get_default().get_installed();
        } catch (error) {
            console.error('Localzet Shell: cannot list applications: ' + error);
            return;
        }

        const matches = installed
            .filter(app => app.should_show() && app.get_name())
            .filter(app => {
                if (!query)
                    return true;
                const name = app.get_name().toLocaleLowerCase();
                const id = (app.get_id() || '').toLocaleLowerCase();
                return name.includes(query) || id.includes(query);
            })
            .sort((a, b) => a.get_name().localeCompare(b.get_name()))
            .slice(0, MAX_VISIBLE_APPS);

        if (matches.length === 0) {
            const empty = new PopupMenu.PopupMenuItem('Ничего не найдено', {
                reactive: false,
                can_focus: false,
            });
            empty.add_style_class_name('localzet-empty');
            this._appsSection.addMenuItem(empty);
            return;
        }

        for (const app of matches) {
            const item = new PopupMenu.PopupImageMenuItem(
                app.get_name(), app.get_icon());
            item.add_style_class_name('localzet-application');
            item.connect('activate', () => {
                try {
                    app.launch([], null);
                } catch (error) {
                    console.error('Localzet Shell: app launch failed: ' + error);
                }
            });
            this._appsSection.addMenuItem(item);
        }
    }

    _addAction(label, icon, action) {
        const item = new PopupMenu.PopupImageMenuItem(label, icon);
        item.add_style_class_name('localzet-action');
        item.connect('activate', () => {
            try {
                action();
            } catch (error) {
                console.error('Localzet Shell: ' + label + ' failed: ' + error);
            }
        });
        this._indicator.menu.addMenuItem(item);
        return item;
    }

    _launch(argv) {
        // Fixed commands only; never pass untrusted input to a shell.
        Gio.Subprocess.new(argv, Gio.SubprocessFlags.NONE);
    }

    disable() {
        this._visualTestObject?.unexport();
        this._visualTestObject = null;
        if (this._visualTestNameOwner) {
            Gio.bus_unown_name(this._visualTestNameOwner);
            this._visualTestNameOwner = 0;
        }
        this._mediaCapsule?.destroy();
        this._mediaCapsule = null;
        this._dock?.destroy();
        this._dock = null;
        this._indicator?.destroy();
        this._indicator = null;
        this._appsSection = null;
        this._search = null;
        this._phoneAction = null;
        if (this._settings && this._appearanceChanged) {
            this._settings.disconnect(this._appearanceChanged);
            this._appearanceChanged = 0;
        }
        if (this._settings && this._desktopLayoutChanged) {
            this._settings.disconnect(this._desktopLayoutChanged);
            this._desktopLayoutChanged = 0;
        }
        const uiGroup = Main.layoutManager.uiGroup;
        for (const appearance of APPEARANCE_CLASSES)
            uiGroup.remove_style_class_name(appearance);
        for (const layout of DESKTOP_LAYOUT_CLASSES)
            Main.panel.remove_style_class_name(layout);
        Main.panel.remove_effect_by_name('localzet-panel-blur');
        Main.panel.remove_style_class_name('localzet-panel');
        this._quickSettingsBox?.remove_effect_by_name('localzet-quick-settings-blur');
        this._quickSettingsBox?.remove_style_class_name('localzet-quick-settings');
        this._quickSettingsBox = null;
        if (this._windowCreated) {
            global.display.disconnect(this._windowCreated);
            this._windowCreated = 0;
        }
        if (this._focusWindowChanged) {
            global.display.disconnect(this._focusWindowChanged);
            this._focusWindowChanged = 0;
        }
        if (this._gtkThemeChanged && this._interfaceSettings) {
            this._interfaceSettings.disconnect(this._gtkThemeChanged);
            this._gtkThemeChanged = 0;
        }
        for (const source of this._windowGlassSources)
            GLib.source_remove(source);
        this._windowGlassSources.clear();
        for (const actor of this._windowGlassFirstFrames.keys())
            this._clearWindowGlassFirstFrameWait(actor);
        for (const [actor, glass] of this._windowGlassActors)
            this._detachWindowGlass(actor, glass);
        this._windowGlassActors.clear();
        this._windowGlassFailures.clear();
        this._interfaceSettings = null;
        this._settings = null;
    }

    _usesAuroraGtkTheme() {
        return this._interfaceSettings?.get_string('gtk-theme')
            .startsWith('Localzet-Aurora-') || false;
    }

    _isGlassWindow(window) {
        const wmClass = String(window?.get_wm_class() || '').toLowerCase();
        return GLASS_WINDOW_CLASSES.has(wmClass);
    }

    _auroraGtkThemeName() {
        const theme = this._interfaceSettings?.get_string('gtk-theme') || '';
        const match = /^Localzet-Aurora-(Blue|Purple|Black)$/.exec(theme);
        return match ? match[1].toLowerCase() : 'blue';
    }

    _setWindowFallbackTheme(actor, theme) {
        for (const name of ['blue', 'purple', 'black'])
            actor.remove_style_class_name(`localzet-window-fallback-${name}`);
        actor.add_style_class_name(`localzet-window-fallback-${theme}`);
    }

    _attachWindowGlass(actor) {
        if (this._windowGlassActors.has(actor))
            return;
        if (!this._usesAuroraGtkTheme()) {
            this._windowGlassFailures.set(actor, {reason: 'gtk-theme-not-aurora'});
            return;
        }
        const backgroundMode = Shell.BlurMode?.BACKGROUND;
        const blurAvailable = typeof Shell.BlurEffect === 'function'
            && backgroundMode !== undefined;
        const fallbackTheme = this._auroraGtkThemeName();
        const window = actor.meta_window;
        const geometry = () => {
            const surface = findWindowSurfaceActor(actor);
            if (surface) {
                const [x, y] = surface.get_position();
                const [width, height] = surface.get_size();
                return {x, y, width, height};
            }
            const currentFrame = window.get_frame_rect();
            const currentBuffer = window.get_buffer_rect();
            const [actorWidth, actorHeight] = actor.get_size();
            if (![currentFrame.x, currentFrame.y, currentFrame.width,
                currentFrame.height, currentBuffer.x, currentBuffer.y,
                currentBuffer.width, currentBuffer.height, actorWidth,
                actorHeight].every(Number.isFinite)
                    || currentBuffer.width <= 0 || currentBuffer.height <= 0) {
                return null;
            }
            const scaleX = actorWidth / currentBuffer.width;
            const scaleY = actorHeight / currentBuffer.height;
            return {
                x: (currentFrame.x - currentBuffer.x) * scaleX,
                y: (currentFrame.y - currentBuffer.y) * scaleY,
                width: currentFrame.width * scaleX,
                height: currentFrame.height * scaleY,
            };
        };
        if (!findWindowSurfaceActor(actor)) {
            this._waitForWindowGlassFirstFrame(actor);
            return;
        }
        const initial = geometry();
        if (!initial || !Object.values(initial).every(Number.isFinite)
                || initial.width <= 0 || initial.height <= 0) {
            this._windowGlassFailures.delete(actor);
            this._waitForWindowGlassFirstFrame(actor);
            return;
        }
        this._clearWindowGlassFirstFrameWait(actor);
        const originalOpacities = new Map();
        let blurActor;
        let blurEnabled = false;
        try {
            blurActor = new St.Widget({
                x: initial.x,
                y: initial.y,
                width: initial.width,
                height: initial.height,
                reactive: false,
                can_focus: false,
                style_class: 'localzet-window-blur',
            });
            if (blurAvailable) {
                try {
                    blurActor.add_effect_with_name('localzet-window-blur', new Shell.BlurEffect({
                        mode: backgroundMode,
                        radius: 14,
                    }));
                    blurEnabled = true;
                } catch (error) {
                    console.warn('Localzet Shell: background blur unavailable: ' + error);
                }
            }
            if (!blurEnabled) {
                blurActor.remove_style_class_name('localzet-window-blur');
                blurActor.add_style_class_name('localzet-window-fallback');
                this._setWindowFallbackTheme(blurActor, fallbackTheme);
            }
            // The blur must sit below MetaSurfaceActor to affect the wallpaper behind GTK.
            actor.insert_child_at_index(blurActor, 0);
            if (blurEnabled)
                setGlassSurfaceOpacity(actor, originalOpacities);
        } catch (error) {
            blurActor?.destroy();
            this._windowGlassFailures.set(actor, {
                reason: 'blur-actor-creation-failed',
                error: String(error),
            });
            console.warn('Localzet Shell: window blur unavailable: ' + error);
            return;
        }
        const resize = () => {
            const bounds = geometry();
            blurActor.set_position(bounds.x, bounds.y);
            blurActor.set_size(bounds.width, bounds.height);
        };
        const widthChanged = actor.connect('notify::width', resize);
        const heightChanged = actor.connect('notify::height', resize);
        const windowResized = window.connect('size-changed', resize);
        const childAdded = actor.connect('child-added', () =>
            setGlassSurfaceOpacity(actor, originalOpacities));
        const firstFrame = actor.connect('first-frame', () => {
            if (blurEnabled)
                setGlassSurfaceOpacity(actor, originalOpacities);
            resize();
        });
        const destroyed = actor.connect('destroy', () => {
            if (childAdded)
                actor.disconnect(childAdded);
            if (firstFrame)
                actor.disconnect(firstFrame);
            window.disconnect(windowResized);
            restoreGlassSurfaceOpacity(originalOpacities);
            this._windowGlassActors.delete(actor);
            this._windowGlassFailures.delete(actor);
        });
        this._windowGlassActors.set(actor, {
            blurActor,
            fallback: !blurEnabled,
            fallbackTheme: blurEnabled ? null : fallbackTheme,
            destroyed,
            widthChanged,
            heightChanged,
            window,
            windowResized,
            childAdded,
            firstFrame,
            originalOpacities,
        });
        this._windowGlassFailures.delete(actor);
    }

    _detachWindowGlass(actor, glass) {
        for (const signal of [glass.destroyed, glass.widthChanged, glass.heightChanged, glass.childAdded, glass.firstFrame]) {
            if (signal)
                actor.disconnect(signal);
        }
        if (glass.windowResized)
            glass.window.disconnect(glass.windowResized);
        restoreGlassSurfaceOpacity(glass.originalOpacities);
        glass.blurActor.destroy();
        this._windowGlassFailures.delete(actor);
    }

    _waitForWindowGlassFirstFrame(actor) {
        if (this._windowGlassFirstFrames.has(actor))
            return;
        const pending = {};
        pending.firstFrame = actor.connect('first-frame', () => {
            this._clearWindowGlassFirstFrameWait(actor);
            this._attachWindowGlass(actor);
        });
        pending.destroyed = actor.connect('destroy', () => {
            this._clearWindowGlassFirstFrameWait(actor);
            this._windowGlassFailures.delete(actor);
        });
        this._windowGlassFirstFrames.set(actor, pending);
    }

    _clearWindowGlassFirstFrameWait(actor) {
        const pending = this._windowGlassFirstFrames.get(actor);
        if (!pending)
            return;
        this._windowGlassFirstFrames.delete(actor);
        for (const signal of [pending.firstFrame, pending.destroyed]) {
            try {
                actor.disconnect(signal);
            } catch (_error) {
                // The actor may already be destroyed while the extension disables.
            }
        }
    }

    _syncWindowGlass() {
        if (!this._usesAuroraGtkTheme()) {
            for (const actor of this._windowGlassFirstFrames.keys())
                this._clearWindowGlassFirstFrameWait(actor);
            for (const [actor, glass] of this._windowGlassActors)
                this._detachWindowGlass(actor, glass);
            this._windowGlassActors.clear();
            return;
        }
        const fallbackTheme = this._auroraGtkThemeName();
        for (const [actor, glass] of this._windowGlassActors) {
            if (!glass.fallback || glass.fallbackTheme === fallbackTheme)
                continue;
            this._setWindowFallbackTheme(glass.blurActor, fallbackTheme);
            glass.fallbackTheme = fallbackTheme;
        }
        for (const actor of global.get_window_actors()) {
            if (this._isGlassWindow(actor.meta_window))
                this._attachWindowGlass(actor);
        }
    }

    _scheduleWindowGlass(window) {
        if (!this._usesAuroraGtkTheme())
            return;
        let attempts = 0;
        let source = 0;
        source = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 100, () => {
            if (!this._usesAuroraGtkTheme()) {
                this._windowGlassSources.delete(source);
                return GLib.SOURCE_REMOVE;
            }
            const actor = global.get_window_actors().find(
                candidate => candidate.meta_window === window,
            );
            if (actor && this._isGlassWindow(window)) {
                this._attachWindowGlass(actor);
                if (this._windowGlassActors.has(actor)
                        || this._windowGlassFailures.has(actor)) {
                    this._windowGlassSources.delete(source);
                    return GLib.SOURCE_REMOVE;
                }
            }
            attempts++;
            if (attempts >= 20) {
                this._windowGlassSources.delete(source);
                return GLib.SOURCE_REMOVE;
            }
            return GLib.SOURCE_CONTINUE;
        });
        this._windowGlassSources.add(source);
    }
}
