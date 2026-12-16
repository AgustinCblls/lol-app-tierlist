// 9. Asesor de picks en la selección de campeones: la mejor opción arriba, tres listas locales (meta,
// tu rival de línea y tu pool) con el desglose de cada puntuación, y el análisis de la IA
let pickAdviceLoading = false;
let pickAdvicePoll = null;
let pickRequestId = 0;
let pickLastRenderKey = '';
let pickLastAdvice = null;      // último análisis mostrado (para repintar con «Ver más» o tras un hover)
let pickHoverMsg = null;        // resultado del último «Mostrar a mi equipo»: {text, ok, at}
let pickCollapsed = false;
let pickCollapseOverrideKey = null; // recuerda si el usuario plegó/desplegó manualmente para este draft
const PICK_SHOWN = 5;           // filas por columna antes de «Ver más»
const pickExpanded = { meta: false, lane: false, pool: false };

function pickCard() {
    return document.getElementById('pickAdvisorCard');
}

function hidePickAdvice() {
    const card = pickCard();
    if (card) card.style.display = 'none';
    clearTimeout(pickAdvicePoll);
    pickRequestId++;
    pickAdviceLoading = false;
    pickLastAdvice = null;
    pickLastRenderKey = '';
}

function pickTurnBadge(a) {
    if (a.my_locked) return '<span class="pk-turn done">✅ Ya fijaste</span>';
    if (a.my_turn) return `<span class="pk-turn now">🔥 ¡Es tu turno!${a.seconds_left ? ` ${a.seconds_left}s` : ''}</span>`;
    if (a.turns_until_mine === 1) return `<span class="pk-turn soon">⏳ Tu turno es el siguiente${a.seconds_left ? ` · ${a.seconds_left}s` : ''}</span>`;
    if (a.turns_until_mine != null) return `<span class="pk-turn">Tu turno en ${a.turns_until_mine} turnos</span>`;
    return '';
}

function pickSlug(name) {
    return championSlug(name);
}

// El hover solo tiene sentido en una selección en curso y antes de fijar
function pickCanHover(a) {
    return !a.frozen && !a.my_locked;
}

// ------------------------------------------------------------ desglose de la puntuación

const PICK_PART_LABELS = { meta: 'Meta', blind: 'A ciegas', team: 'Equipo', you: 'Tú' };
const PICK_PART_TIPS = {
    meta: 'Fuerza en tu rol frente a la media real de Lolalytics (los picks de nicho cuentan menos)',
    matchup: 'Ventaja real del matchup (Δ normalizado frente a lo esperado, sin doble conteo del meta)',
    blind: 'Lo que pierde si tu rival lo counterea (eliges a ciegas)',
    team: 'Lo que le falta a tu equipo (daño AP/AD, frontline)',
    you: 'Tu maestría y tu winrate reciente con él (amortiguado ante hard counters)',
};

// El matchup contra tu rival de línea parche por parche: el winrate de los motivos los combina
function pickPatchesHtml(c, full) {
    const m = c && c.matchup;
    if (!m || !m.patches || m.patches.length < 2) return '';
    const tip = `Winrate de ${c.champion} contra ${m.opponent} en cada parche (${patchCompareText(m.patches)}). `
        + `El ${m.winrate}% combina los parches: al empezar uno nuevo pesan más los anteriores y, `
        + 'a medida que el actual junta partidas, pasa a mandar él.';
    const parts = m.patches.map(p => full
        ? `<b>${escapeHtml(p.patch)}</b> ${Number(p.winrate).toFixed(1)}% (${escapeHtml(shortGames(p.games))})`
        : `<b>${escapeHtml(p.patch)}</b> ${Number(p.winrate).toFixed(1)}%`);
    const head = full ? `📊 vs ${escapeHtml(m.opponent)} por parche: ` : '📊 ';
    return `<div class="pk-patches" title="${escapeHtml(tip)}">${head}${parts.join(' · ')}</div>`;
}

