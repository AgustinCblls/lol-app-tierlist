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
    watchdog: null,
    loadingRendered: false,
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
    clearInterval(gamePlanState.timer);
    clearTimeout(gamePlanState.watchdog);
    gamePlanState.timer = null;
    gamePlanState.watchdog = null;
    gamePlanState.loading = false;
    gamePlanState.forcedPending = false;
    gamePlanState.loadingRendered = false;
    gamePlanState.requestId++;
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

    const rolesNote = data.roles_changed
        ? '<div class="gp-status error">⚠️ El juego confirmó posiciones distintas a las que se usaron. Pulsa «Regenerar» si quieres la estrategia corregida.</div>'
        : '';
    const body = gamePlanUsesNewView(data) ? gamePlanNewView(data) : `<div class="gp-list">${gamePlanClassicItems(data.plan)}</div>`;
    return `
        ${loadingNote}
        ${rolesNote}
        ${data.headline ? `<div class="gp-headline">${escapeHtml(data.headline)}</div>` : ''}
        ${body}
        ${gamePlanBuildHtml(data.items)}
    `;
}

// ------------------------------------------------------------------ vistas
// Clásica: los 5-6 puntos del plan. Nueva: resumen + línea de tiempo + curva de fuerza (misma respuesta de la IA).
const GAME_PLAN_VIEW_KEY = 'gamePlanView';

function gamePlanView() {
    try { return localStorage.getItem(GAME_PLAN_VIEW_KEY) === 'classic' ? 'classic' : 'new'; } catch (e) { return 'new'; }
}

function setGamePlanView(view) {
    try { localStorage.setItem(GAME_PLAN_VIEW_KEY, view); } catch (e) { /* sin almacenamiento: solo esta sesión */ }
    gamePlanState.view = view;
    renderGamePlanCard();
}

// Las estrategias generadas antes de la vista nueva no traen línea de tiempo: se ven en la clásica
function gamePlanHasNewView(data) {
    return !!(data && (data.timeline || data.summary));
}

function gamePlanUsesNewView(data) {
    return gamePlanHasNewView(data) && (gamePlanState.view || gamePlanView()) === 'new';
}

function gamePlanClassicItems(plan) {
    return (plan || []).map(item => `
        <div class="gp-item kind-${escapeHtml(item.kind)}">
            <span class="gp-item-icon">${GAME_PLAN_ICONS[item.kind] || '•'}</span>
            <div><strong>${escapeHtml(item.title)}</strong><span>${escapeHtml(item.text)}</span></div>
        </div>
    `).join('');
}

const GP_PHASE_NAMES = { '0-3': '0–3 min', '3-14': '3–14 min', '14-25': '14–25 min', '25+': '25+ min' };
const GP_EDGE = { ally: ['🟢', 'Tu equipo es más fuerte'], enemy: ['🔴', 'El rival es más fuerte'], even: ['🟡', 'Parejo'] };

function gamePlanNewView(data) {
    const s = data.summary;
    const summary = s ? `
        <div class="gp-summary">
            <div class="gp-sum do"><span>✅ Haz</span>${escapeHtml(s.do)}</div>
            <div class="gp-sum avoid"><span>❌ Evita</span>${escapeHtml(s.avoid)}</div>
            <div class="gp-sum goal"><span>🎯 Objetivo</span>${escapeHtml(s.goal)}</div>
        </div>` : '';
    const timeline = (data.timeline || []).map(t => {
        const [dot, label] = GP_EDGE[t.edge] || GP_EDGE.even;
        return `
            <div class="gp-phase edge-${escapeHtml(t.edge)}">
                <div class="gp-phase-time">${escapeHtml(GP_PHASE_NAMES[t.phase] || t.phase)}<span title="${label}">${dot}</span></div>
                <div class="gp-phase-text">${escapeHtml(t.text)}</div>
            </div>`;
    }).join('');
    const alerts = (data.plan || []).filter(p => p.kind === 'alert')
        .map(p => `<div class="gp-alert">⚠️ ${escapeHtml(p.text)}</div>`).join('');
    const details = (data.plan || []).length ? `
        <details class="gp-details"><summary>Ver el plan completo por categorías</summary>
            <div class="gp-list">${gamePlanClassicItems(data.plan)}</div>
        </details>` : '';
    return `
        ${summary}
        <div class="gp-new-grid">
            ${gamePlanPowerChart(data.power)}
            <div class="gp-timeline">${timeline || '<div class="gp-status">Sin línea de tiempo.</div>'}</div>
        </div>
        ${alerts}
        ${details}`;
}

