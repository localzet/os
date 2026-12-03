import assert from 'node:assert/strict';
import test from 'node:test';

import {
    desktopEntryAppId,
    mediaDisplayState,
    selectActivePlayer,
    sourceMenuEntries,
} from '../extensions/localzet-shell@localzet.com/media-player-selection.mjs';

const playing = {name: 'org.mpris.MediaPlayer2.browser', identity: 'Browser'};
const paused = {name: 'org.mpris.MediaPlayer2.music', identity: 'Music'};

test('MPRIS desktop entries map to installed desktop IDs safely', () => {
    assert.equal(desktopEntryAppId('org.gnome.Music'), 'org.gnome.Music.desktop');
    assert.equal(desktopEntryAppId('localzet-test-player'), 'localzet-test-player.desktop');
    for (const invalid of ['', '../outside', 'music/player', 'music\\player', 'has space', null])
        assert.equal(desktopEntryAppId(invalid), null);
    assert.equal(desktopEntryAppId('x'.repeat(256)), null);
});

test('empty source list clears selection', () => {
    assert.deepEqual(selectActivePlayer([], paused.name), {
        active: null,
        preferredName: null,
    });
    assert.deepEqual(sourceMenuEntries([], null), []);
});

test('single source is selected without a pinned preference', () => {
    assert.deepEqual(selectActivePlayer([playing], null), {
        active: playing,
        preferredName: null,
    });
    assert.deepEqual(sourceMenuEntries([playing], playing.name), [
        {name: playing.name, label: '✓ Browser', active: true},
    ]);
});

test('user-selected paused source stays active beside a playing source', () => {
    assert.deepEqual(selectActivePlayer([playing, paused], paused.name), {
        active: paused,
        preferredName: paused.name,
    });
});

test('multiple sources default to the priority-sorted first candidate', () => {
    assert.deepEqual(selectActivePlayer([playing, paused], null), {
        active: playing,
        preferredName: null,
    });
});

test('removed preferred source falls back to the priority-sorted active source', () => {
    assert.deepEqual(selectActivePlayer([playing], paused.name), {
        active: playing,
        preferredName: null,
    });
});

test('duplicate identities are disambiguated and the selected entry is marked', () => {
    const sameIdentity = [
        {name: 'org.mpris.MediaPlayer2.one', identity: 'Player', serviceLabel: 'one'},
        {name: 'org.mpris.MediaPlayer2.two', identity: 'Player', serviceLabel: 'two'},
    ];
    assert.deepEqual(sourceMenuEntries(sameIdentity, sameIdentity[1].name), [
        {
            name: sameIdentity[0].name,
            label: 'Player (one)',
            active: false,
        },
        {
            name: sameIdentity[1].name,
            label: '✓ Player (two)',
            active: true,
        },
    ]);
});

test('track changes leave source choices stable and update popup metadata', () => {
    const before = {...playing, title: 'Track one', artist: 'Artist'};
    const after = {...playing, title: 'Track two', artist: 'Artist'};
    assert.deepEqual(
        sourceMenuEntries([after], playing.name),
        sourceMenuEntries([before], playing.name),
    );
    assert.equal(mediaDisplayState(before).title, 'Track one');
    assert.equal(mediaDisplayState(after).title, 'Track two');
    assert.equal(mediaDisplayState(after).artist, 'Artist');
    assert.equal(mediaDisplayState(after).showArtist, true);
});