function pickBreakdownHtml(c, opponent) {
    const parts = (c && c.breakdown) || {};
    const chips = ['meta', 'matchup', 'blind', 'team', 'you']
        .filter(k => typeof parts[k] === 'number' && Math.abs(parts[k]) >= 0.1)
        .map(k => {
            const v = parts[k];
            const label = k === 'matchup' ? `vs ${opponent || 'rival'}` : PICK_PART_LABELS[k];
            return `<span class="${v > 0 ? 'pos' : 'neg'}" title="${escapeHtml(PICK_PART_TIPS[k])}">${escapeHtml(label)} ${v > 0 ? '+' : ''}${v.toFixed(1)}</span>`;
        });
    return chips.length ? `<div class="pk-breakdown">${chips.join('')}</div>` : '';
}

// --------------------------------------------------------------- recomendación principal

function pickAiStatus(a) {
    const ai = a.ai || a.ai_previous;
    const meta = ai ? `<div class="pk-ai-meta ${a.ai ? '' : 'stale'}">${escapeHtml(ai.provider || 'IA')} • ${escapeHtml(ai.model || '')} • ${ai.elapsed}s${a.ai ? '' : ' • análisis anterior'}</div>` : '';
    if (a.frozen) return meta;
    if (!a.ai_configured) return '<div class="pk-ai-note muted">✨ Configura la IA con el botón «🧠 IA» y elegirá por ti en tu turno.</div>';
    const parts = [];
    if (a.ai_error && !a.ai_pending && !a.ai) {
        parts.push(`<div class="pk-ai-note error">⚠️ ${escapeHtml(a.ai_error.message)} Pulsa «Analizar con IA» para reintentar.</div>`);
    }
    if (a.ai_pending) parts.push('<div class="pk-ai-working"><span class="gp-spinner"></span>La IA está analizando el draft actual…</div>');
    if (meta) parts.push(meta);
    else if (!parts.length) parts.push('<div class="pk-ai-note muted">✨ La IA elegirá sola cuando sea tu turno, o pulsa «Analizar con IA».</div>');
    return parts.join('');
}

// La entrada de un campeón en las listas (la de más puntuación: la del pool trae tu experiencia)
function pickFindEntry(a, name) {
    return [...(a.meta || []), ...(a.lane || []), ...(a.pool || [])]
        .filter(c => c.champion === name)
        .sort((x, y) => y.score - x.score)[0] || null;
}

function pickHoverStatus() {
    if (!pickHoverMsg || Date.now() - pickHoverMsg.at > 8000) return '';
    return `<div class="pk-hover-status ${pickHoverMsg.ok ? 'ok' : 'error'}">${escapeHtml(pickHoverMsg.text)}</div>`;
}

