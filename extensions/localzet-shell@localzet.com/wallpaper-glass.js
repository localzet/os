// Real wallpaper-only compositor glass. No screen/window capture or static blur image.
import Gio from 'gi://Gio';
import Meta from 'gi://Meta';
import GLib from 'gi://GLib';
import Shell from 'gi://Shell';
import St from 'gi://St';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

const WALLPAPER = '/usr/share/backgrounds/localzet/executive-dusk.jpg';
const EFFECT_NAME = 'localzet-wallpaper-background-blur';
const EFFECT_RADIUS = 28;
const EFFECT_BRIGHTNESS = 0.85;

export function wallpaperPath() {
    if (GLib.getenv('LOCALZET_EXPERIMENTAL_GLASS') === '1') {
        const test = GLib.getenv('LOCALZET_TEST_WALLPAPER');
        if (test && /^\/[A-Za-z0-9_./-]+\/(?:executive-dusk\.jpg|blur-probe\.png)$/.test(test))
            return test;
    }
    return WALLPAPER;
}

export function wallpaperGlassUnavailableReason(background, settings, contrast, path) {
    // Every unsupported/accessibility state fails closed to the opaque style.
    if (GLib.getenv('LOCALZET_DISABLE_GLASS') === '1')
        return 'disabled';
    if (contrast.get_boolean('high-contrast'))
        return 'high-contrast';
    if (!settings.get_boolean('enable-animations'))
        return 'animations-disabled';
    if (Main.sessionMode.isLocked)
        return 'locked';
    if (Main.sessionMode.isGreeter)
        return 'greeter';
    if (Main.overview.visible)
        return 'overview';
    if (Main.layoutManager.monitors.length !== 1)
        return 'monitor-count';
    if (St.ThemeContext.get_for_stage(global.stage).scale_factor !== 1)
        return 'scale-factor';

    const dark = settings.get_string('color-scheme') === 'prefer-dark';
    const uri = background.get_string(dark ? 'picture-uri-dark' : 'picture-uri');
    if (uri !== Gio.File.new_for_path(path).get_uri())
        return 'wallpaper-uri';
    if (background.get_string('picture-options') !== 'zoom')
        return 'wallpaper-crop';
    if (!GLib.file_test(path, GLib.FileTest.IS_REGULAR))
        return 'wallpaper-missing';

    // Count only; never log window titles, application names or other content.
    const visibleWindows = global.workspace_manager.get_active_workspace().list_windows()
        .filter(w => !w.minimized && w.showing_on_its_workspace());
    if (visibleWindows.length)
        return 'visible-windows:' + visibleWindows.length;
    if (!Main.layoutManager.primaryMonitor)
        return 'no-primary-monitor';
    return null;
}

export function wallpaperGlassAvailable(background, settings, contrast, path) {
    return wallpaperGlassUnavailableReason(background, settings, contrast, path) === null;
}

export function hasStageAllocation(actor) {
    return !!actor && actor.get_stage() !== null && actor.is_mapped() &&
        actor.get_width() > 0 && actor.get_height() > 0;
}

