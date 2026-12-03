import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Pango from 'gi://Pango';
import Shell from 'gi://Shell';
import St from 'gi://St';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import {
    desktopEntryAppId,
    mediaDisplayState,
    selectActivePlayer,
    sourceMenuEntries,
} from './media-player-selection.mjs';

const MPRIS_PREFIX = 'org.mpris.MediaPlayer2.';
const MPRIS_PATH = '/org/mpris/MediaPlayer2';
const MPRIS_ROOT = 'org.mpris.MediaPlayer2';
const MPRIS_PLAYER = 'org.mpris.MediaPlayer2.Player';
const DBUS_PROPERTIES = 'org.freedesktop.DBus.Properties';
const DBUS_NAME = 'org.freedesktop.DBus';
const DBUS_PATH = '/org/freedesktop/DBus';
const DBUS_INTERFACE = 'org.freedesktop.DBus';
const CALL_TIMEOUT_MS = 2500;

function unpack(value) {
    return value instanceof GLib.Variant ? value.deep_unpack() : value;
}

function cached(proxy, name) {
    return unpack(proxy.get_cached_property(name));
}

function metadataString(metadata, name) {
    const value = unpack(metadata?.[name]);
    return typeof value === 'string' ? value.trim() : '';
}

function trackDetails(proxy) {
    const metadata = cached(proxy, 'Metadata');
    const title = metadataString(metadata, 'xesam:title');
    const rawArtists = unpack(metadata?.['xesam:artist']);
    const artist = Array.isArray(rawArtists)
        ? rawArtists.filter(value => typeof value === 'string').join(', ')
        : typeof rawArtists === 'string' ? rawArtists : '';

    return {title, artist: artist.trim()};
}

function playerPriority(player) {
    const status = cached(player.proxy, 'PlaybackStatus');
    if (status === 'Playing')
        return 0;
    if (status === 'Paused')
        return 1;
    return 2;
}

export class MediaCapsule {
    constructor() {
        this._destroyed = false;
        this._inOverview = Main.overview.visible;
        this._players = new Map();
        this._pendingPlayers = new Set();
        this._activePlayer = null;
        this._preferredPlayerName = null;
        this._sourceMenuSignature = '';

        this._button = new PanelMenu.Button(0.0, 'Localzet Media', false);
        this._button.add_style_class_name('localzet-media-capsule');
        this._button.accessible_name = 'Управление воспроизведением';

        const content = new St.BoxLayout({
            style_class: 'localzet-media-content',
            vertical: false,
            y_align: Clutter.ActorAlign.CENTER,
        });
        this._panelContent = content;
        this._panelIconDesktopId = null;
        this._panelIconResolved = false;
        this._panelIcon = new St.Icon({
            icon_name: 'audio-x-generic-symbolic',
            style_class: 'system-status-icon localzet-media-icon',
        });
        this._panelLabel = new St.Label({
            text: '',
            y_align: Clutter.ActorAlign.CENTER,
            style_class: 'localzet-media-label',
        });
        this._panelLabel.clutter_text.set_ellipsize(Pango.EllipsizeMode.END);
        this._panelLabel.set_width(124);
        content.add_child(this._panelIcon);
        content.add_child(this._panelLabel);
        this._button.add_child(content);
        this._button.visible = false;

        const islandBlurMode = Shell.BlurMode?.BACKGROUND;
        if (typeof Shell.BlurEffect === 'function' && islandBlurMode !== undefined) {
            try {
                this._button.add_effect_with_name(
                    'localzet-media-island-blur',
                    new Shell.BlurEffect({mode: islandBlurMode, radius: 14}),
                );
            } catch (error) {
                console.debug('Localzet Media: island blur unavailable: ' + error);
            }
        }
        this._monitorsChanged = Main.layoutManager.connect(
            'monitors-changed', () => this._place(),
        );
        this._overviewShowing = Main.overview.connect(
            'showing', () => {
                this._inOverview = true;
                this._button?.hide();
            },
        );
        this._overviewHidden = Main.overview.connect(
            'hidden', () => {
                this._inOverview = false;
                this._button.visible = Boolean(this._activePlayer);
            },
        );
        Main.layoutManager.addChrome(this._button, {
            affectsStruts: false,
            trackFullscreen: true,
        });
        this._place();

        this._buildMenu();
        this._button.menu.box.add_style_class_name('localzet-media-menu');
        const backgroundMode = Shell.BlurMode?.BACKGROUND;
        if (typeof Shell.BlurEffect === 'function' && backgroundMode !== undefined) {
            try {
                this._button.menu.box.add_effect_with_name(
                    'localzet-media-menu-blur',
                    new Shell.BlurEffect({mode: backgroundMode, radius: 16}),
                );
            } catch (error) {
                console.debug('Localzet Media: popup blur unavailable: ' + error);
            }
        }
        this._nameOwnerSignal = Gio.DBus.session.signal_subscribe(
            DBUS_NAME,
            DBUS_INTERFACE,
            'NameOwnerChanged',
            DBUS_PATH,
            null,
            Gio.DBusSignalFlags.NONE,
            (_connection, _sender, _path, _interface, _signal, parameters) => {
                const [name, _oldOwner, newOwner] = parameters.deep_unpack();
                if (!name.startsWith(MPRIS_PREFIX))
                    return;
                if (newOwner)
                    this._discoverPlayer(name);
                else
                    this._removePlayer(name);
            },
        );

        this._listPlayers();
    }