function pickBestHtml(a) {
    const ai = a.ai || a.ai_previous;
    const aiBest = ai && ai.best;
    const entry = aiBest ? (pickFindEntry(a, aiBest.champion) || { champion: aiBest.champion, slug: pickSlug(aiBest.champion) })
        : a.best;
    const status = pickAiStatus(a);
    if (!entry) {   // drafts guardados con versiones anteriores: solo el resumen de la IA
        const summary = ai && ai.summary ? `<div class="pk-ai-summary">✨ ${escapeHtml(ai.summary)}</div>` : '';
        return summary || status ? `<div class="pk-ai">${summary}${status}</div>` : '';
    }
    const opponent = a.lane_opponent && a.lane_opponent.champion;
    const label = aiBest ? `✨ Recomendación de la IA${a.earlier_analysis || !a.ai ? ' · antes de los últimos cambios' : a.frozen ? ' · al elegir campeón' : ''}` : '🧮 Mejor opción según los datos';
    const reason = aiBest ? aiBest.reason : (entry.reasons || []).slice(0, 3).join(' · ');
    const wr = entry.winrate != null
        ? `<span class="pk-wr">${entry.winrate}%${entry.tier ? ` · ${escapeHtml(entry.tier)}` : ''}</span>` : '';
    const hover = pickCanHover(a)
        ? `<button class="gp-btn pk-best-hover" data-action="hover-pick" data-champ="${escapeHtml(entry.champion)}" title="Lo marca en la selección para que lo vean tus aliados; no lo fija">👀 Mostrar a mi equipo</button>`
        : '';
    return `
        <div class="pk-best ${aiBest ? 'ai' : ''} ${aiBest && !a.ai ? 'stale' : ''}">
            <img src="${escapeHtml(championAvatarUrl(entry.champion, entry.slug))}" onerror="this.style.visibility='hidden'">
            <div class="pk-best-info">
                <div class="pk-best-label">${label}</div>
                <div class="pk-best-name">${escapeHtml(entry.champion)} ${wr}</div>
                ${reason ? `<div class="pk-best-reason">${escapeHtml(reason)}</div>` : ''}
                ${pickPatchesHtml(entry, true)}
                ${pickBreakdownHtml(entry, opponent)}
                ${ai && ai.summary ? `<div class="pk-best-summary">${escapeHtml(ai.summary)}</div>` : ''}
                ${status}
            </div>
            ${hover}
        </div>
        ${pickHoverStatus()}`;
}

// Tarjetas de enfoque táctico separadas (1v1 / blind, sinergia 2v2 o equipo, anti-comp rival)
function pickAnglesHtml(a) {
    const angles = a.angles || [];
    if (!angles.length) return '';
    const canHover = pickCanHover(a);
    const cards = angles.map(ang => {
        const kind = String(ang.kind || 'lane').replace(/[^a-z0-9_-]/gi, '');
        const wr = ang.winrate != null
            ? `<span class="pk-wr">${escapeHtml(ang.winrate)}%${ang.tier ? ` · ${escapeHtml(ang.tier)}` : ''}</span>`
            : '';
        const tags = (ang.tags || []).map(t => `<span>${escapeHtml(t)}</span>`).join('');
        return `
            <div class="pk-angle-card pk-angle-${kind}" data-action="open-build" data-champ="${escapeHtml(ang.champion)}" data-role="${escapeHtml(a.my_role || '')}" title="Ver build de ${escapeHtml(ang.champion)}">
                <div class="pk-angle-top">
                    <span class="pk-angle-badge">${escapeHtml(ang.badge || '')}</span>
                    ${canHover ? `<button class="pk-hover-btn" data-action="hover-pick" data-champ="${escapeHtml(ang.champion)}" title="Mostrar a mi equipo (hover, sin fijar)">👀</button>` : ''}
                </div>
                <div class="pk-angle-main">
                    <img src="${escapeHtml(championAvatarUrl(ang.champion, ang.slug))}" onerror="this.style.display='none'">
                    <div class="pk-angle-info">
                        <div class="pk-name">${escapeHtml(ang.champion)} ${wr}</div>
                        <div class="pk-angle-reason">${escapeHtml(ang.reason || '')}</div>
                        ${tags ? `<div class="pk-reasons">${tags}</div>` : ''}
                    </div>
                </div>
            </div>`;
    }).join('');
    return `
        <div class="pk-angles-section">
            <div class="gp-build-label">🧭 Elegir según enfoque (sin mezclar probabilidades)</div>
            <div class="pk-angles">${cards}</div>
        </div>`;
}

// ------------------------------------------------------------------------ columnas