// Curva de fuerza (1-5) de los dos equipos en early / mid / late, en SVG
function gamePlanPowerChart(power) {
    if (!power || !power.ally || !power.enemy) return '';
    const W = 240, H = 130, L = 26, R = 12, T = 12, B = 26;
    const xs = [L, (L + W - R) / 2, W - R];
    const clamp = v => Math.max(1, Math.min(5, Number(v) || 3));
    const y = v => T + (5 - clamp(v)) * (H - T - B) / 4;
    const pts = team => ['early', 'mid', 'late'].map((k, i) => `${xs[i]},${y(team[k])}`).join(' ');
    const dots = (team, cls) => ['early', 'mid', 'late'].map((k, i) => `<circle class="${cls}" cx="${xs[i]}" cy="${y(team[k])}" r="3.5"/>`).join('');
    const grid = [1, 2, 3, 4, 5].map(v => `<line class="gp-grid" x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/>`).join('');
    const labels = ['Early', 'Mid', 'Late'].map((t, i) => `<text class="gp-axis" x="${xs[i]}" y="${H - 8}" text-anchor="middle">${t}</text>`).join('');
    return `
        <div class="gp-power">
            <div class="gp-build-label">📈 Fuerza en el tiempo</div>
            <svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Curva de fuerza de los dos equipos">
                ${grid}${labels}
                <polyline class="gp-line-enemy" points="${pts(power.enemy)}"/>
                <polyline class="gp-line-ally" points="${pts(power.ally)}"/>
                ${dots(power.enemy, 'gp-dot-enemy')}${dots(power.ally, 'gp-dot-ally')}
            </svg>
            <div class="gp-legend"><span class="ally">● Tu equipo</span><span class="enemy">● Rival</span></div>
        </div>`;
}

// Build recomendada por la IA según los rivales (objetos ya validados contra Data Dragon)
function gamePlanGold(gold) {
    return gold ? `<span class="gp-gold">${Number(gold).toLocaleString('es-ES')} de oro</span>` : '';
}