export class WallpaperGlass {
    constructor(menu, surface = 'launcher') {
        this._menu = menu;
        this._surface = surface;
        this._effect = null;
        this._effectActor = null;
        this._idle = 0;
        this._disposed = false;
        this._lastFallbackReason = null;
        this._allocationSignals = [];
        this._allocationTimeout = 0;
        // The desktop wallpaper lives inside global.window_group, itself a
        // child of Main.uiGroup. A stage sibling below uiGroup is behind the
        // wallpaper and can only tint it. Put this non-reactive backdrop just
        // above window_group, but below the native panel, dock and popup chrome.
        this._backdrop = new St.Widget({
            style_class: 'localzet-wallpaper-glass-backdrop',
            reactive: false, can_focus: false, visible: false,
        });
        // Main.uiGroup owns this actor and can destroy it before PopupMenu's
        // destroy signal during session teardown. Clear the JS reference from
        // the actor's own destroy signal so _dispose never touches a disposed
        // Clutter object.
        this._backdropDestroyId = this._backdrop.connect('destroy', () => {
            this._backdrop = null;
            this._effect = null;
            this._effectActor = null;
            this._backdropDestroyId = 0;
        });
        // GNOME Shell keeps the real wallpaper in the first Meta.BackgroundGroup
        // child of Meta.WindowGroup. Insert immediately above that group, but
        // below every window actor. BACKGROUND blur therefore samples only the
        // wallpaper; it never reads application-window pixels.
        const backgroundGroup = global.window_group.get_first_child();
        this._stackingSupported = !!Main.uiGroup &&
            global.window_group.get_parent() === Main.uiGroup &&
            backgroundGroup instanceof Meta.BackgroundGroup &&
            backgroundGroup.get_parent() === global.window_group;
        if (this._stackingSupported) {
            global.window_group.insert_child_above(this._backdrop, backgroundGroup);
            console.log('Localzet Glass: backdrop layer=window_group-above-background');
        } else {
            this._backdrop.destroy();
            this._backdrop = null;
            console.warn('Localzet Glass: opaque fallback; unsupported GNOME stage hierarchy');
        }
        this._background = new Gio.Settings({schema_id: 'org.gnome.desktop.background'});
        this._interface = new Gio.Settings({schema_id: 'org.gnome.desktop.interface'});
        this._contrast = new Gio.Settings({schema_id: 'org.gnome.desktop.a11y.interface'});
        this._path = wallpaperPath();
        this._signals = [];
        const watch = (object, name) => {
            this._signals.push([object, object.connect(name, () => this._schedule())]);
        };
        watch(this._background, 'changed');
        watch(this._interface, 'changed::color-scheme');
        watch(this._interface, 'changed::enable-animations');
        watch(this._contrast, 'changed::high-contrast');
        watch(Main.layoutManager, 'monitors-changed');
        watch(global.display, 'window-created');
        watch(global.display, 'notify::focus-window');
        watch(global.workspace_manager, 'active-workspace-changed');
        watch(Main.overview, 'showing');
        watch(Main.overview, 'hidden');
        watch(Main.sessionMode, 'updated');
        this._open = menu.connect('open-state-changed', (_menu, open) => {
            if (open)
                this._schedule();
            else
                this.clear();
        });
        // PopupMenu actors may be destroyed independently during Shell
        // teardown. Their destroy signals own disposal; never call methods on
        // a Clutter actor after it has started destruction.
        this._actorDestroyId = menu.actor.connect('destroy', () => this._dispose());
        this._boxDestroyId = menu.box?.connect('destroy', () => this._dispose()) ?? 0;
    }

    _dispose() {
        if (this._disposed)
            return;
        this._disposed = true;
        if (this._idle) {
            GLib.source_remove(this._idle);
            this._idle = 0;
        }
        if (this._allocationTimeout) {
            GLib.source_remove(this._allocationTimeout);
            this._allocationTimeout = 0;
        }
        // The PopupMenu is being destroyed, but the stage-level backdrop is
        // ours and must be removed explicitly.
        this._allocationSignals = [];
        if (this._effect && this._backdrop)
            this._backdrop.remove_effect(this._effect);
        this._effect = null;
        this._effectActor = null;
        this._backdrop?.destroy();
        this._backdrop = null;
    }

