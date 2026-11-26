// 7. Estrategia de partida generada por IA (Claude o Gemini) (se muestra encima del scouting)
const GAME_PLAN_ICONS = {
    route: '🎯', lane: '🎯', rival: '⚔️', win_condition: '👑',
    teamfight: '🛡️', objectives: '🐉', alert: '⚠️'
};
// Si el backend no responde en este tiempo, se libera el botón para poder reintentar
const GAME_PLAN_TIMEOUT_MS = 90000;

const gamePlanState = {
    loading: false,
    forcedPending: false,   // el usuario pidió regenerar mientras había otra petición en curso
    startedAt: 0,
    timer: null,
    requestId: 0,
    lastData: null,         // última respuesta mostrada (plan, error, espera...)
    collapsed: false,
};

function gamePlanCard() {
    return document.getElementById('gamePlanCard');
}

function hideGamePlan() {
    const card = gamePlanCard();
    if (card) card.style.display = 'none';
    gamePlanState.lastData = null;
}

function formatClock(epochSeconds) {
    if (!epochSeconds) return '';
    return new Date(epochSeconds * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

// Texto y acción del botón según el estado actual
function gamePlanButton() {
    const data = gamePlanState.lastData;
    if (gamePlanState.loading) {
        const secs = Math.floor((Date.now() - gamePlanState.startedAt) / 1000);
        return { label: `⏳ Generando… ${secs}s`, disabled: true };
    }
    if (data && data.status === 'not_configured') return { label: '⚙️ Configurar IA', action: () => openAiKeyPanel(true) };
    if (data && data.status === 'error') return { label: '🔄 Reintentar', action: () => loadGamePlan(true) };
    if (data && data.status === 'ok') return { label: '🔄 Regenerar', action: () => loadGamePlan(true) };
    return { label: '✨ Generar ahora', action: () => loadGamePlan(true) };
}

function gamePlanBody() {
    const data = gamePlanState.lastData;
    const loadingNote = gamePlanState.loading
        ? `<div class="gp-status gp-loading"><span class="gp-spinner"></span>La IA está preparando tu estrategia...${gamePlanState.forcedPending ? ' (luego se regenera con tu pedido)' : ''}</div>`
        : '';

    if (!data) return loadingNote || '<div class="gp-status">Esperando datos de la partida...</div>';
    if (data.status === 'waiting' || data.status === 'not_configured') {
        return `<div class="gp-status">${escapeHtml(data.message)}</div>${loadingNote}`;
    }
    if (data.status === 'error') {
        return `<div class="gp-status error">⚠️ ${escapeHtml(data.message)}</div>${loadingNote}`;
    }

    const items = (data.plan || []).map(item => `
        <div class="gp-item kind-${escapeHtml(item.kind)}">
            <span class="gp-item-icon">${GAME_PLAN_ICONS[item.kind] || '•'}</span>
            <div><strong>${escapeHtml(item.title)}</strong><span>${escapeHtml(item.text)}</span></div>
        </div>
    `).join('');
    const rolesNote = data.roles_changed
        ? '<div class="gp-status error">⚠️ El juego confirmó posiciones distintas a las que se usaron. Pulsa «Regenerar» si quieres la estrategia corregida.</div>'
        : '';
    return `
        ${loadingNote}
        ${rolesNote}
        ${data.headline ? `<div class="gp-headline">${escapeHtml(data.headline)}</div>` : ''}
        <div class="gp-list">${items}</div>
        ${gamePlanBuildHtml(data.items)}
    `;
}

// Build recomendada por la IA según los rivales (objetos ya validados contra Data Dragon)
function gamePlanBuildHtml(build) {
    if (!build) return '';
    const icon = (item) => `<img class="gp-item-img" src="${escapeHtml(item.icon)}" alt="" title="${escapeHtml(item.name)}" onerror="this.style.display='none'">`;
    const withReason = (item) => `
        <div class="gp-build-row">
            ${icon(item)}
            <div><strong>${escapeHtml(item.name)}</strong><span>${escapeHtml(item.reason || '')}</span></div>
        </div>`;
    const core = (build.core || []).map(item => `<div class="gp-core-item">${icon(item)}<span>${escapeHtml(item.name)}</span></div>`).join('');
    return `
        <div class="gp-build">
            <div class="gp-build-header">
                <span>🛡️ Build contra este equipo</span>
                <button class="gp-btn gp-btn-ghost" id="injectAiBuildBtn" title="Añade esta build a la tienda del juego (tecla P)">📦 Inyectar en la tienda</button>
            </div>
            <div class="gp-build-grid">
                <div>
                    <div class="gp-build-label">Core</div>
                    <div class="gp-core-list">${core || '<span class="gp-status">—</span>'}</div>
                    ${build.boots ? `<div class="gp-build-label">Botas</div>${withReason(build.boots)}` : ''}
                </div>
                <div>
                    <div class="gp-build-label">Situacionales</div>
                    ${(build.situational || []).map(withReason).join('') || '<span class="gp-status">—</span>'}
                </div>
            </div>
            <div class="gp-status" id="injectAiBuildStatus"></div>
        </div>`;
}

function injectAiBuild() {
    const status = document.getElementById('injectAiBuildStatus');
    const btn = document.getElementById('injectAiBuildBtn');
    if (btn) btn.disabled = true;
    window.pywebview.api.inject_ai_item_set().then(res => {
        if (btn) btn.disabled = false;
        if (status) {
            status.className = res.ok ? 'gp-status' : 'gp-status error';
            status.innerText = res.message;
        }
    });
}

function gamePlanMeta() {
    const data = gamePlanState.lastData;
    if (!data || data.status !== 'ok') return '';
    const phase = data.phase === 'in_game' ? 'Pantalla de carga' : 'Selección de campeones';
    const when = formatClock(data.generated_at);
    return [data.provider || 'IA', data.model, phase, when && `generado ${when}`].filter(Boolean).map(escapeHtml).join(' • ');
}

function renderGamePlanCard() {
    const card = gamePlanCard();
    if (!card) return;
    const btn = gamePlanButton();
    const hasPlan = gamePlanState.lastData && gamePlanState.lastData.status === 'ok';
    card.style.display = 'block';
    card.innerHTML = `
        <div class="gp-header">
            <div class="gp-title">🧠 Estrategia de Partida <span class="gp-meta">${gamePlanMeta()}</span></div>
            <div class="gp-actions">
                ${hasPlan ? `<button class="gp-btn gp-btn-ghost" id="gamePlanCollapseBtn" title="Plegar o desplegar">${gamePlanState.collapsed ? '▸ Ver' : '▾ Ocultar'}</button>` : ''}
                <button class="gp-btn" id="gamePlanBtn" ${btn.disabled ? 'disabled' : ''}>${btn.label}</button>
            </div>
        </div>
        <div class="gp-body" style="${hasPlan && gamePlanState.collapsed ? 'display: none;' : ''}">${gamePlanBody()}</div>
    `;
    if (btn.action) document.getElementById('gamePlanBtn').addEventListener('click', btn.action);
    const injectBtn = document.getElementById('injectAiBuildBtn');
    if (injectBtn) injectBtn.addEventListener('click', injectAiBuild);
    const collapse = document.getElementById('gamePlanCollapseBtn');
    if (collapse) collapse.addEventListener('click', () => {
        gamePlanState.collapsed = !gamePlanState.collapsed;
        renderGamePlanCard();
    });
}

function finishGamePlanRequest(requestId, data) {
    if (requestId !== gamePlanState.requestId) return;  // respuesta de una petición ya descartada
    gamePlanState.loading = false;
    clearInterval(gamePlanState.timer);
    gamePlanState.timer = null;
    if (data) gamePlanState.lastData = data;
    if (gamePlanState.forcedPending) {
        gamePlanState.forcedPending = false;
        return loadGamePlan(true);
    }
    renderGamePlanCard();
}

// force=true: pedir aunque falten picks rivales, ya haya un plan o la última petición haya fallado
function loadGamePlan(force = false) {
    if (!window.pywebview || !window.pywebview.api) return;
    if (gamePlanState.loading) {
        // Hay una petición en curso (quizá automática): el pedido del usuario se lanza al terminar
        if (force) {
            gamePlanState.forcedPending = true;
            renderGamePlanCard();
        }
        return;
    }

    const requestId = ++gamePlanState.requestId;
    gamePlanState.loading = true;
    gamePlanState.startedAt = Date.now();
    // Las peticiones automáticas suelen responder al instante desde la caché: solo se muestra
    // el estado "generando" si tarda más de un momento o si la pidió el usuario
    if (force) renderGamePlanCard();
    gamePlanState.timer = setInterval(() => {
        if (Date.now() - gamePlanState.startedAt > 700) renderGamePlanCard();
    }, 1000);
    const watchdog = setTimeout(() => finishGamePlanRequest(requestId, {
        status: 'error', message: 'La IA tardó demasiado en responder. Pulsa «Reintentar».'
    }), GAME_PLAN_TIMEOUT_MS);

    window.pywebview.api.get_game_plan(force).then(data => {
        clearTimeout(watchdog);
        finishGamePlanRequest(requestId, data);
    }).catch(err => {
        clearTimeout(watchdog);
        finishGamePlanRequest(requestId, { status: 'error', message: String(err) });
    });
}
