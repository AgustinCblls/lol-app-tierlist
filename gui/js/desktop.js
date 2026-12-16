// Navegación, portada y preferencias. Los datos de ejemplo viven exclusivamente en demoContent.
const desktop = { prefs: {favorites:{}, locale:'es_MX'}, profile:null, meta:null, catalog:{}, compact:false };
const byId = id => document.getElementById(id);
const api = () => window.pywebview?.api;
const glyphs = {
    crest:'M12 1 22 7v9l-10 7L2 16V7z M6 8l6 10 6-10-6 4z',
    menu:'M4 6h16M4 12h16M4 18h16', home:'M3 10 12 3l9 7v11h-6v-7H9v7H3z',
    tiers:'M3 20V10h5v10zM10 20V4h5v16zM17 20v-7h4v7z',
    layers:'m2 7 10-5 10 5-10 5z M2 12l10 5 10-5M2 17l10 5 10-5',
    swords:'M3 3h4l12 13-3 3L3 7z M14 19l5-5m-2 3 5 5M15 9l6-6v4l-4 4M9 15l-4 4m0-5 5 5m-4-2-4 5',
    live:'M2 12h5l3-9 4 18 3-9h5', chart:'M3 3v18h18M6 15l5-6 4 3 6-8',
    user:'M16 8a4 4 0 1 1-8 0 4 4 0 0 1 8 0M4 21v-2a8 6 0 0 1 16 0v2',
    play:'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M10 8l6 4-6 4z',
    settings:'M10 2h4l1 3 3 1 3 1 1 4-2 2v2l1 3-4 3-3-1-2 2-4-1-1-3-4-1-1-4 2-2V8l3-3 2 1zM16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0',
    compact:'M9 3v6H3m12-6v6h6M9 21v-6H3m12 6v-6h6',
    search:'M17 10a7 7 0 1 1-14 0 7 7 0 0 1 14 0M15 15l6 6', arrow:'M4 12h16m-6-6 6 6-6 6',
    star:'M12 2l3 7 7 1-5 5 1 7-6-4-6 4 1-7-5-5 7-1z',
    clock:'M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0M12 6v6l4 2'
};
function icon(key) {
    return `<svg aria-hidden="true" viewBox="0 0 24 24" class="glyph"><path d="${glyphs[key]}"/></svg>`;
}
function roleName(key) {
    return ({middle:'Mid', mid:'Mid', jungle:'Jungla', top:'Top', bottom:'ADC', adc:'ADC',
        support:'Soporte', utility:'Soporte', aram:'ARAM', all:'General'})[String(key).toLowerCase()] || key || 'General';
}
function face(name) {
    return `<span class="portrait">${escapeHtml(name.slice(0,1))}<img alt="" src="${escapeHtml(championAvatarUrl(name))}" onerror="this.remove()"></span>`;
}
function champLink(name, role, right='', sub='') {
    return `<button class="champ-row" data-action="open-build" data-champ="${escapeHtml(name)}" data-role="${escapeHtml(role || 'all')}">
      ${face(name)}<span><strong>${escapeHtml(name)}</strong><small>${escapeHtml(sub || roleName(role))}</small></span>
      <span class="end">${right}</span>${icon('arrow')}</button>`;
}
function goTab(tab) { document.querySelector(`.nav-tab[data-tab="${tab}-tab"]`)?.click(); }
function onDesktopTab(tab) {
    document.querySelector('.main-content').scrollTop = 0;
    if (tab === 'settings-tab') showUsage();
    if (tab === 'progress-tab') renderProgress();
    if (tab === 'demo-tab') renderDemo();
    if (tab === 'home-tab') renderHome();
}
function initDesktop() {
    document.querySelectorAll('[data-icon]').forEach(el => el.innerHTML = icon(el.dataset.icon));
    byId('homeSearch').onsubmit = e => {
        e.preventDefault();
        const query = byId('homeChamp').value.trim();
        const name = [...knownChampionNames].find(n => n.toLowerCase() === query.toLowerCase()) || query;
        if (name) switchToBuild(name, desktop.prefs.favorites[name]?.role || 'all');
    };
    document.addEventListener('click', e => {
        const jump = e.target.closest('[data-go]');
        if (jump) goTab(jump.dataset.go);
    });
    byId('compactBtn').onclick = async () => {
        if (!api()) return;
        const compact = !desktop.compact;
        if (compact) {
            desktop.previous = document.querySelector('.tab-pane.active').id;
            if (desktop.previous !== 'demo-tab') goTab('scout');
        }
        try {
            if (!await api().set_compact(compact)) throw Error();
            desktop.compact = compact;
            if (gamePlanState.lastData?.status === 'ok') renderGamePlanCard();
            document.body.classList.toggle('compact', compact);
            byId('compactLabel').textContent = compact ? 'Ampliar' : 'Vista compacta';
            if (!compact) activateTab(desktop.previous);
        } catch { showToast('No se pudo ajustar la ventana.', 'error'); }
    };
    document.addEventListener('keydown', e => {
        if (desktop.compact && e.key === 'Escape') byId('compactBtn').click();
    });
    byId('range').onchange = renderProgress;
    byId('locale').onchange = async e => {
        if (await api().set_locale(e.target.value)) {
            desktop.prefs.locale = e.target.value;
            desktop.catalog = {};
            loadCatalog();
            if (currentLoadedBuild) loadBuild(currentLoadedBuild.champion, currentLoadedBuild.role);
        }
    };
    byId('updateBtn').onclick = async e => {
        const btn = e.currentTarget;
        btn.disabled = true;
        try {
            const result = await api().check_update();
            byId('updateText').textContent = result.message;
            if (result.available) {
                const link = document.createElement('button');
                link.className = 'desk-btn'; link.textContent = 'Abrir descarga';
                link.onclick = () => api().open_releases();
                byId('updateText').append(' ', link);
            }
        } finally { btn.disabled = false; }
    };
    byId('favoriteBtn').onclick = saveFavorite;
    for (const id of ['itemVariant','runeVariant']) byId(id).onchange = () => renderBuildChoice();
}
async function loadCatalog() {
    const locale = desktop.prefs.locale;
    const data = await api().get_catalog(locale).catch(() => ({}));
    if (locale !== desktop.prefs.locale) return;
    desktop.catalog = data;
    if (currentLoadedBuild?.data) renderBuildChoice();
    if (gamePlanState.lastData?.status === 'ok') renderGamePlanCard();
    if (!data.items && locale !== 'en_US') showToast('Traducción sin conexión. Se muestran los nombres originales.');
}
function itemName(item) { return desktop.catalog.items?.[item.id] || item.name; }
async function startDesktop() {
    renderHome();
    refreshHomeProfile();
    desktop.prefs = await api().get_preferences();
    byId('locale').value = desktop.prefs.locale;
    byId('appVersion').textContent = 'LoL Companion · v' + desktop.prefs.version;
    renderHome();
    loadCatalog();
}
async function refreshHomeProfile() {
    if (desktop.loadingProfile) return;
    desktop.loadingProfile = true;
    try {
        desktop.profile = await api().get_user_profile();
    } catch { desktop.profile = null; }
    finally { desktop.loadingProfile = false; renderHome(); if (byId('progress-tab').classList.contains('active')) renderProgress(); }
}
function renderHome() {
    const p = desktop.profile, meta = desktop.meta;
    const account = p?.summoner;
    const games = (p?.matches || []).filter(g => !g.is_remake);
    const recent = p?.recent_summary || {}, rank = p?.ranked?.soloq;
    const fav = Object.entries(desktop.prefs.favorites);
    const patch = meta?.patch ? 'Parche ' + meta.patch : 'League of Legends';
    byId('homePatch').textContent = patch + (meta?.stale_at ? ' · Guardado ' + formatSavedAt(meta.stale_at) : '  /  Inicio');
    byId('homeName').textContent = account ? 'Hola, ' + (account.game_name || account.name) : 'Prepará tu partida';
    byId('homeIntro').textContent = account ? (p.from_cache ? 'Último perfil guardado · ' : 'Perfil actualizado · ') + formatSavedAt(p.saved_at)
        : 'Elegí un campeón para ver sus runas, objetos y enfrentamientos.';
    const sections = [];
    if (account) {
        const streak = games.findIndex(g => g.win !== games[0].win);
        const values = [['Solo/Dúo', rank?.tier && rank.tier !== 'UNRANKED' ? `${rank.tier} ${rank.division} · ${rank.lp} LP` : 'Sin rango'],
            ['Victorias · ' + games.length + ' partidas', games.length ? recent.winrate + '%' : '—'],
            ['KDA', games.length ? recent.kda_ratio : '—'],
            ['Racha', games.length ? (streak < 0 ? games.length : streak) + (games[0].win ? ' V' : ' D') : '—']];
        sections.push(`<div class="metrics">${values.map(([k,v])=>`<div><small>${k}</small><strong>${escapeHtml(v)}</strong></div>`).join('')}</div>`);
    }
    const rows = meta?.champions || [];
    const pick = name => {
        const lane = desktop.prefs.favorites[name]?.role;
        return rows.find(c => c.name === name && (!lane || lane === 'all' || lane === c.lane));
    };
    const delta = c => {
        if (!c) return '';
        const d = meta.changes?.[c.name+'|'+c.lane];
        return `<strong class="mint">${Number(c.winrate).toFixed(1)}%</strong>${d == null ? '' : `<small>${d>0?'+':''}${d} pp</small>`}`;
    };
    const leaders = ['top','jungle','middle','bottom','support'].map(l => rows.find(c=>c.lane===l)).filter(Boolean);
    const mains = p?.most_played_champions?.slice(0,5) || [];
    const mainList = mains.length ? mains.map(c=>champLink(c.champion_name, desktop.prefs.favorites[c.champion_name]?.role || pick(c.champion_name)?.lane,
        delta(pick(c.champion_name)), `${c.games} ${c.games===1?'partida':'partidas'} · ${c.winrate}% personal`)).join('') :
        (leaders.length ? leaders : rows.slice(0,5)).map(c=>champLink(c.name,c.lane,delta(c))).join('');
    const last = games[0];
    sections.push(`<div class="split"><div class="panel">
        <div class="desk-head"><h2>${mains.length ? 'Tus campeones' : 'Destacados por rol'}</h2><button class="text-btn" data-go="tierlist">Ver meta →</button></div>
        <p>${meta?.comparison ? 'Victorias del parche y cambio desde ' + escapeHtml(meta.comparison) : 'Victorias del parche · Esmeralda+'}</p>
        ${mainList || (desktop.metaError ? '<p class="blank">No se pudo cargar la clasificación. <button class="text-btn" id="retryMeta">Reintentar</button></p>' : '<div class="skeleton"></div>')}
        </div><div class="stack"><div class="panel">
        <div class="desk-head"><h2>Favoritos</h2><button class="text-btn" data-go="build">Elegir campeón →</button></div>
        ${fav.length ? `<div class="fav-list">${fav.map(([n,f])=>champLink(n,f.role,delta(pick(n)))).join('')}</div>` :
          `<div class="empty-fav">${icon('star')}<p>Guardá un campeón desde Builds y runas para volver a tu rol y equipo preferidos.</p></div>`}
        </div><div class="panel accent">
        ${last ? `<div class="desk-head"><h2>Última partida</h2><button data-go="profile" class="text-btn">Análisis →</button></div>
            ${champLink(last.champion_name,last.lane,last.win?'Victoria':'Derrota',`${last.kills} / ${last.deaths} / ${last.assists} · ${last.cs_per_min} CS/min`)}
            <p>${localTip(last)}</p><button class="text-btn" data-go="progress">Ver progreso y entrenador →</button>` :
            `<div class="desk-head"><h2>Explorá una partida</h2>${icon('play')}</div>
             <p>Probá la selección, el plan de partida y el análisis final con datos de ejemplo.</p>
             <button class="desk-btn" data-go="demo">Iniciar demostración ${icon('arrow')}</button>`}
        </div></div></div>`);
    byId('homeBody').innerHTML = sections.join('') + `<div class="row foot">${account ? 'Solo/Dúo · El historial de LP se registra al actualizar.' : 'Abrí el cliente de LoL para ver tu rango, racha e historial.'}<button class="text-btn" id="syncHome">Actualizar perfil</button></div>`;
    byId('syncHome').onclick = refreshHomeProfile;
    if (byId('retryMeta')) byId('retryMeta').onclick = () => { desktop.metaError = false; renderHome(); loadTierlist('all'); };
}
function localTip(g) {
    if (g.deaths >= 7) return 'Revisá tus dos primeras muertes y qué información tenías antes de avanzar.';
    if (g.is_sr && !['support','jungle'].includes(g.lane) && g.cs_per_min < 6) return 'Practicá el último golpe y compará tus súbditos por minuto en la próxima partida.';
    if (g.kill_participation != null && g.kill_participation < 40) return 'Revisá si podías llegar antes a las peleas por objetivos.';
    return 'Identificá qué decisión te dio ventaja y en qué situación podrías repetirla.';
}