function pickRow(c, ai, role, opponent, canHover) {
    const wr = c.winrate != null ? `${c.winrate}%` : '—';
    return `
        <div class="pk-row ${ai ? 'ai-pick' : ''}" data-action="open-build" data-champ="${escapeHtml(c.champion)}" data-role="${escapeHtml(role)}" title="Ver build">
            <img src="${escapeHtml(championAvatarUrl(c.champion, c.slug))}" onerror="this.style.display='none'">
            <div class="pk-info">
                <div class="pk-name">${ai ? `<span class="pk-ai-rank">✨${ai.rank}</span>` : ''}${escapeHtml(c.champion)}
                    <span class="pk-wr">${wr}${c.tier ? ` · ${escapeHtml(c.tier)}` : ''}</span></div>
                <div class="pk-reasons">${(c.reasons || []).map(r => `<span>${escapeHtml(r)}</span>`).join('')}</div>
                ${pickPatchesHtml(c, false)}
                ${pickBreakdownHtml(c, opponent)}
                ${ai && ai.reason ? `<div class="pk-ai-reason">✨ ${escapeHtml(ai.reason)}</div>` : ''}
            </div>
            ${canHover ? `<button class="pk-hover-btn" data-action="hover-pick" data-champ="${escapeHtml(c.champion)}" title="Mostrar a mi equipo (hover, sin fijar)">👀</button>` : ''}
        </div>`;
}

// 5 filas por columna (más las que marcó la IA) y el resto con «Ver más»
function pickColumn(key, title, list, aiList, a, emptyHtml) {
    const head = `<div class="gp-build-label">${title}</div>`;
    if (!list || !list.length) return `<div class="pk-col">${head}<div class="gp-status">${emptyHtml}</div></div>`;
    const aiByName = {};
    (aiList || []).forEach((e, i) => {
        if (!aiByName[e.champion]) aiByName[e.champion] = { ...e, rank: key === 'lane' ? '' : i + 1 };
    });
    const expanded = pickExpanded[key];
    const visible = list.filter((c, i) => expanded || i < PICK_SHOWN || aiByName[c.champion]);
    const hidden = list.length - visible.length;
    const more = expanded ? `<button class="pk-more" data-pick-more="${key}">Ver menos</button>`
        : hidden > 0 ? `<button class="pk-more" data-pick-more="${key}">Ver ${hidden} más</button>` : '';
    const opponent = a.lane_opponent && a.lane_opponent.champion;
    const rows = visible.map(c => pickRow(c, aiByName[c.champion], a.my_role, opponent, pickCanHover(a))).join('');
    return `<div class="pk-col">${head}${rows}${more}</div>`;
}

// Tercera columna: los counters de tu rival de línea o, si aún no eligió, los picks seguros a ciegas
function pickLaneColumn(a, ai) {
    const opponent = a.lane_opponent && a.lane_opponent.champion;
    const loading = a.lane_pending ? ' <span class="pk-muted">⏳ cargando…</span>' : '';
    const title = (opponent ? `⚔️ Counters de ${escapeHtml(opponent)}` : '🛡️ Seguros a ciegas') + loading;
    const empty = a.lane_pending ? '<span class="gp-spinner"></span> Descargando matchups de Lolalytics…'
        : opponent ? `Sin datos de counters de ${escapeHtml(opponent)} en tu línea.`
            : 'Sin datos para calcular qué es seguro a ciegas.';
    const aiList = [...((ai && ai.meta) || []), ...((ai && ai.pool) || [])];
    return pickColumn('lane', title, a.lane, aiList, a, empty);
}

// Sugerencias de baneo (solo mientras tienes un baneo pendiente)
function pickBanRows(list) {
    return list.map(b => `
        <div class="pk-ban">
            <img src="${escapeHtml(championAvatarUrl(b.champion, b.slug))}" onerror="this.style.display='none'">
            <div>
                <div class="pk-name">${escapeHtml(b.champion)}${b.tier ? ` <span class="pk-wr">${escapeHtml(b.tier)}${b.lane_name ? ` · ${escapeHtml(b.lane_name)}` : ''}</span>` : ''}</div>
                <div class="pk-reasons">${(b.reasons || []).map(r => `<span>${escapeHtml(r)}</span>`).join('') || '<span>fuerte en el meta</span>'}</div>
            </div>
        </div>`).join('');
}

