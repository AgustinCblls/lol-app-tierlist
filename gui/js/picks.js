// 9. Asesor de picks en la selección de campeones: dos listas locales (meta y tu pool) + análisis de la IA
let pickAdviceLoading = false;
let pickAdvicePoll = null;

function pickCard() {
    return document.getElementById('pickAdvisorCard');
}

function hidePickAdvice() {
    const card = pickCard();
    if (card) card.style.display = 'none';
    clearTimeout(pickAdvicePoll);
}

function pickTurnBadge(a) {
    if (a.my_locked) return '<span class="pk-turn done">✅ Ya fijaste</span>';
    if (a.my_turn) return `<span class="pk-turn now">🔥 ¡Es tu turno!${a.seconds_left ? ` ${a.seconds_left}s` : ''}</span>`;
    if (a.turns_until_mine === 1) return `<span class="pk-turn soon">⏳ Tu turno es el siguiente${a.seconds_left ? ` · ${a.seconds_left}s` : ''}</span>`;
    if (a.turns_until_mine != null) return `<span class="pk-turn">Tu turno en ${a.turns_until_mine} turnos</span>`;
    return '';
}

function pickAiBox(a) {
    if (a.frozen && !a.ai) return '';
    if (!a.ai_configured) {
        return `<div class="pk-ai muted">✨ Configura la IA con el botón «🧠 IA» para que analice el draft antes de tu turno.</div>`;
    }
    const ai = a.ai || a.ai_previous;
    const error = a.ai_error && !a.ai_pending && !a.ai
        ? `<div class="pk-ai error">⚠️ ${escapeHtml(a.ai_error.message)} Pulsa «Analizar con IA» para reintentar.</div>` : '';
    const working = a.ai_pending
        ? '<div class="pk-ai-working"><span class="gp-spinner"></span>La IA está analizando el draft actual…</div>' : '';
    if (!ai) {
        return error || (working ? `<div class="pk-ai">${working}</div>`
            : '<div class="pk-ai muted">✨ La IA elegirá el mejor pick sola cuando sea tu turno, o pulsa «Analizar con IA».</div>');
    }
    // El último análisis queda visible (y resaltado en las listas) hasta que llega el nuevo
    const stale = !a.ai;
    return `
        ${error}
        <div class="pk-ai ${stale ? 'stale' : ''}">
            <div class="pk-ai-summary">✨ ${escapeHtml(ai.summary || '')}</div>
            <div class="pk-ai-meta">${escapeHtml(ai.provider || 'IA')} • ${escapeHtml(ai.model || '')} • ${ai.elapsed}s${stale ? ' • análisis anterior' : ''}</div>
            ${working}
        </div>`;
}

function pickRows(list, aiList, role) {
    if (!list || !list.length) return '<div class="gp-status">Sin candidatos disponibles.</div>';
    const aiByName = {};
    (aiList || []).forEach((e, i) => { aiByName[e.champion] = { ...e, rank: i + 1 }; });
    return list.map(c => {
        const ai = aiByName[c.champion];
        const wr = c.winrate != null ? `${c.winrate}%` : '—';
        return `
            <div class="pk-row ${ai ? 'ai-pick' : ''}" data-action="open-build" data-champ="${escapeHtml(c.champion)}" data-role="${escapeHtml(role)}" title="Ver build">
                <img src="https://cdn5.lolalytics.com/champx46/${escapeHtml(c.slug)}.webp" onerror="this.style.display='none'">
                <div class="pk-info">
                    <div class="pk-name">${ai ? `<span class="pk-ai-rank">✨${ai.rank}</span>` : ''}${escapeHtml(c.champion)}
                        <span class="pk-wr">${wr}${c.tier ? ` · ${escapeHtml(c.tier)}` : ''}</span></div>
                    <div class="pk-reasons">${(c.reasons || []).map(r => `<span>${escapeHtml(r)}</span>`).join('')}</div>
                    ${ai && ai.reason ? `<div class="pk-ai-reason">✨ ${escapeHtml(ai.reason)}</div>` : ''}
                </div>
            </div>`;
    }).join('');
}

