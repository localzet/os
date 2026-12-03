export function desktopEntryAppId(desktopEntry) {
    if (typeof desktopEntry !== 'string'
        || desktopEntry.length === 0
        || desktopEntry.length > 255
        || !/^[A-Za-z0-9][A-Za-z0-9._-]*$/.test(desktopEntry)) {
        return null;
    }

    return `${desktopEntry}.desktop`;
}

export function selectActivePlayer(candidates, preferredName) {
    const preferred = preferredName
        ? candidates.find(player => player.name === preferredName)
        : null;
    if (preferred)
        return {active: preferred, preferredName};

    return {active: candidates[0] || null, preferredName: null};
}

export function sourceMenuEntries(candidates, activeName) {
    const identityCounts = new Map();
    for (const player of candidates) {
        const label = player.displayName || player.identity || player.name;
        identityCounts.set(label, (identityCounts.get(label) || 0) + 1);
    }

    return candidates.map(player => {
        let label = player.displayName || player.identity || player.name;
        if (identityCounts.get(label) > 1)
            label += ` (${player.serviceLabel || player.name})`;
        const active = player.name === activeName;
        return {name: player.name, label: active ? `✓ ${label}` : label, active};
    });
}

export function mediaDisplayState(player) {
    const title = player.title || player.artist || player.displayName || 'Воспроизведение';
    return {
        title,
        source: player.displayName || 'Медиаплеер',
        artist: player.artist || ' ',
        showArtist: Boolean(player.artist && player.artist !== title),
    };
}