function pickBansHtml(a) {
    const bans = a.ban_suggestions || [];
    const global = a.ban_global || {};
    const banned = global.most_banned || [];
    const op = global.op || [];
    if (a.frozen || !(bans.length || banned.length || op.length)) return '';
    const group = (title, list) => list.length
        ? `<div class="pk-ban-group">${title}</div><div class="pk-ban-list">${pickBanRows(list)}</div>` : '';
    return `
        <div class="pk-bans ${a.my_ban_turn ? 'now' : ''}">
            <div class="gp-build-label">🚫 Qué banear${a.my_ban_turn ? ' · ¡es tu baneo!' : ''}</div>
            ${group(`🎯 Para tu línea (${escapeHtml(a.role_name || '')})`, bans)}
            ${group('🌍 Los más baneados', banned)}
            ${group('📈 Winrate absurdo este parche', op)}
        </div>`;
}

function pickDraftLine(a) {
    const opponent = a.lane_opponent;
    let lane = '';
    if (opponent) {
        lane = `Tu rival de línea: <strong>${escapeHtml(opponent.champion)}</strong>${opponent.inferred ? ' <span class="pk-muted">(probable)</span>' : ''}`;
    } else if (a.lane_mode === 'blind' && !a.my_locked && !a.frozen) {
        lane = 'Tu rival de línea aún no eligió: <span class="pk-blind">eliges a ciegas</span>';
    }
    const patches = a.data_patches || [];
    const data = patches.length > 1
        ? `<span class="pk-muted pk-data" title="${escapeHtml(`Los winrates de matchups combinan el parche ${patches[0]} con los anteriores: al empezar un parche nuevo pesan más los anteriores (con pocas partidas, el actual dice poco) y, a medida que el actual junta partidas, pasa a mandar él.`)}">📊 Matchups: ${patches.map(escapeHtml).join(' + ')}</span>`
        : '';
    return [
        lane,
        a.enemies?.length ? `Rivales: <strong>${a.enemies.map(escapeHtml).join(', ')}</strong>` : 'Los rivales aún no eligieron',
        a.allies_picked?.length ? `Aliados: ${a.allies_picked.map(escapeHtml).join(', ')}` : '',
        data,
    ].filter(Boolean).join(' · ');
}

