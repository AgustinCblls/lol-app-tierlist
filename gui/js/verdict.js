// 10. Veredicto del draft: con los 10 campeones fijados, matchups línea por línea, composición y nota global
let verdictLoading = false;
let verdictPoll = null;
let verdictRequestId = 0;
let verdictLastRenderKey = '';
let verdictLastData = null;
let verdictCollapsed = false;
let verdictCollapseOverrideKey = null;

function verdictCard() {
    return document.getElementById('draftVerdictCard');
}

function hideDraftVerdict() {
    const card = verdictCard();
    if (card) card.style.display = 'none';
    clearTimeout(verdictPoll);
    verdictRequestId++;
    verdictLoading = false;
    verdictLastData = null;
    verdictLastRenderKey = '';
}

function verdictClass(label) {
    return { 'Muy favorable': 'good2', 'Favorable': 'good', 'Parejo': 'even', 'Difícil': 'bad', 'Muy difícil': 'bad2' }[label] || 'none';
}

function verdictChamp(name, inferred) {
    return `<span class="dv-champ"><img src="${escapeHtml(championAvatarUrl(name))}" onerror="this.style.display='none'">${escapeHtml(name)}${inferred ? ' <span class="dv-inferred" title="Posición deducida: el cliente no la confirma en la selección">?</span>' : ''}</span>`;
}

function verdictAiBox(v) {
    if (v.frozen && !v.ai) return '';
    if (!v.ai_configured && !v.ai && !v.ai_previous) return '<div class="pk-ai muted">✨ Configura la IA con el botón «🧠 IA» para que explique el draft.</div>';
    const ai = v.ai || v.ai_previous;
    const working = v.ai_pending ? '<div class="pk-ai-working"><span class="gp-spinner"></span>La IA está analizando el draft…</div>' : '';
    const error = v.ai_error && !v.ai_pending
        ? `<div class="pk-ai error">⚠️ ${escapeHtml(v.ai_error.message)} Pulsa «Analizar con IA» para reintentar.</div>` : '';
    if (!ai) return error || `<div class="pk-ai">${working || '✨ Pulsa «Analizar con IA» para la explicación del draft.'}</div>`;
    const row = (icon, title, text) => text ? `<div class="dv-ai-row"><span>${icon}</span><div><strong>${title}</strong> ${escapeHtml(text)}</div></div>` : '';
    return `
        ${error}
        <div class="pk-ai ${v.ai ? '' : 'stale'}">
            ${ai.headline ? `<div class="pk-ai-summary">✨ ${escapeHtml(ai.headline)}</div>` : ''}
            ${ai.filtered ? '<small class="gp-verified">Se omitió un consejo que confundía a los equipos.</small>' : ''}
            <div class="dv-tactics">
            ${row('👑', 'Cómo ganar', ai.win_condition)}
            ${row('📈', 'Cuándo pelear', ai.power_curve)}
            ${row('🔗', 'Sinergias', ai.synergies)}
            ${row('⚠️', 'Peligro', ai.danger)}
            </div>
            ${verdictRunesHtml(ai.runes, v.frozen)}
            <div class="pk-ai-meta">${escapeHtml(ai.provider || 'IA')} • ${escapeHtml(ai.model || '')} • ${ai.elapsed ? Number(ai.elapsed)+'s' : ''}${v.ai && !v.earlier_analysis ? '' : ' • análisis anterior'}</div>
            ${working}
        </div>`;
}

