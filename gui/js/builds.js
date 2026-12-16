// 2. Cargar Build de un Campeon
let buildRequestId = 0;

function loadBuild(champName, role = currentBuildRole) {
    const reqId = ++buildRequestId;
    ++bcRequest;
    document.getElementById('buildEmptyState').style.display = 'block';
    const roleLabel = role && role !== 'all' ? ` para ${escapeHtml(String(role).toUpperCase())}` : '';
    document.getElementById('buildEmptyState').innerHTML = `<h3>Buscando build óptima para ${escapeHtml(champName)}${roleLabel}...</h3>`;
    document.getElementById('buildContent').style.display = 'none';

    if (!window.pywebview || !window.pywebview.api) return;

    currentLoadedBuild = null;
    byId('buildCountersCard').hidden = role === 'aram';
    if (role !== 'aram') loadBuildCounters(champName, role);

    window.pywebview.api.get_champion_build(champName, role).then(data => {
        if (reqId !== buildRequestId) return;
        if (!data || !data.most_popular) {
            document.getElementById('buildEmptyState').innerHTML = `<h3 style="color: #f43f5e;">No se encontró la build de ${escapeHtml(champName)}</h3>`;
            return;
        }

        const pref = desktop.prefs.favorites[data.champion];
        currentLoadedBuild = {champion:data.champion, role, data};
        byId('itemVariant').value = pref?.role === role && pref.items ? '1' : '0';
        byId('runeVariant').value = pref?.role === role && pref.runes ? '1' : '0';
        byId('applyMultiBuildsBtn').hidden = role === 'aram';
        renderBuildChoice();
        if (data.stale_at) showToast('Build guardada ' + formatSavedAt(data.stale_at) + '. Revisá el parche antes de aplicar.', 'info', 6500);
        api().get_catalog(desktop.prefs.locale, data.champion).then(skills => {
            if (reqId !== buildRequestId) return;
            currentLoadedBuild.skills = skills;
            renderBuildChoice();
        }).catch(() => {});
    }).catch(err => {
        if (reqId !== buildRequestId) return;
        document.getElementById('buildEmptyState').innerHTML = `<h3 style="color: #ef4444;">Error al cargar la build</h3><p>${escapeHtml(err)}</p>`;
    });

    // Consultar roles viables del campeón para indicar cuáles están disponibles
    if (window.pywebview.api.get_champion_roles) {
        window.pywebview.api.get_champion_roles(champName).then(roles => {
            if (reqId !== buildRequestId || !Array.isArray(roles)) return;
            const roleBtns = document.querySelectorAll('.build-role-btn');
            roleBtns.forEach(btn => {
                const r = btn.getAttribute('data-role');
                if (r === 'all' || r === 'aram') return;
                const isViable = roles.includes(r) || (r === 'mid' && roles.includes('middle')) || (r === 'adc' && roles.includes('bottom'));
                if (isViable) {
                    btn.style.opacity = '1';
                    btn.style.borderColor = 'rgba(56, 189, 248, 0.4)';
                } else {
                    btn.style.opacity = '0.6';
                    btn.style.borderColor = '#233045';
                }
            });
        }).catch(() => {});
    }
}

// ---------------------------------------------------------------- perfil de counters (Lolalytics)

const BC_LANES = { top: 'Top', jungle: 'Jungla', middle: 'Mid', bottom: 'ADC', support: 'Support' };
// Columnas de la tabla completa: el winrate combinando parches y las de Lolalytics del parche actual
function bcColumns() {
    const cur = (bcData && bcData.patch) || 'actual';
    return [
        { key: 'name', label: 'Rival' },
        { key: 'combined', label: 'WR combinado', title: 'Winrate contra ese rival combinando el parche actual con los anteriores: al empezar un parche pesan más los anteriores y, a medida que el actual junta partidas, pasa a mandar él' },
        { key: 'winrate', label: `WR ${cur}`, title: `Winrate contra ese rival solo en el parche ${cur}` },
        { key: 'all_winrate', label: 'WR de todos', title: `Winrate que consiguen todos los campeones contra ese rival (${cur})` },
        { key: 'delta1', label: 'Δ1', title: `WR ${cur} − WR de todos: positivo = a este campeón le va mejor que a la media contra ese rival` },
        { key: 'delta2', label: 'Δ2', title: 'Δ1 descontando lo fuerte o débil que es el campeón en general (cálculo de Lolalytics)' },
        { key: 'games', label: `Partidas ${cur}` },
        { key: 'total_games', label: 'Partidas (todas)', title: 'Partidas sumando todos los parches combinados' },
    ];
}
let bcData = null;
let bcRequest = 0;
let bcShowTable = false;
let bcSort = { key: 'total_games', dir: -1 };