// Build de la IA: inicio, build completa en orden de compra (botas incluidas), habilidades, situacionales (con el
// objeto al que reemplazan) y otras opciones habituales de Lolalytics.
// Las builds guardadas con versiones anteriores no traen todo: se muestra lo que haya.
function gamePlanBuildHtml(build) {
    if (!build) return '';
    const icon = (item) => `<img class="gp-item-img" src="${escapeHtml(item.icon)}" alt="" title="${escapeHtml(item.name)}" onerror="this.style.display='none'">`;
    const baseTag = (on) => on ? '<span class="gp-base-tag" title="Lo puso la app con los datos de Lolalytics: la IA no dio uno válido para este hueco">Lolalytics</span>' : '';
    const pct = (value) => `${Number(value).toLocaleString('es-ES', { maximumFractionDigits: 1 })}%`;
    // Situacional: qué objeto de la build dejarías de comprar para hacerle hueco
    const replacesTag = (item) => item.replaces
        ? `<span class="gp-change swap" title="Objeto de la build que cambiarías por este">🔁 en lugar de ${escapeHtml(item.replaces)}</span>` : '';
    // Qué cambió la IA frente a la build habitual de Lolalytics
    const changeTag = (item) => {
        const c = item.change;
        if (!c) return '';
        const text = { instead: `🔁 en vez de ${c.of || ''}`, earlier: '⬆️ antes de lo habitual',
                       later: '⬇️ más tarde de lo habitual', new: '✨ fuera de lo habitual',
                       fixed: `🔧 corregido (la IA puso ${c.of || ''})` }[c.kind];
        const title = c.kind === 'fixed'
            ? 'La app cambió las botas que eligió la IA porque protegían contra el tipo de daño que el rival casi no tiene'
            : 'Cambio de la IA frente a la build más jugada en Lolalytics';
        return text ? `<span class="gp-change ${c.kind}" title="${escapeHtml(title)}">${escapeHtml(text)}</span>` : '';
    };
    // Aviso de la app: el objeto da una resistencia que casi no sirve contra este rival
    const warnLine = (item) => item.warning ? `<span class="gp-warn">⚠️ ${escapeHtml(item.warning)}</span>` : '';
    const usualLine = (text) => text ? `<div class="gp-usual">Habitual en Lolalytics: ${escapeHtml(text)}</div>` : '';
    const withReason = (item) => `
        <div class="gp-build-row">
            ${icon(item)}
            <div><strong>${escapeHtml(item.name)} ${gamePlanGold(item.gold)} ${baseTag(item.from_base)} ${replacesTag(item)}</strong><span>${escapeHtml(item.reason || '')}</span>${warnLine(item)}</div>
        </div>`;

    // Inicio: objetos con su cantidad y el oro que usan (de 500)
    const starting = build.starting || [];
    const startGold = starting.reduce((sum, i) => sum + (i.gold || 0) * (i.count || 1), 0);
    const startHtml = starting.length ? `
        <div class="gp-build-label">Inicio ${startGold ? `<span class="gp-build-sub">${startGold} de 500 de oro</span>` : ''} ${baseTag(build.starting_from_base)}</div>
        <div class="gp-start-list">${starting.map(i => `
            <div class="gp-start-item" title="${escapeHtml(i.name)}">${icon(i)}<span>${(i.count || 1) > 1 ? `${i.count}× ` : ''}${escapeHtml(i.name)}</span></div>`).join('')}
        </div>
        ${usualLine(build.starting_usual)}` : '';

    // Orden de compra: el core numerado y las botas en el lugar en que se compran
    const steps = (build.core || []).map((item, index) => ({ item, label: String(index + 1) }));
    if (build.boots) {
        const at = build.boots_after == null ? steps.length : Math.min(build.boots_after, steps.length);
        steps.splice(at, 0, { item: build.boots, label: '👢', boots: true });
    }
    const orderHtml = steps.map(s => `
        <div class="gp-order-row ${s.boots ? 'boots' : ''}">
            <span class="gp-step">${s.label}</span>
            ${icon(s.item)}
            <div><strong>${escapeHtml(s.item.name)} ${gamePlanGold(s.item.gold)} ${baseTag(s.item.from_base)} ${changeTag(s.item)}</strong>
                ${s.item.reason ? `<span>${escapeHtml(s.item.reason)}</span>` : ''}${warnLine(s.item)}</div>
        </div>`).join('');

    // Habilidades: prioridad para subirlas (la R siempre que se pueda)
    const skills = build.skills;
    const skillsHtml = skills ? `
        <div class="gp-build-label">Habilidades ${baseTag(skills.from_base)}</div>
        <div class="gp-skills">${skills.order.split('>').map(k => `<span class="gp-skill">${escapeHtml(k.trim())}</span>`).join('<span class="gp-skill-sep">›</span>')}
            <span class="gp-skill-r">R siempre que puedas</span></div>
        ${skills.reason ? `<div class="gp-skill-reason">${escapeHtml(skills.reason)}</div>` : ''}
        ${usualLine(skills.usual)}` : '';

    // Otras opciones: objetos que también construye tu campeón en tu rol, con su popularidad y winrate
    const options = build.options || [];
    const optionsHtml = options.length ? `
        <div class="gp-build-label">Otras opciones habituales <span class="gp-build-sub gp-muted">Lolalytics: % de partidas en que se compra · % de victorias</span></div>
        <div class="gp-options">${options.map(o => `
            <div class="gp-option" title="${escapeHtml(o.name)}: lo compra el ${pct(o.pick)} de los jugadores de tu campeón en tu rol, que ganan el ${pct(o.wr)} de esas partidas">
                ${icon(o)}<div><strong>${escapeHtml(o.name)}</strong><span>${pct(o.pick)} · ${pct(o.wr)} WR</span></div>
            </div>`).join('')}
        </div>` : '';
    const fullBuild = (build.core || []).length + (build.boots ? 1 : 0) >= 6;

    return `
        <div class="gp-build">
            <div class="gp-build-header">
                <span>🛡️ Build contra este equipo</span>
                <button class="gp-btn gp-btn-ghost" id="injectAiBuildBtn" title="Añade esta build a la tienda del juego (tecla P)">📦 Inyectar en la tienda</button>
            </div>
            <div class="gp-build-grid">
                <div>
                    ${startHtml}
                    <div class="gp-build-label">${fullBuild ? 'Build completa · orden de compra' : 'Orden de compra'}</div>
                    <div class="gp-order">${orderHtml || '<span class="gp-status">—</span>'}</div>
                </div>
                <div>
                    ${skillsHtml}
                    <div class="gp-build-label">Situacionales <span class="gp-build-sub gp-muted">para cambiar según la partida</span></div>
                    ${(build.situational || []).map(withReason).join('') || '<span class="gp-status">—</span>'}
                </div>
            </div>
            ${optionsHtml}
            <div class="gp-status" id="injectAiBuildStatus"></div>
        </div>`;
}