// Sugerencias de baneo (solo mientras tienes un baneo pendiente)
function pickBansHtml(a) {
    const bans = a.ban_suggestions || [];
    if (!bans.length || a.frozen) return '';
    const rows = bans.map(b => `
        <div class="pk-ban">
            <img src="https://cdn5.lolalytics.com/champx46/${escapeHtml(b.slug)}.webp" onerror="this.style.display='none'">
            <div>
                <div class="pk-name">${escapeHtml(b.champion)}${b.tier ? ` <span class="pk-wr">${escapeHtml(b.tier)}</span>` : ''}</div>
                <div class="pk-reasons">${(b.reasons || []).map(r => `<span>${escapeHtml(r)}</span>`).join('') || '<span>fuerte en el meta</span>'}</div>
            </div>
        </div>`).join('');
    return `
        <div class="pk-bans ${a.my_ban_turn ? 'now' : ''}">
            <div class="gp-build-label">🚫 Qué banear${a.my_ban_turn ? ' · ¡es tu baneo!' : ''}</div>
            <div class="pk-ban-list">${rows}</div>
        </div>`;
}

function renderPickAdvice(a) {
    const card = pickCard();
    if (!card) return;
    if (!a || a.status === 'idle') return hidePickAdvice();
    card.style.display = 'block';

    if (a.status !== 'ok') {
        card.innerHTML = `<div class="gp-header"><div class="gp-title">🎯 Qué pickear</div></div>
            <div class="gp-status ${a.status === 'error' ? 'error' : ''}">${escapeHtml(a.message || '')}</div>`;
        return;
    }

    const ai = a.ai || a.ai_previous || {};
    const draft = [
        a.enemies.length ? `Rivales: <strong>${a.enemies.map(escapeHtml).join(', ')}</strong>` : 'Los rivales aún no eligieron',
        a.allies_picked.length ? `Aliados: ${a.allies_picked.map(escapeHtml).join(', ')}` : '',
    ].filter(Boolean).join(' · ');
    card.innerHTML = `
        <div class="gp-header">
            <div class="gp-title">🎯 Qué pickear · ${escapeHtml(a.role_name)} ${a.frozen ? '' : pickTurnBadge(a)}</div>
            ${a.frozen ? '<span class="dv-frozen">📌 Del draft de esta partida</span>'
                : `<button class="gp-btn" id="pickAiBtn" ${a.ai_pending || !a.ai_configured ? 'disabled' : ''}>${a.ai_pending ? '⏳ Analizando…' : '✨ Analizar con IA'}</button>`}
        </div>
        <div class="pk-draft">${draft}</div>
        ${pickBansHtml(a)}
        ${pickAiBox(a)}
        <div class="pk-columns">
            <div><div class="gp-build-label">🔥 Mejores picks (meta + matchup)</div>${pickRows(a.meta, ai.meta, a.my_role)}</div>
            <div><div class="gp-build-label">⭐ Tu pool (tu experiencia)</div>${pickRows(a.pool, ai.pool, a.my_role)}</div>
        </div>`;
    const btn = document.getElementById('pickAiBtn');
    if (btn) btn.addEventListener('click', () => loadPickAdvice(true));
}

// Se llama en cada refresco del champ select; mientras la IA trabaja, se consulta más seguido
function loadPickAdvice(forceAi = false) {
    if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.get_pick_advice) return;
    if (pickAdviceLoading && !forceAi) return;
    pickAdviceLoading = true;
    clearTimeout(pickAdvicePoll);
    window.pywebview.api.get_pick_advice(forceAi).then(a => {
        pickAdviceLoading = false;
        renderPickAdvice(a);
        if (a && a.status === 'ok' && a.ai_pending) {
            pickAdvicePoll = setTimeout(() => loadPickAdvice(false), 1500);
        }
    }).catch(() => { pickAdviceLoading = false; });
}