function loadBuildCounters(champName, role) {
    const card = document.getElementById('buildCountersCard');
    if (!card || !window.pywebview.api.get_champion_counter_profile) return;
    const request = ++bcRequest;
    bcData = null;
    document.getElementById('bcTitle').textContent = `⚔️ Counters de ${champName}`;
    document.getElementById('bcSub').textContent = '';
    document.getElementById('bcBody').innerHTML = '<div class="bc-loading">Cargando matchups de Lolalytics...</div>';
    window.pywebview.api.get_champion_counter_profile(champName, role || '').then(data => {
        if (request !== bcRequest) return;          // ya se pidió otro campeón o rol
        if (!data || data.status !== 'ok') {
            document.getElementById('bcBody').innerHTML =
                `<div class="bc-error">${escapeHtml((data && data.message) || 'No se pudieron cargar los counters.')}</div>`;
            return;
        }
        bcData = data;
        renderBuildCounters();
    }).catch(() => {
        if (request === bcRequest) document.getElementById('bcBody').innerHTML = '<div class="bc-error">No se pudieron cargar los counters.</div>';
    });
}

function bcNum(value, digits = 2, sign = false) {
    if (value === null || value === undefined) return '—';
    return (sign && value > 0 ? '+' : '') + Number(value).toFixed(digits);
}

function bcWrClass(wr) {
    return wr >= 52 ? 'bc-good' : wr <= 48 ? 'bc-bad' : 'bc-even';
}

function bcDeltaClass(delta) {
    if (delta === null || delta === undefined) return '';
    return delta >= 1 ? 'bc-good' : delta <= -1 ? 'bc-bad' : 'bc-even';
}

function bcAvatar(row) {
    return `<img class="bc-avatar" src="${escapeHtml(row.avatar_url || '')}" alt="" onerror="this.style.visibility='hidden'">`;
}

// Lo de cada parche (y si cambió en el actual), para el título de una fila
function bcPatchTip(r) {
    const change = r.change ? ` · ${r.change.points > 0 ? '↑ mejor' : '↓ peor'} en ${r.change.patch} (${r.change.points > 0 ? '+' : ''}${r.change.points})` : '';
    return `${patchCompareText(r.patches)}${change}`;
}

// En las listas, el winrate del parche actual al lado del combinado (en color si cambió claramente)
function bcCurrentHtml(r) {
    const cls = r.change ? (r.change.points > 0 ? 'bc-good' : 'bc-bad') : 'bc-even';
    return r.winrate != null
        ? `<span class="bc-delta ${cls}">${escapeHtml(bcData.patch || '')} ${bcNum(r.winrate, 1)}%</span>`
        : `<span class="bc-delta bc-even">${escapeHtml(bcData.patch || '')} sin datos</span>`;
}

function bcListHtml(title, rows, cls) {
    const items = rows.map(r => `
        <div class="bc-row" title="${escapeHtml(bcPatchTip(r))}">
            ${bcAvatar(r)}
            <span class="bc-name">${escapeHtml(r.name)}</span>
            <span class="bc-wr ${bcWrClass(r.combined)}">${bcNum(r.combined)}%</span>
            ${bcCurrentHtml(r)}
            <span class="bc-games">${shortGames(r.total_games)}</span>
        </div>`).join('');
    return `<div class="bc-col ${cls}"><div class="bc-col-title">${title}</div>${items || '<div class="bc-empty">Sin datos</div>'}</div>`;
}