    _buildMenu() {
        this._sourceItem = new PopupMenu.PopupSubMenuMenuItem('', false);
        this._sourceItem.add_style_class_name('localzet-media-source');
        this._sourceItem.visible = false;
        this._button.menu.addMenuItem(this._sourceItem);

        this._titleItem = new PopupMenu.PopupMenuItem('', {
            reactive: false,
            can_focus: false,
        });
        this._titleItem.add_style_class_name('localzet-media-title');
        this._button.menu.addMenuItem(this._titleItem);

        this._artistItem = new PopupMenu.PopupMenuItem('', {
            reactive: false,
            can_focus: false,
        });
        this._artistItem.add_style_class_name('localzet-media-artist');
        this._button.menu.addMenuItem(this._artistItem);

        this._button.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());

        const controls = new PopupMenu.PopupBaseMenuItem({
            activate: false,
            can_focus: false,
            style_class: 'localzet-media-controls',
        });
        this._previousButton = this._controlButton(
            'media-skip-backward-symbolic', 'Предыдущий трек', 'Previous',
        );
        this._playPauseButton = this._controlButton(
            'media-playback-start-symbolic', 'Воспроизвести', 'PlayPause',
        );
        this._nextButton = this._controlButton(
            'media-skip-forward-symbolic', 'Следующий трек', 'Next',
        );
        controls.add_child(this._previousButton);
        controls.add_child(this._playPauseButton);
        controls.add_child(this._nextButton);
        this._button.menu.addMenuItem(controls);
        this._button.menu.connect('open-state-changed', (_menu, open) => {
            if (open)
                this._refresh();
        });
    }

    _controlButton(iconName, accessibleName, method) {
        const button = new St.Button({
            style_class: 'localzet-media-control',
            can_focus: true,
            track_hover: true,
            reactive: false,
            child: new St.Icon({icon_name: iconName}),
        });
        button.accessible_name = accessibleName;
        button.connect('clicked', () => this._callPlayer(method));
        return button;
    }

    _listPlayers() {
        Gio.DBus.session.call(
            DBUS_NAME,
            DBUS_PATH,
            DBUS_INTERFACE,
            'ListNames',
            null,
            new GLib.VariantType('(as)'),
            Gio.DBusCallFlags.NONE,
            CALL_TIMEOUT_MS,
            null,
            (connection, result) => {
                if (this._destroyed)
                    return;
                try {
                    const [names] = connection.call_finish(result).deep_unpack();
                    for (const name of names) {
                        if (name.startsWith(MPRIS_PREFIX))
                            this._discoverPlayer(name);
                    }
                } catch (error) {
                    console.debug('Localzet Media: cannot list MPRIS players: ' + error);
                }
            },
        );
    }

    _discoverPlayer(name) {
        if (this._destroyed || this._players.has(name) || this._pendingPlayers.has(name))
            return;
        this._pendingPlayers.add(name);

        Gio.DBusProxy.new(
            Gio.DBus.session,
            Gio.DBusProxyFlags.DO_NOT_AUTO_START,
            null,
            name,
            MPRIS_PATH,
            MPRIS_PLAYER,
            null,
            (connection, result) => {
                this._pendingPlayers.delete(name);
                if (this._destroyed)
                    return;

                let proxy;
                try {
                    proxy = Gio.DBusProxy.new_finish(result);
                } catch (error) {
                    console.debug(`Localzet Media: cannot connect to ${name}: ${error}`);
                    return;
                }
                if (!proxy.get_name_owner())
                    return;

                const changedSignal = proxy.connect(
                    'g-properties-changed', () => this._refresh(),
                );
                const ownerSignal = proxy.connect(
                    'notify::g-name-owner', () => {
                        if (!proxy.get_name_owner())
                            this._removePlayer(name, proxy);
                        else
                            this._refresh();
                    },
                );
                const player = {
                    proxy,
                    changedSignal,
                    ownerSignal,
                    identity: '',
                };
                this._players.set(name, player);
                this._readPlayerIdentity(name, player);
                this._readPlayerDesktopEntry(name, player);
                this._refresh();
            },
        );
    }

    _readPlayerIdentity(name, player) {
        Gio.DBus.session.call(
            name,
            MPRIS_PATH,
            DBUS_PROPERTIES,
            'Get',
            new GLib.Variant('(ss)', [MPRIS_ROOT, 'Identity']),
            new GLib.VariantType('(v)'),
            Gio.DBusCallFlags.NO_AUTO_START,
            CALL_TIMEOUT_MS,
            null,
            (connection, result) => {
                if (this._destroyed || this._players.get(name) !== player)
                    return;
                try {
                    const [value] = connection.call_finish(result).deep_unpack();
                    const identity = unpack(value);
                    if (typeof identity !== 'string' || !identity.trim())
                        return;
                    player.identity = identity.trim();
                    this._refresh();
                } catch (error) {
                    console.debug(`Localzet Media: cannot read player identity: ${error}`);
                }
            },
        );
    }

    _readPlayerDesktopEntry(name, player) {
        Gio.DBus.session.call(
            name,
            MPRIS_PATH,
            DBUS_PROPERTIES,
            'Get',
            new GLib.Variant('(ss)', [MPRIS_ROOT, 'DesktopEntry']),
            new GLib.VariantType('(v)'),
            Gio.DBusCallFlags.NO_AUTO_START,
            CALL_TIMEOUT_MS,
            null,
            (connection, result) => {
                if (this._destroyed || this._players.get(name) !== player)
                    return;
                try {
                    const [value] = connection.call_finish(result).deep_unpack();
                    const desktopEntry = unpack(value);
                    if (typeof desktopEntry !== 'string')
                        return;
                    player.desktopEntry = desktopEntry;
                    this._refresh();
                } catch (error) {
                    console.debug(`Localzet Media: cannot read player desktop entry: ${error}`);
                }
            },
        );
    }

    _setPlayerIcon(desktopId) {
        if (this._panelIconDesktopId === desktopId)
            return;

        this._panelIconDesktopId = desktopId;
        let icon = null;
        if (desktopId) {
            try {
                const app = Shell.AppSystem.get_default().lookup_app(desktopId);
                icon = app?.create_icon_texture(16) ?? null;
            } catch (error) {
                console.debug(`Localzet Media: cannot load player icon: ${error}`);
            }
        }
        this._panelIconResolved = Boolean(icon);
        if (!icon) {
            icon = new St.Icon({
                icon_name: 'audio-x-generic-symbolic',
                style_class: 'system-status-icon localzet-media-icon',
            });
        } else {
            icon.add_style_class_name('localzet-media-icon');
        }

        const previousIcon = this._panelIcon;
        this._panelContent.remove_child(previousIcon);
        this._panelContent.insert_child_at_index(icon, 0);
        previousIcon.destroy();
        this._panelIcon = icon;
    }

    _removePlayer(name, expectedProxy = null) {
        const player = this._players.get(name);
        if (!player || (expectedProxy && player.proxy !== expectedProxy))
            return;

        player.proxy.disconnect(player.changedSignal);
        player.proxy.disconnect(player.ownerSignal);
        this._players.delete(name);
        if (this._preferredPlayerName === name)
            this._preferredPlayerName = null;
        this._refresh();
    }

    _updateSourceMenu(candidates, active) {
        this._sourceItem.visible = candidates.length > 1;
        this._sourceItem.label.text = active?.displayName || 'Медиаплеер';

        const signature = candidates
            .map(player => `${player.name}\u0000${player.identity}`)
            .join('\u0001') + `\u0002${active?.name || ''}`;
        if (signature === this._sourceMenuSignature)
            return;

        this._sourceMenuSignature = signature;
        this._sourceItem.menu.removeAll();
        if (candidates.length < 2)
            return;

        for (const entry of sourceMenuEntries(candidates, active.name)) {
            this._sourceItem.menu.addAction(entry.label, () => {
                this._preferredPlayerName = entry.name;
                this._refresh();
            });
        }
    }

    _refresh() {
        if (this._destroyed)
            return;

        const candidates = [...this._players.entries()]
            .map(([name, player]) => ({
                name,
                ...player,
                ...trackDetails(player.proxy),
                displayName: player.identity || name.slice(MPRIS_PREFIX.length),
                serviceLabel: name.slice(MPRIS_PREFIX.length),
            }))
            .filter(player => {
                const status = cached(player.proxy, 'PlaybackStatus');
                return status === 'Playing' || status === 'Paused';
            })
            .sort((left, right) => {
                const priorityDelta = playerPriority(left) - playerPriority(right);
                return priorityDelta || left.name.localeCompare(right.name);
            });
        const selection = selectActivePlayer(candidates, this._preferredPlayerName);
        const active = selection.active;
        this._preferredPlayerName = selection.preferredName;
        this._activePlayer = active;
        this._updateSourceMenu(candidates, active);
        this._button.visible = Boolean(active) && !this._inOverview;
        this._place();

        if (!active) {
            this._setPlayerIcon(null);
            this._button.accessible_name = 'Нет активного воспроизведения';
            this._panelLabel.text = '';
            if (this._button.menu.isOpen)
                this._button.menu.close();
            return;
        }

        const status = cached(active.proxy, 'PlaybackStatus');
        const display = mediaDisplayState(active);
        this._setPlayerIcon(desktopEntryAppId(active.desktopEntry));
        const title = display.title;
        this._panelLabel.text = title;
        this._button.accessible_name = `Сейчас воспроизводится: ${title}`;
        this._sourceItem.label.text = display.source;
        this._titleItem.label.text = title;
        this._artistItem.label.text = display.artist;
        this._artistItem.visible = display.showArtist;

        const playPauseIcon = this._playPauseButton.child;
        const canControl = Boolean(cached(active.proxy, 'CanControl'));
        playPauseIcon.icon_name = status === 'Playing'
            ? 'media-playback-pause-symbolic'
            : 'media-playback-start-symbolic';
        this._playPauseButton.accessible_name = status === 'Playing'
            ? 'Пауза' : 'Воспроизвести';
        this._playPauseButton.reactive = canControl && Boolean(
            status === 'Playing'
                ? cached(active.proxy, 'CanPause')
                : cached(active.proxy, 'CanPlay'),
        );
        this._previousButton.reactive = canControl
            && Boolean(cached(active.proxy, 'CanGoPrevious'));
        this._nextButton.reactive = canControl
            && Boolean(cached(active.proxy, 'CanGoNext'));
    }

    _place() {
        if (!this._button)
            return;
        const monitor = Main.layoutManager.primaryMonitor;
        if (!monitor)
            return;

        const [, preferredWidth] = this._button.get_preferred_width(-1);
        const width = Math.min(
            Math.max(1, monitor.width - 24),
            Math.max(150, Math.ceil(preferredWidth)),
        );
        this._button.set_width(width);
        this._button.set_position(
            monitor.x + Math.round((monitor.width - width) / 2),
            monitor.y + Main.panel.height + 8,
        );
    }

    _canCall(method, active = this._activePlayer) {
        if (!active || !cached(active.proxy, 'CanControl'))
            return false;

        switch (method) {
        case 'Previous':
            return Boolean(cached(active.proxy, 'CanGoPrevious'));
        case 'Next':
            return Boolean(cached(active.proxy, 'CanGoNext'));
        case 'PlayPause':
            return cached(active.proxy, 'PlaybackStatus') === 'Playing'
                ? Boolean(cached(active.proxy, 'CanPause'))
                : Boolean(cached(active.proxy, 'CanPlay'));
        default:
            return false;
        }
    }

    controlState() {
        if (!this._activePlayer)
            return null;
        return {
            canControl: Boolean(cached(this._activePlayer.proxy, 'CanControl')),
            previous: this._previousButton.reactive,
            playPause: this._playPauseButton.reactive,
            next: this._nextButton.reactive,
            identity: this._activePlayer.identity,
            playerDesktopId: this._panelIconDesktopId,
            playerIconResolved: this._panelIconResolved,
            playbackStatus: cached(this._activePlayer.proxy, 'PlaybackStatus'),
            title: this._activePlayer.title,
            playPauseIcon: this._playPauseButton.child.icon_name,
        };
    }

    islandState() {
        return {
            visible: this._button.visible,
            title: this._panelLabel.text,
            accessibleName: this._button.accessible_name,
        };
    }

    activateControl(control) {
        const buttons = {
            pause: this._playPauseButton,
            play: this._playPauseButton,
            next: this._nextButton,
            previous: this._previousButton,
        };
        const button = buttons[control];
        if (!button?.reactive || this._destroyed)
            return false;
        button.emit('clicked', null);
        return true;
    }

    _callPlayer(method) {
        const active = this._activePlayer;
        if (this._destroyed || !this._canCall(method, active))
            return;
        active.proxy.call(
            method,
            null,
            Gio.DBusCallFlags.NONE,
            CALL_TIMEOUT_MS,
            null,
            (proxy, result) => {
                if (this._destroyed)
                    return;
                try {
                    proxy.call_finish(result);
                } catch (error) {
                    console.debug(`Localzet Media: ${method} failed: ${error}`);
                }
            },
        );
    }

    open() {
        if (!this._activePlayer || this._destroyed)
            return false;
        this._button.menu.open();
        return this._button.menu.isOpen === true;
    }

    get menu() {
        return this._button?.menu ?? null;
    }

    destroy() {
        if (this._destroyed)
            return;
        this._destroyed = true;

        if (this._nameOwnerSignal) {
            Gio.DBus.session.signal_unsubscribe(this._nameOwnerSignal);
            this._nameOwnerSignal = 0;
        }
        for (const player of this._players.values()) {
            player.proxy.disconnect(player.changedSignal);
            player.proxy.disconnect(player.ownerSignal);
        }
        this._players.clear();
        this._pendingPlayers.clear();
        this._activePlayer = null;
        this._preferredPlayerName = null;
        if (this._monitorsChanged) {
            Main.layoutManager.disconnect(this._monitorsChanged);
            this._monitorsChanged = 0;
        }
        if (this._overviewShowing) {
            Main.overview.disconnect(this._overviewShowing);
            this._overviewShowing = 0;
        }
        if (this._overviewHidden) {
            Main.overview.disconnect(this._overviewHidden);
            this._overviewHidden = 0;
        }
        this._button.remove_effect_by_name('localzet-media-island-blur');
        Main.layoutManager.removeChrome(this._button);
        this._button.destroy();
        this._button = null;
    }
}