// Runas que propone la IA contra este equipo (validadas contra Data Dragon; los fragmentos son los de Lolalytics)
function verdictRunesHtml(r, frozen) {
    if (!r) return '';
    const icon = p => `<img class="dv-rune" src="${escapeHtml(p.icon || '')}" alt="" title="${escapeHtml(p.name)}" onerror="this.style.display='none'">`;
    const status = r.applied
        ? (r.applied_mode === 'manual' ? '✅ Runas de la IA aplicadas en el cliente' : '✅ Aplicadas automáticamente (Auto-runas)')
        : '';
    return `
        <div class="dv-runes">
            <div class="dv-runes-head">
                <strong>🔮 Runas ${r.changed ? 'ajustadas a este rival' : '(la página habitual ya sirve)'}</strong>
                ${frozen ? '' : '<button class="gp-btn gp-btn-ghost" id="applyAiRunesBtn" title="Aplica esta página en el cliente (solo durante la selección)">Aplicar runas</button>'}
            </div>
            <div class="dv-runes-row">
                ${icon(r.keystone)}<span class="dv-rune-key">${escapeHtml(r.keystone.name)}</span>
                ${r.primary.map(icon).join('')}
                <span class="dv-rune-sep">${escapeHtml(r.secondary_style)}</span>
                ${r.secondary.map(icon).join('')}
                ${r.shards.map(icon).join('')}
            </div>
            ${r.reason ? `<div class="dv-runes-reason">${escapeHtml(r.reason)}</div>` : ''}
            <div class="dv-runes-status${r.applied ? ' ok' : ''}" id="applyAiRunesStatus">${status}</div>
        </div>`;
}

function applyAiRunes() {
    if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.apply_ai_runes) return;
    const btn = document.getElementById('applyAiRunesBtn');
    if (btn) btn.disabled = true;
    window.pywebview.api.apply_ai_runes().then(res => {
        const curBtn = document.getElementById('applyAiRunesBtn');
        const status = document.getElementById('applyAiRunesStatus');
        if (curBtn) curBtn.disabled = false;
        if (status && res) {
            status.className = 'dv-runes-status ' + (res.ok ? 'ok' : 'error');
            status.innerText = res.message || '';
        }
    }).catch(() => {
        const curBtn = document.getElementById('applyAiRunesBtn');
        const status = document.getElementById('applyAiRunesStatus');
        if (curBtn) curBtn.disabled = false;
        if (status) {
            status.className = 'dv-runes-status error';
            status.innerText = 'Error al intentar aplicar las runas.';
        }
    });
}