function bcTableHtml() {
    const rows = [...bcData.rows].sort((a, b) => {
        const x = a[bcSort.key], y = b[bcSort.key];
        if (bcSort.key === 'name') return bcSort.dir * String(x).localeCompare(String(y));
        return bcSort.dir * ((x ?? -999) - (y ?? -999));
    });
    const head = bcColumns().map(c => {
        const arrow = bcSort.key === c.key ? (bcSort.dir > 0 ? ' ▲' : ' ▼') : '';
        return `<th data-action="bc-sort" data-key="${c.key}" title="${escapeHtml(c.title || '')}">${escapeHtml(c.label)}${arrow}</th>`;
    }).join('');
    const pct = v => (v === null || v === undefined ? '—' : `${bcNum(v)}%`);
    const body = rows.map(r => `
        <tr class="${r.reliable ? '' : 'bc-few'}" title="${escapeHtml(bcPatchTip(r))}">
            <td><span class="bc-cell-name">${bcAvatar(r)}${escapeHtml(r.name)}</span></td>
            <td class="${bcWrClass(r.combined)}">${pct(r.combined)}</td>
            <td class="${r.winrate != null ? bcWrClass(r.winrate) : ''}">${pct(r.winrate)}</td>
            <td>${pct(r.all_winrate)}</td>
            <td class="${bcDeltaClass(r.delta1)}">${bcNum(r.delta1, 2, true)}</td>
            <td class="${bcDeltaClass(r.delta2)}">${bcNum(r.delta2, 2, true)}</td>
            <td class="bc-games">${(r.games || 0).toLocaleString()}</td>
            <td class="bc-games">${(r.total_games || 0).toLocaleString()}</td>
        </tr>`).join('');
    return `<div class="bc-table-wrap"><table class="bc-table"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
}

function renderBuildCounters() {
    if (!bcData) return;
    const lane = BC_LANES[bcData.lane] || 'línea principal';
    const total = bcData.rows.reduce((sum, r) => sum + (r.total_games || 0), 0);
    const patches = (bcData.patches || []).map(p => p.patch).filter(Boolean);
    const cur = bcData.patch || 'actual';
    document.getElementById('bcSub').textContent =
        `${lane} · ${bcData.rows.length} rivales · ${patches.length ? `parches ${patches.join(' + ')} · ` : ''}${total.toLocaleString()} partidas`;
    document.getElementById('bcBody').innerHTML = `
        <div class="bc-lists">
            ${bcListHtml('✅ Contra los que más gana', bcData.best, 'bc-col-best')}
            ${bcListHtml('⛔ Contra los que más pierde', bcData.worst, 'bc-col-worst')}
        </div>
        <div class="bc-legend">
            <b>WR combinado</b>: el parche ${escapeHtml(cur)} combinado con los anteriores (al empezar un parche pesan
            más los anteriores; a medida que el actual junta partidas, pasa a mandar él). Al lado, el winrate solo en
            el ${escapeHtml(cur)}, en color si cambió claramente; pasa el ratón para ver cada parche.
            Listas con rivales de al menos ${bcData.min_games} partidas y el 0,3% de las de la línea ·
            <b>WR de todos</b>: lo que consiguen todos los campeones contra él ·
            <b>Δ1</b> = WR ${escapeHtml(cur)} − WR de todos (positivo: le va mejor que a la media contra ese rival) ·
            <b>Δ2</b>: Δ1 descontando lo fuerte o débil que es el campeón en general.
        </div>
        <button class="btn-secondary bc-toggle" data-action="bc-toggle">
            ${bcShowTable ? 'Ocultar tabla completa' : `📋 Ver tabla completa (${bcData.rows.length} rivales)`}
        </button>
        ${bcShowTable ? bcTableHtml() : ''}`;
}

document.addEventListener('click', (event) => {
    const el = event.target.closest('[data-action="bc-toggle"], [data-action="bc-sort"]');
    if (!el || !bcData) return;
    if (el.dataset.action === 'bc-toggle') {
        bcShowTable = !bcShowTable;
    } else {
        const key = el.dataset.key;
        bcSort = bcSort.key === key ? { key, dir: -bcSort.dir } : { key, dir: key === 'name' ? 1 : -1 };
    }
    renderBuildCounters();
});

function buildChoice() {
    return {role:currentLoadedBuild.role, items:byId('itemVariant').value==='1', runes:byId('runeVariant').value==='1'};
}
function sameChoice(a,b) {
    return a?.role === b.role && a.items === b.items && a.runes === b.runes;
}
async function saveFavorite() {
    if (!currentLoadedBuild) return;
    const name = currentLoadedBuild.champion, choice = buildChoice();
    const remove = sameChoice(desktop.prefs.favorites[name], choice);
    if (!await api().save_favorite(name, choice.role, choice.items, choice.runes, remove)) {
        showToast('No se pudo guardar la preferencia.', 'error');
        return;
    }
    if (remove) delete desktop.prefs.favorites[name];
    else desktop.prefs.favorites[name] = choice;
    showToast(remove ? 'Favorito eliminado.' : 'Rol, runas y objetos guardados.', 'ok');
    if (currentLoadedBuild) renderBuildChoice();
    renderHome();
}
function renderBuildChoice() {
    const {data,role,skills={}} = currentLoadedBuild;
    const runes = desktop.catalog.runes || {};
    const shards = desktop.prefs.locale === 'es_MX' ? {'Adaptive Force':'Fuerza adaptable','Attack Speed':'Velocidad de ataque','Ability Haste':'Aceleración de habilidad','Health':'Vida','Health Scaling':'Vida progresiva','Move Speed':'Velocidad de movimiento','Tenacity and Slow Resist':'Tenacidad y resistencia a ralentizaciones'} : {};
    const choice = buildChoice();
    const variant = data.highest_winrate || data.most_popular;
    const page = choice.runes ? variant : data.most_popular;
    const pop = {...(choice.items ? variant : data.most_popular), runes:page.runes, winrate:page.winrate, games:page.games};
    currentLoadedBuild.runes = pop.runes;
    const pref = desktop.prefs.favorites[data.champion];
    byId('favoriteBtn').innerHTML = icon('star') + (sameChoice(pref,choice) ? 'Quitar favorito' : pref ? 'Actualizar favorito' : 'Guardar favorito');
    document.getElementById('buildEmptyState').style.display = 'none';
    document.getElementById('buildContent').style.display = 'block';

    const displayRole = role && role !== 'all' ? ` (${roleName(role)})` : '';
    document.getElementById('buildChampTitle').innerText = `${data.champion}${displayRole} - Runas`;
    document.getElementById('buildWinrateBadge').innerText = `${pop.winrate}% WR (${pop.games.toLocaleString()} partidas)`;
    document.getElementById('buildGamesCount').innerText = `${choice.items ? 'Mayor % de victorias' : 'Más usados'}`;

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
    document.getElementById('priStyleTitle').innerHTML = `${iconImg(icons.styles[pop.runes.primary_style_id], 'style-title-icon')}Rama Principal: ${escapeHtml(runes[pop.runes.primary_style_id] || pop.runes.primary_style_name)}`;
    document.getElementById('priRunesList').innerHTML = pop.runes.primary_runes.map(r => iconPill(runes[r.id] || r.name, icons.perks[r.id])).join('');

    // Rama secundaria
    document.getElementById('secStyleTitle').innerHTML = `${iconImg(icons.styles[pop.runes.sub_style_id], 'style-title-icon')}Rama Secundaria: ${escapeHtml(runes[pop.runes.sub_style_id] || pop.runes.sub_style_name)}`;
    document.getElementById('secRunesList').innerHTML = pop.runes.secondary_runes.map(r => iconPill(runes[r.id] || r.name, icons.perks[r.id])).join('');

    // Shards
    document.getElementById('modRunesList').innerHTML = pop.runes.shards.map(s => iconPill(shards[s.name] || s.name, icons.perks[s.id])).join('');

    // Hechizos y habilidades
    document.getElementById('sumsList').innerHTML = pop.summoner_spells.map(s => iconPill(desktop.catalog.spells?.[s.id] || s.name, icons.spells[s.id])).join('');
    document.getElementById('skillsPill').innerText = `Prioridad · ${pop.skills.priority.split('').filter(k=>'QWER'.includes(k)).map(k=>skills[k] ? k+' '+skills[k] : k).join(' › ')}`;

    // Items
    document.getElementById('startItemsList').innerHTML = [...new Map(pop.items.starting.map(i=>[i.id,i])).values()].map(i => {
        const count = pop.items.starting.filter(j=>j.id===i.id).reduce((n,j)=>n+(Number(j.count)||1),0);
        return iconPill((count>1 ? count+' × ' : '')+itemName(i), itemIcon(i.id));
    }).join('');
    document.getElementById('coreItemsList').innerHTML = pop.items.core.map(i => iconPill(itemName(i), itemIcon(i.id), 'border-color: #2563eb;')).join('');
}
