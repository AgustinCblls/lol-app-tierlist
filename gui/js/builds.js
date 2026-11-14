// 2. Cargar Build de un Campeon
function loadBuild(champName, role = currentBuildRole) {
    document.getElementById('buildEmptyState').style.display = 'block';
    const roleLabel = role && role !== 'all' ? ` para ${role.toUpperCase()}` : '';
    document.getElementById('buildEmptyState').innerHTML = `<h3>Buscando build óptima para ${escapeHtml(champName)}${roleLabel}...</h3>`;
    document.getElementById('buildContent').style.display = 'none';

    if (!window.pywebview || !window.pywebview.api) return;

    window.pywebview.api.get_champion_build(champName, role).then(data => {
        if (!data || !data.most_popular) return;

        const pop = data.most_popular;
        currentLoadedBuild = {
            champion: data.champion,
            role: role,
            runes: pop.runes
        };

        document.getElementById('buildEmptyState').style.display = 'none';
        document.getElementById('buildContent').style.display = 'block';

        const displayRole = role && role !== 'all' ? ` (${role.toUpperCase()})` : '';
        document.getElementById('buildChampTitle').innerText = `${data.champion}${displayRole} - Runas Óptimas`;
        document.getElementById('buildWinrateBadge').innerText = `${pop.winrate}% WR (${pop.games.toLocaleString()} partidas)`;
        document.getElementById('buildGamesCount').innerText = `${pop.type}`;

        // Iconos de Data Dragon: runas, hechizos y objetos se reconocen aunque el juego esté en otro idioma
        const icons = data.icons || { perks: {}, styles: {}, spells: {} };
        const ddragonVer = data.ddragon_version || '14.21.1';
        const itemIcon = (id) => `https://ddragon.leagueoflegends.com/cdn/${ddragonVer}/img/item/${Number(id)}.png`;
        const iconImg = (url, cls) => url ? `<img class="${cls}" src="${escapeHtml(url)}" alt="" onerror="this.style.display='none'">` : '';
        const iconPill = (name, url, extraStyle = '') => `
            <span class="rune-pill icon-pill" style="${extraStyle}" title="${escapeHtml(name)}">
                ${iconImg(url, 'icon-pill-img')}
                ${escapeHtml(name)}
            </span>`;

        // Rama principal
        document.getElementById('priStyleTitle').innerHTML = `${iconImg(icons.styles[pop.runes.primary_style_id], 'style-title-icon')}Rama Principal: ${escapeHtml(pop.runes.primary_style_name)}`;
        document.getElementById('priRunesList').innerHTML = pop.runes.primary_runes.map(r => iconPill(r.name, icons.perks[r.id])).join('');

        // Rama secundaria
        document.getElementById('secStyleTitle').innerHTML = `${iconImg(icons.styles[pop.runes.sub_style_id], 'style-title-icon')}Rama Secundaria: ${escapeHtml(pop.runes.sub_style_name)}`;
        document.getElementById('secRunesList').innerHTML = pop.runes.secondary_runes.map(r => iconPill(r.name, icons.perks[r.id])).join('');

        // Shards
        document.getElementById('modRunesList').innerHTML = pop.runes.shards.map(s => iconPill(s.name, icons.perks[s.id])).join('');

        // Hechizos y habilidades
        document.getElementById('sumsList').innerHTML = pop.summoner_spells.map(s => iconPill(s.name, icons.spells[s.id])).join('');
        document.getElementById('skillsPill').innerText = `Maxeo: ${pop.skills.priority}`;

        // Items
        document.getElementById('startItemsList').innerHTML = pop.items.starting.map(i => iconPill(i.name, itemIcon(i.id))).join('');
        document.getElementById('coreItemsList').innerHTML = pop.items.core.map(i => iconPill(i.name, itemIcon(i.id), 'border-color: #2563eb;')).join('');
    }).catch(err => {
        document.getElementById('buildEmptyState').innerHTML = `<h3 style="color: #ef4444;">Error al cargar la build</h3><p>${escapeHtml(err)}</p>`;
    });

    // Consultar roles viables del campeón para indicar cuáles están disponibles
    if (window.pywebview.api.get_champion_roles) {
        window.pywebview.api.get_champion_roles(champName).then(roles => {
            const roleBtns = document.querySelectorAll('.build-role-btn');
            roleBtns.forEach(btn => {
                const r = btn.getAttribute('data-role');
                if (r === 'all') return;
                const isViable = roles.includes(r) || (r === 'mid' && roles.includes('middle')) || (r === 'adc' && roles.includes('bottom'));
                if (isViable) {
                    btn.style.opacity = '1';
                    btn.style.borderColor = 'rgba(56, 189, 248, 0.4)';
                } else {
                    btn.style.opacity = '0.6';
                    btn.style.borderColor = '#233045';
                }
            });
        });
    }
}