function renderPickAdvice(a, forceRender = false) {
    const card = pickCard();
    if (!card) return;
    if (!a || a.status === 'idle') return hidePickAdvice();
    card.style.display = 'block';

    // Al fijar campeón o entrar en partida (frozen), se auto-colapsa para liberar espacio al Alt-Tab
    const collapseContext = `${a.draft_key || ''}|${a.frozen ? '1' : '0'}|${a.my_locked ? '1' : '0'}`;
    if (pickCollapseOverrideKey !== collapseContext) {
        pickCollapsed = Boolean(a.frozen || a.my_locked);
    }

    const hoverKey = pickHoverMsg && Date.now() - pickHoverMsg.at <= 8000 ? `${pickHoverMsg.text}|${pickHoverMsg.ok}` : '';
    const renderKey = JSON.stringify([a, pickCollapsed, pickExpanded, hoverKey]);
    if (!forceRender && renderKey === pickLastRenderKey) return;
    pickLastRenderKey = renderKey;

    if (a.status !== 'ok') {
        card.innerHTML = `<div class="gp-header"><div class="gp-title">🎯 Qué pickear</div></div>
            <div class="gp-status ${a.status === 'error' ? 'error' : ''}">${escapeHtml(a.message || '')}</div>`;
        return;
    }

    pickLastAdvice = a;
    if (a.lane_mode === 'counter') {
        const counterBanner = document.getElementById('counterSuggestionsBanner');
        if (counterBanner) counterBanner.style.display = 'none';
    }
    const ai = a.ai || a.ai_previous || {};
    const hasLane = Array.isArray(a.lane);   // los drafts guardados con versiones anteriores no la tienen
    const bodyHtml = pickCollapsed ? '' : `
        <div class="pk-draft">${pickDraftLine(a)}</div>
        ${pickBansHtml(a)}
        ${pickBestHtml(a)}
        ${pickAnglesHtml(a)}
        <div class="pk-columns ${hasLane ? 'three' : ''}">
            ${pickColumn('meta', '🔥 Mejores picks (meta + matchup)', a.meta, ai.meta, a, 'Sin candidatos disponibles.')}
            ${hasLane ? pickLaneColumn(a, ai) : ''}
            ${pickColumn('pool', '⭐ Tu pool (tu experiencia)', a.pool, ai.pool, a, 'Sin candidatos disponibles.')}
        </div>`;
    card.innerHTML = `
        <div class="gp-header">
            <div class="gp-title">🎯 ${a.frozen ? 'Selección' : 'Qué pickear'} · ${escapeHtml(roleName(a.my_role || a.role_name))} ${a.frozen ? (ai.best?.champion ? `<span class="gp-meta">IA al elegir · ${escapeHtml(ai.best.champion)}</span>` : '') : pickTurnBadge(a)}</div>
            <div class="gp-actions">
                ${a.frozen ? '<span class="dv-frozen">📌 Del draft de esta partida</span>'
                    : `<button class="gp-btn" id="pickAiBtn" ${a.ai_pending || !a.ai_configured ? 'disabled' : ''}>${a.ai_pending ? '⏳ Analizando…' : '✨ Analizar con IA'}</button>`}
                <button class="gp-btn gp-btn-ghost" id="pickCollapseBtn" title="Plegar o desplegar">${pickCollapsed ? '▸ Ver' : '▾ Ocultar'}</button>
            </div>
        </div>
        ${bodyHtml}`;
    const btn = document.getElementById('pickAiBtn');
    if (btn) btn.addEventListener('click', () => loadPickAdvice(true));
    const colBtn = document.getElementById('pickCollapseBtn');
    if (colBtn) colBtn.addEventListener('click', () => {
        pickCollapsed = !pickCollapsed;
        pickCollapseOverrideKey = collapseContext;
        renderPickAdvice(pickLastAdvice, true);
    });
    card.querySelectorAll('[data-pick-more]').forEach(b => b.addEventListener('click', ev => {
        ev.stopPropagation();
        pickExpanded[b.dataset.pickMore] = !pickExpanded[b.dataset.pickMore];
        renderPickAdvice(pickLastAdvice, true);
    }));
}

// «👀 Mostrar a mi equipo»: hover del campeón en tu pick pendiente (nunca lo fija)
function hoverPick(champion) {
    const api = window.pywebview && window.pywebview.api;
    if (!api || !api.hover_pick) return;
    api.hover_pick(champion).then(res => {
        pickHoverMsg = { text: res.message, ok: res.ok, at: Date.now() };
        if (pickLastAdvice) renderPickAdvice(pickLastAdvice, true);
    }).catch(() => {});
}

// Se llama en cada refresco del champ select; mientras la IA trabaja o faltan datos, se consulta más seguido
function loadPickAdvice(forceAi = false) {
    if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.get_pick_advice) return;
    if (gamePlanState.archived || pickAdviceLoading) return;
    const reqId = ++pickRequestId;
    pickAdviceLoading = true;
    clearTimeout(pickAdvicePoll);
    window.pywebview.api.get_pick_advice(forceAi).then(a => {
        if (reqId !== pickRequestId) return;
        pickAdviceLoading = false;
        renderPickAdvice(a);
        const scoutActive = document.getElementById('scout-tab')?.classList.contains('active');
        if (scoutActive && a && a.status === 'ok' && !a.frozen && (a.ai_pending || a.lane_pending)) {
            pickAdvicePoll = setTimeout(() => loadPickAdvice(false), 1500);
        }
    }).catch(() => {
        if (reqId === pickRequestId) pickAdviceLoading = false;
    });
}