function renderDraftVerdict(v, forceRender = false) {
    const card = verdictCard();
    if (!card) return;
    if (!v || v.status === 'idle' || v.status === 'waiting') return hideDraftVerdict();
    card.style.display = 'block';

    // Al entrar en partida (frozen), se auto-colapsa a 1 línea para dejar espacio a Build en Vivo y Estrategia
    const collapseContext = `${v.draft_key || ''}|${v.frozen ? '1' : '0'}`;
    if (verdictCollapseOverrideKey !== collapseContext) {
        verdictCollapsed = Boolean(v.frozen);
    }

    const renderKey = JSON.stringify([v, verdictCollapsed]);
    if (!forceRender && renderKey === verdictLastRenderKey) return;
    verdictLastRenderKey = renderKey;

    if (v.status !== 'ok') {
        card.innerHTML = `<div class="gp-header"><div class="gp-title">⚖️ Veredicto del draft</div></div>
            <div class="gp-status error">${escapeHtml(v.message || '')}</div>`;
        return;
    }

    verdictLastData = v;
    const ai = v.ai || v.ai_previous || {};
    const notes = ai.lanes || {};
    const lanes = [...(v.lanes || [])].sort((a,b) => Number(!!b.is_me) - Number(!!a.is_me)).map(l => `
        <div class="dv-lane ${l.is_me ? 'me' : ''}">
            <div class="dv-lane-name">${escapeHtml(l.lane_name)}${l.is_me ? ' (tú)' : ''}</div>
            <div class="dv-vs">${verdictChamp(l.ally, l.ally_inferred)}<span class="dv-x">vs</span>${verdictChamp(l.enemy, l.enemy_inferred)}</div>
            <div class="dv-wr ${verdictClass(l.label)}" title="${(l.patches || []).length > 1 ? escapeHtml(`Combinando parches · ${patchCompareText(l.patches)}`) : ''}">${l.winrate != null ? `${l.winrate}%` : '—'}<span>${escapeHtml(l.label)}</span></div>
            ${notes[l.lane_name] ? `<div class="dv-note">✨ ${escapeHtml(notes[l.lane_name])}</div>` : ''}
        </div>`).join('');
    // Barra: -8 (muy en contra) a +8 (muy a favor)
    const pct = Math.max(0, Math.min(100, 50 + (v.score || 0) * 6.25));
    const alerts = (v.alerts || []).map(a => `<div class="dv-alert ${a.good ? 'good' : 'bad'}">${a.good ? '✅' : '⚠️'} ${escapeHtml(a.text)}</div>`).join('');
    const bodyHtml = verdictCollapsed ? '' : `
        <div class="dv-bar"><div class="dv-bar-fill" style="width: ${pct}%"></div><div class="dv-bar-mid"></div></div>
        <div class="dv-bar-labels"><span>Rival mejor</span><span>Parejo</span><span>Nosotros mejor</span></div>
        ${v.warning ? `<div class="dv-warning">🚨 ${escapeHtml(v.warning)}</div>` : ''}
        ${verdictAiBox(v)}
        <div class="dv-lanes">${lanes || '<div class="gp-status">Sin matchups para comparar.</div>'}</div>
        <div class="dv-comp">
            <div><span class="gp-build-label">Tu equipo</span> ${escapeHtml(v.allies_comp?.summary || '—')}</div>
            <div><span class="gp-build-label">Rival</span> ${escapeHtml(v.enemies_comp?.summary || '—')}</div>
        </div>
        ${alerts}
        <div class="dv-foot">Datos medios de Lolalytics para estos campeones; no tiene en cuenta el nivel de cada jugador.</div>`;
    card.innerHTML = `
        <div class="gp-header">
            <div class="gp-title">⚖️ Veredicto del draft <span class="dv-badge ${v.label === 'Favorable' ? 'good' : v.label === 'Desfavorable' ? 'bad' : 'even'}">${escapeHtml(v.label)} ${v.score > 0 ? '+' : ''}${v.score}</span></div>
            <div class="gp-actions">
                ${v.frozen ? '<span class="dv-frozen">📌 Del draft de esta partida</span>'
                    : `<button class="gp-btn" id="verdictAiBtn" ${v.ai_pending || !v.ai_configured ? 'disabled' : ''}>${v.ai_pending ? '⏳ Analizando…' : '✨ Analizar con IA'}</button>`}
                <button class="gp-btn gp-btn-ghost" id="verdictCollapseBtn" title="Plegar o desplegar">${verdictCollapsed ? '▸ Ver' : '▾ Ocultar'}</button>
            </div>
        </div>
        ${bodyHtml}`;
    const btn = document.getElementById('verdictAiBtn');
    if (btn) btn.addEventListener('click', () => loadDraftVerdict(true));
    const colBtn = document.getElementById('verdictCollapseBtn');
    if (colBtn) colBtn.addEventListener('click', () => {
        verdictCollapsed = !verdictCollapsed;
        verdictCollapseOverrideKey = collapseContext;
        renderDraftVerdict(verdictLastData, true);
    });
    const runesBtn = document.getElementById('applyAiRunesBtn');
    if (runesBtn) runesBtn.addEventListener('click', applyAiRunes);
}

function loadDraftVerdict(forceAi = false) {
    if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.get_draft_verdict) return;
    if (gamePlanState.archived || verdictLoading) return;
    const reqId = ++verdictRequestId;
    verdictLoading = true;
    clearTimeout(verdictPoll);
    window.pywebview.api.get_draft_verdict(forceAi).then(v => {
        if (reqId !== verdictRequestId) return;
        verdictLoading = false;
        renderDraftVerdict(v);
        const scoutActive = document.getElementById('scout-tab')?.classList.contains('active');
        if (scoutActive && v && v.status === 'ok' && !v.frozen && v.ai_pending) {
            verdictPoll = setTimeout(() => loadDraftVerdict(false), 1500);
        }
    }).catch(() => {
        if (reqId === verdictRequestId) verdictLoading = false;
    });
}