    _schedule() {
        if (this._disposed)
            return;
        // Remove the effect while the new display state is evaluated.
        this.clear();
        if (!this._menu.isOpen)
            return;
        this._idle = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 120, () => {
            this._idle = 0;
            this._refresh();
            return GLib.SOURCE_REMOVE;
        });
    }

    _refresh() {
        if (this._disposed || !this._backdrop || !this._stackingSupported || !this._menu.isOpen) {
            this._clearAllocationWait();
            this._restore();
            return;
        }
        const reason = wallpaperGlassUnavailableReason(
            this._background, this._interface, this._contrast, this._path);
        if (reason) {
            if (this._lastFallbackReason !== reason)
                console.log('Localzet Glass: opaque fallback ' + this._surface + ' reason=' + reason);
            this._lastFallbackReason = reason;
            this._clearAllocationWait();
            this._restore();
            return;
        }
        this._lastFallbackReason = null;
        if (this._effect)
            return;

        // The backdrop is a child of window_group immediately above its
        // Meta.BackgroundGroup, so BACKGROUND samples the wallpaper in the same
        // paint context and remains below all window actors and native chrome.
        // GNOME 50 Quick Settings can keep PopupMenu.actor at 0x0 while
        // its visible content box is already mapped and allocated. Use the
        // actual content actor when available; the shell actor remains the
        // fallback for menu implementations that allocate it directly.
        const target = hasStageAllocation(this._menu.box) ? this._menu.box : this._menu.actor;
        if (!hasStageAllocation(target)) {
            this._waitForAllocation();
            return;
        }
        const [x, y] = target.get_transformed_position();
        const [width, height] = target.get_transformed_size();
        if (width <= 0 || height <= 0) {
            this._waitForAllocation();
            return;
        }
        const effectActor = this._backdrop;
        const parent = effectActor.get_parent();
        // Meta.WindowGroup is a Clutter group and intentionally has a
        // zero-sized allocation in Mutter 50. Its children still use the
        // group's local coordinate space. Derive scale from the actor transform,
        // never from transformed-size / allocation-size (0 / 0).
        // Main.uiGroup is the identity stage container in this supported
        // hierarchy; if Mutter changes that contract, fail closed to opacity.
        const [parentX, parentY] = parent.get_transformed_position();
        const [scaleX, scaleY] = parent.get_scale();
        const [uiScaleX, uiScaleY] = Main.uiGroup.get_scale();
        const [localParentWidth, localParentHeight] = parent.get_size();
        const uiRotation = Math.abs(Main.uiGroup.rotation_angle_x) > 0.01 ||
            Math.abs(Main.uiGroup.rotation_angle_y) > 0.01 ||
            Math.abs(Main.uiGroup.rotation_angle_z) > 0.01;
        if (![parentX, parentY, scaleX, scaleY, uiScaleX, uiScaleY].every(Number.isFinite) ||
            scaleX <= 0 || scaleY <= 0 ||
            Math.abs(uiScaleX - 1) > 0.01 || Math.abs(uiScaleY - 1) > 0.01 ||
            uiRotation ||
            Math.abs(parent.rotation_angle_x) > 0.01 ||
            Math.abs(parent.rotation_angle_y) > 0.01 ||
            Math.abs(parent.rotation_angle_z) > 0.01) {
            this._restore();
            console.warn('Localzet Glass: opaque fallback ' + this._surface +
                ': unsupported backdrop transform ' + JSON.stringify({
                    parentX, parentY, scaleX, scaleY, uiScaleX, uiScaleY,
                    localParentWidth, localParentHeight, uiRotation,
                    rotationX: parent.rotation_angle_x,
                    rotationY: parent.rotation_angle_y,
                    rotationZ: parent.rotation_angle_z,
                }));
            return;
        }
        const localX = (x - parentX) / scaleX;
        const localY = (y - parentY) / scaleY;
        const localEndX = (x + width - parentX) / scaleX;
        const localEndY = (y + height - parentY) / scaleY;
        if (![localX, localY, localEndX, localEndY].every(Number.isFinite) ||
            localEndX <= localX || localEndY <= localY) {
            this._restore();
            console.warn('Localzet Glass: opaque fallback ' + this._surface + ': invalid backdrop geometry');
            return;
        }
        effectActor.set_position(localX, localY);
        effectActor.set_size(localEndX - localX, localEndY - localY);
        effectActor.show();
        if (!hasStageAllocation(effectActor)) {
            this._waitForAllocation();
            return;
        }

        try {
            const effect = new Shell.BlurEffect({
                name: EFFECT_NAME,
                radius: EFFECT_RADIUS,
                brightness: EFFECT_BRIGHTNESS,
                mode: Shell.BlurMode.BACKGROUND,
            });
            effectActor.add_effect_with_name(EFFECT_NAME, effect);
            effect.queue_repaint();
            this._effectActor = effectActor;
            this._effect = effect;
            this._menu.actor.add_style_class_name('localzet-wallpaper-glass');
            this._menu.box?.add_style_class_name('localzet-wallpaper-glass');
            const bounds = [x, y, width, height].map(Math.round).join(',');
            console.log('Localzet Glass: wallpaper compositor effect active ' + this._surface +
                ' mode=' + effect.get_mode() + ' radius=' + effect.get_radius() +
                ' bounds=' + bounds +
                ' allocated=' + Math.round(effectActor.get_width()) + 'x' +
                Math.round(effectActor.get_height()) + ' enabled=' + effect.get_enabled());
        } catch (error) {
            this._restore();
            console.warn('Localzet Glass: opaque fallback ' + this._surface + ': ' + error);
        }
    }

    _waitForAllocation() {
        if (this._disposed || this._allocationSignals.length)
            return;

        const retry = () => {
            if (this._disposed || !this._menu.isOpen) {
                this._clearAllocationWait();
                return;
            }
            const target = hasStageAllocation(this._menu.box) ? this._menu.box : this._menu.actor;
            if (hasStageAllocation(target) && hasStageAllocation(this._backdrop)) {
                this._clearAllocationWait();
                this._refresh();
            }
        };

        for (const actor of [this._menu.actor, this._menu.box, this._backdrop]) {
            if (!actor)
                continue;
            this._allocationSignals.push([actor, actor.connect('notify::allocation', retry)]);
        }
        this._allocationTimeout = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 10, () => {
            this._allocationTimeout = 0;
            this._clearAllocationWait();
            if (this._menu.isOpen && !this._effect) {
                const describe = actor => {
                    if (!actor) return 'missing';
                    try {
                        return [actor.get_stage() !== null, actor.is_mapped(),
                            Math.round(actor.get_width()), Math.round(actor.get_height())].join('/');
                    } catch (_) {
                        return 'disposed';
                    }
                };
                console.warn('Localzet Glass: allocation timeout; opaque fallback ' + this._surface +
                    ' actor=' + describe(this._menu.actor) +
                    ' box=' + describe(this._menu.box) +
                    ' backdrop=' + describe(this._backdrop));
            }
            return GLib.SOURCE_REMOVE;
        });
        retry();
    }

    _clearAllocationWait() {
        for (const [actor, id] of this._allocationSignals)
            actor.disconnect(id);
        this._allocationSignals = [];
        if (this._allocationTimeout) {
            GLib.source_remove(this._allocationTimeout);
            this._allocationTimeout = 0;
        }
    }

    clear() {
        if (this._disposed)
            return;
        if (this._idle) {
            GLib.source_remove(this._idle);
            this._idle = 0;
        }
        this._clearAllocationWait();
        this._restore();
    }

    _restore() {
        if (this._disposed)
            return;
        if (this._effect) {
            (this._effectActor ?? this._backdrop)?.remove_effect(this._effect);
            this._effect = null;
            this._effectActor = null;
        }
        this._backdrop?.hide();
        // Both PopupMenu actors carry the state so only the real menu surface
        // becomes transparent; the stage-level backdrop owns the tinted blur.
        this._menu.actor.remove_style_class_name('localzet-wallpaper-glass');
        this._menu.box?.remove_style_class_name('localzet-wallpaper-glass');
    }

    destroy() {
        if (!this._disposed)
            this.clear();
        try {
            this._menu.disconnect(this._open);
        } catch (_) {
            // The PopupMenu may already have been disposed by GNOME Shell.
        }
        if (!this._disposed) {
            this._menu.actor.disconnect(this._actorDestroyId);
            if (this._boxDestroyId && this._menu.box)
                this._menu.box.disconnect(this._boxDestroyId);
        }
        for (const [object, id] of this._signals) {
            try { object.disconnect(id); } catch (_) {}
        }
        this._signals = [];
        this._backdrop?.destroy();
        this._backdrop = null;
        this._disposed = true;
    }
}