function injectAiBuild() {
    if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.inject_ai_item_set) return;
    const btn = document.getElementById('injectAiBuildBtn');
    if (btn) btn.disabled = true;
    window.pywebview.api.inject_ai_item_set().then(res => {
        const curBtn = document.getElementById('injectAiBuildBtn');
        const status = document.getElementById('injectAiBuildStatus');
        if (curBtn) curBtn.disabled = false;
        if (status && res) {
            status.className = res.ok ? 'gp-status' : 'gp-status error';
            status.innerText = res.message || '';
        }
    }).catch(() => {
        const curBtn = document.getElementById('injectAiBuildBtn');
        const status = document.getElementById('injectAiBuildStatus');
        if (curBtn) curBtn.disabled = false;
        if (status) {
            status.className = 'gp-status error';
            status.innerText = 'Error al inyectar la build en la tienda.';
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
                ${hasPlan && gamePlanHasNewView(gamePlanState.lastData) ? `<div class="gp-view-switch" role="group" aria-label="Vista de la estrategia">
                    <button class="${gamePlanUsesNewView(gamePlanState.lastData) ? 'active' : ''}" data-view="new" title="Resumen, fases y curva de fuerza">Nueva</button>
                    <button class="${gamePlanUsesNewView(gamePlanState.lastData) ? '' : 'active'}" data-view="classic" title="Los puntos por categorías, como antes">Clásica</button>
                </div>` : ''}
                ${hasPlan ? `<button class="gp-btn gp-btn-ghost" id="gamePlanCollapseBtn" title="Plegar o desplegar">${gamePlanState.collapsed ? '▸ Ver' : '▾ Ocultar'}</button>` : ''}
                <button class="gp-btn" id="gamePlanBtn" ${btn.disabled ? 'disabled' : ''}>${btn.label}</button>
            </div>
        </div>
        <div class="gp-body" style="${hasPlan && gamePlanState.collapsed ? 'display: none;' : ''}">${gamePlanBody()}</div>
    `;
    if (btn.action) document.getElementById('gamePlanBtn').addEventListener('click', btn.action);
    const injectBtn = document.getElementById('injectAiBuildBtn');
    if (injectBtn) injectBtn.addEventListener('click', injectAiBuild);
    card.querySelectorAll('.gp-view-switch button').forEach(b => b.addEventListener('click', () => setGamePlanView(b.dataset.view)));
    const collapse = document.getElementById('gamePlanCollapseBtn');
    if (collapse) collapse.addEventListener('click', () => {
        gamePlanState.collapsed = !gamePlanState.collapsed;
        renderGamePlanCard();
    });
}

function finishGamePlanRequest(requestId, data) {
    if (requestId !== gamePlanState.requestId) return;  // respuesta de una petición ya descartada
    gamePlanState.loading = false;
    gamePlanState.loadingRendered = false;
    clearInterval(gamePlanState.timer);
    clearTimeout(gamePlanState.watchdog);
    gamePlanState.timer = null;
    gamePlanState.watchdog = null;
    if (data) gamePlanState.lastData = data;
    if (gamePlanState.forcedPending) {
        gamePlanState.forcedPending = false;
        return loadGamePlan(true);
    }
    renderGamePlanCard();
}

// Actualiza solo el texto del contador cada segundo sin destruir el DOM de la tarjeta
function tickGamePlanTimer() {
    if (!gamePlanState.loading) return;
    if (Date.now() - gamePlanState.startedAt <= 700) return;
    if (!gamePlanState.loadingRendered) {
        gamePlanState.loadingRendered = true;
        renderGamePlanCard();
        return;
    }
    const btn = document.getElementById('gamePlanBtn');
    if (btn && btn.disabled) {
        const secs = Math.floor((Date.now() - gamePlanState.startedAt) / 1000);
        btn.textContent = `⏳ Generando… ${secs}s`;
    } else {
        renderGamePlanCard();
    }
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
    gamePlanState.loadingRendered = false;
    gamePlanState.startedAt = Date.now();
    // Las peticiones automáticas suelen responder al instante desde la caché: solo se muestra
    // el estado "generando" si tarda más de un momento o si la pidió el usuario
    if (force) {
        gamePlanState.loadingRendered = true;
        renderGamePlanCard();
    }
    gamePlanState.timer = setInterval(tickGamePlanTimer, 1000);
    gamePlanState.watchdog = setTimeout(() => finishGamePlanRequest(requestId, {
        status: 'error', message: 'La IA tardó demasiado en responder. Pulsa «Reintentar».'
    }), GAME_PLAN_TIMEOUT_MS);

    window.pywebview.api.get_game_plan(force).then(data => {
        finishGamePlanRequest(requestId, data);
    }).catch(err => {
        finishGamePlanRequest(requestId, { status: 'error', message: String(err) });
    });
}
