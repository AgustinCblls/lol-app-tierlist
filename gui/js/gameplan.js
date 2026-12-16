// 7. Estrategia de partida generada por IA (Claude o Gemini) (se muestra encima del scouting)
const GAME_PLAN_ICONS = {
    route: '🎯', lane: '🎯', rival: '⚔️', win_condition: '👑',
    teamfight: '🛡️', objectives: '🐉', alert: '⚠️'
};
// Si el backend no responde en este tiempo, se libera el botón para poder reintentar
const GAME_PLAN_TIMEOUT_MS = 90000;

const gamePlanState = {
    loading: false,
    archived: false,
    phase: null,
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
    gamePlanState.phase = null;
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
    if (data && data.status === 'not_configured') return { label: 'Configurar IA', action: async () => { if (desktop.compact) await byId('compactBtn').onclick(); goTab('settings'); openAiKeyPanel(true); } };
    if (data && data.status === 'error') return { label: '🔄 Reintentar', action: () => loadGamePlan(true) };
    if (data && data.status === 'ok') return { label: '🔄 Regenerar', action: () => loadGamePlan(true) };
    return { label: '✨ Generar ahora', action: () => loadGamePlan(true) };
}

function gamePlanBody() {
    const data = gamePlanState.lastData;
    const loadingNote = gamePlanState.loading
        ? `<div class="gp-status gp-loading"><span class="gp-spinner"></span>La IA está preparando tu estrategia...</div>`
        : '';

    if (!data) return loadingNote || '<div class="gp-status">Esperando datos de la partida...</div>';
    if (data.status === 'waiting' || data.status === 'not_configured') {
        return `<div class="gp-status">${escapeHtml(data.message)}</div>${loadingNote}`;
    }
    if (data.status === 'error') {
        return `<div class="gp-status error">⚠️ ${escapeHtml(data.message)}</div>${loadingNote}`;
    }

    const rolesNote = !gamePlanState.archived && data.roles_changed
        ? '<div class="gp-status error">⚠️ El juego confirmó posiciones distintas a las que se usaron. Pulsa «Regenerar» si quieres la estrategia corregida.</div>'
        : '';
    const view = currentPlanView(data);
    let body;
    if (view === 'build') body = gamePlanBuildHtml(data.items);
    else if (view === 'phases') body = gamePlanPhases(data);
    else if (view === 'classic') {
        body = `${data.headline ? `<div class="gp-headline">${escapeHtml(data.headline)}</div>` : ''}
            <div class="gp-list">${gamePlanClassicItems(data.plan)}</div>`;
    } else body = gamePlanSummary(data);
    return loadingNote + rolesNote + body;
}

const GAME_PLAN_VIEW_KEY = 'gamePlanView';

function planViews(data) {
    const views = [];
    if (data.summary) views.push(['new', 'Resumen']);
    if (data.timeline?.length) views.push(['phases', 'Fases']);
    if (data.items) views.push(['build', 'Build']);
    if (data.plan?.length) views.push(['classic', 'Clásica']);
    return views;
}

function currentPlanView(data) {
    if (desktop.compact) return data.summary ? 'new' : 'classic';
    let preferred = gamePlanState.view;
    try { preferred ||= localStorage.getItem(GAME_PLAN_VIEW_KEY); } catch {}
    if (planViews(data).some(([id]) => id === preferred)) return preferred;
    return data.summary ? 'new' : data.plan?.length ? 'classic' : 'phases';
}

function setGamePlanView(view) {
    if (['classic', 'new'].includes(view)) {
        try { localStorage.setItem(GAME_PLAN_VIEW_KEY, view); } catch {}
    }
    gamePlanState.view = view;
    gamePlanState.collapsed = false;
    renderGamePlanCard();
    gamePlanCard().querySelector(`.gp-view-switch [data-view="${view}"]`)?.focus({preventScroll:true});
}

function gamePlanNav(data) {
    const views = planViews(data);
    if (views.length < 2) return '';
    const selected = currentPlanView(data);
    return `<div class="gp-view-switch" role="group" aria-label="Vista de la estrategia">${views.map(([id, label]) =>
        `<button class="${id === selected ? 'active' : ''}" aria-pressed="${id === selected}" data-view="${id}">${label}</button>`
    ).join('')}</div>`;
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
const GP_EDGE = { ally: ['🟢', 'Ventaja estimada de tu equipo'], enemy: ['🔴', 'Ventaja estimada del rival'], even: ['🟡', 'Parejo'] };

// No priorizar una orden que depende de una definitiva en el primer tramo de la Grieta.
// Conservar el texto original para campeones que sí pueden usar la R desde el inicio.
function phaseAdvice(step) {
    const text = step.text || '';
    if (step.phase !== '0-3' || !gamePlanState.rift || !/\b(?:tu|la) (?:R|definitiva)(?!\p{L})/iu.test(text)
        || /\bnivel (?:6|seis)\b/i.test(text)) return escapeHtml(text);
    const parts = text.split(/(?<=[.!?])\s+|,\s+(?=reservando|guardando|usando)/i);
    const safe = parts.filter(part => !/(?<!\p{L})(?:R|definitiva)(?!\p{L})/iu.test(part))
        .map(part => /[.!?]$/.test(part) ? part : part + '.').join(' ');
    return `${escapeHtml(safe)}<details class="gp-early"><summary>Si tu R se desbloquea al nivel 6, ignorá la indicación sobre la R en esta fase.</summary>${escapeHtml(text)}</details>`;
}

function tacticalSummary(data) {
    const cards = (data.priorities || []).map(p => `<div class="gp-priority ${p.kind === 'ally' ? 'ally' : ''}">
        <div>${face(p.champion)}<div><small>${escapeHtml(p.label)}${p.inferred ? ' · probable' : ''}</small>
        <strong>${escapeHtml(p.champion)}</strong></div></div>
        <p>${escapeHtml(p.text)}</p></div>`).join('');
    return `${data.combo ? `<div class="gp-combo"><b>Combo</b> ${escapeHtml(data.combo)}</div>` : ''}
        ${cards ? `<div class="gp-priorities">${cards}</div>` : ''}
        ${data.memory ? `<p class="gp-memory">Tu historial al generar el plan · ${escapeHtml(data.memory)}</p>` : ''}`;
}

function gamePlanSummary(data) {
    const s = data.summary;
    const summary = s ? `
        <div class="gp-summary">
            <div class="gp-sum do"><span>Qué hacer</span>${escapeHtml(s.do || "Sin indicación verificada")}</div>
            <div class="gp-sum avoid"><span>Qué evitar</span>${escapeHtml(s.avoid || "Sin indicación verificada")}</div>
            <div class="gp-sum goal"><span>Cómo ganar</span>${escapeHtml(s.goal || "Sin indicación verificada")}</div>
        </div>` : '';
    const current = data.timeline?.find(t => t.phase === gamePlanState.phase);
    const focus = current || data.timeline?.[0];
    const cue = focus ? `<div class="gp-cue">
        <strong>${current ? 'Ahora' : 'Inicio'} · ${escapeHtml(GP_PHASE_NAMES[focus.phase] || focus.phase)}</strong>
        <div class="gp-cue-body">${phaseAdvice(focus)}</div><button class="gp-btn gp-btn-ghost" data-view="phases">Ver fases</button>
    </div>` : '';
    const build = data.items;
    if (!build) return summary + cue + tacticalSummary(data);
    const route = purchaseSteps(build).map(({item}) => `<span class="gp-quick-item">
        ${item.icon ? `<img src="${escapeHtml(item.icon)}" alt="" onerror="this.hidden=true">` : ''}
        ${escapeHtml(itemName(item))}</span>`).join('<span aria-hidden="true">›</span>');
    return summary + cue + `<div class="gp-quick">
        <div class="gp-quick-head"><strong>Orden de compra</strong>
        ${build.skills?.order ? `<span>Habilidades <b>${escapeHtml(build.skills.order)}</b></span>` : ''}
        <button class="gp-btn gp-btn-ghost" data-view="build">Ver build</button></div>
        <div class="gp-route">${route}</div></div>${tacticalSummary(data)}`;
}

function updatePlanPhase(seconds) {
    const phase = seconds == null || gamePlanState.archived ? null
        : seconds < 180 ? '0-3' : seconds < 840 ? '3-14' : seconds < 1500 ? '14-25' : '25+';
    if (gamePlanState.phase === phase) return;
    gamePlanState.phase = phase;
    const data = gamePlanState.lastData;
    if (data?.status === 'ok' && ['new','phases'].includes(currentPlanView(data))) renderGamePlanCard();
}

const GP_LANES = {top:'Top', jungle:'Jungla', middle:'Mid', bottom:'ADC', support:'Soporte'};
const GP_OUTLOOK = {ally:['↑', 'Ventaja'], even:['≈', 'Parejo'], enemy:['↓', 'Desventaja']};

function forecastMark(edge) {
    const [mark, label] = GP_OUTLOOK[edge] || ['·', 'Sin datos'];
    return `<span class="gp-signal ${escapeHtml(edge)}" role="img" title="${label}" aria-label="${label}">${mark}</span>`;
}

function gamePlanMatchups(data) {
    const pairs = data.matchups || {};
    const phases = data.timeline || [];
    const roles = Object.keys(GP_LANES).filter(role => pairs[role]?.ally && pairs[role]?.enemy);
    if (!roles.length || !gamePlanState.rift) return '';
    const detailed = phases.some(t => t.lanes != null);
    const current = t => gamePlanState.phase === t.phase ? ' class="current"' : '';
    const headings = detailed ? phases.map(t => `<th scope="col"${current(t)}>${escapeHtml(GP_PHASE_NAMES[t.phase])}${current(t) ? ' · Ahora' : ''}</th>`).join('')
        : '<th scope="col">Lectura del draft</th>';
    const rows = roles.map(role => {
        const pair = pairs[role];
        const duel = `<th scope="row"><div class="gp-duel-title">${GP_LANES[role]}${pair.inferred ? ' · probable' : ''}</div>
            <div class="gp-duel"><span>${escapeHtml(pair.ally)}</span> vs. <span>${escapeHtml(pair.enemy)}</span></div></th>`;
        if (!detailed) {
            const note = pair.note || pair.label || (pair.changed ? 'El cruce cambió al cargar la partida.' : 'Sin análisis de este cruce.');
            return `<tr>${duel}<td>${escapeHtml(note)}</td></tr>`;
        }
        const cells = phases.map(t => {
            const f = t.lanes?.[role];
            return `<td${current(t)}>${f?.text ? `<div class="gp-projection">${forecastMark(f.edge)}<span>${escapeHtml(f.text)}</span></div>`
                : '<span class="gp-no-data">Sin pronóstico</span>'}</td>`;
        }).join('');
        return `<tr>${duel}${cells}</tr>`;
    }).join('');
    const legend = Object.entries(GP_OUTLOOK).map(([k,v]) => `<span>${forecastMark(k)}${v[1]}</span>`).join('');
    return `<section class="gp-forecasts">
        <div class="gp-forecast-head"><strong>${detailed ? 'Pronóstico por línea' : 'Enfrentamientos de la partida'}</strong>
        ${detailed ? `<div class="gp-forecast-key">${legend}</div>` : ''}</div>
        <table aria-label="Enfrentamientos por línea"><thead><tr><th scope="col">Aliado vs. rival</th>${headings}</tr></thead><tbody>${rows}</tbody></table>
        <p class="gp-memory">${detailed ? 'Ventaja estimada para tu lado en cada fase. Las rotaciones y compras pueden cambiar el pronóstico.'
            : 'Este plan anterior no incluye previsiones por fase. Se muestran las notas disponibles para los cruces que coinciden.'}${roles.length < 5 ? ' Faltan posiciones por confirmar.' : ''}</p>
    </section>`;
}

function gamePlanPhases(data) {
    const timeline = (data.timeline || []).map(t => {
        const [dot, label] = GP_EDGE[t.edge] || GP_EDGE.even;
        return `
            <div class="gp-phase edge-${escapeHtml(t.edge)}" ${gamePlanState.phase === t.phase ? 'aria-current="step"' : ''}>
                <div class="gp-phase-time">${escapeHtml(GP_PHASE_NAMES[t.phase] || t.phase)}<span role="img" aria-label="${label}" title="${label}">${dot}</span></div>
                <div class="gp-phase-text"><div class="gp-team-read">${escapeHtml(t.team || label)}</div>
                    <div class="gp-personal"><b>Tu acción</b> ${phaseAdvice(t)}</div></div>
            </div>`;
    }).join('');
    return `<div class="gp-new-grid ${data.power ? '' : 'no-chart'}">
        ${gamePlanPowerChart(data.power)}<div class="gp-timeline">${timeline}</div></div>${gamePlanMatchups(data)}`;
}

// Curva de fuerza (1-5) de los dos equipos en early / mid / late, en SVG
function gamePlanPowerChart(power) {
    if (!power || !power.ally || !power.enemy) return '';
    const W = 240, H = 130, L = 26, R = 19, T = 12, B = 26;
    const xs = [L, (L + W - R) / 2, W - R];
    const clamp = v => Math.max(1, Math.min(5, Number(v) || 3));
    const y = v => T + (5 - clamp(v)) * (H - T - B) / 4;
    const pts = team => ['early', 'mid', 'late'].map((k, i) => `${xs[i]},${y(team[k])}`).join(' ');
    const dots = (team, cls) => ['early', 'mid', 'late'].map((k, i) => `<circle class="${cls}" cx="${xs[i]}" cy="${y(team[k])}" r="3.5"/>`).join('');
    const grid = [1, 2, 3, 4, 5].map(v => `<line class="gp-grid" x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/>`).join('');
    const labels = ['Inicio', 'Medio', 'Final'].map((t, i) => `<text class="gp-axis" x="${xs[i]}" y="${H - 8}" text-anchor="middle">${t}</text>`).join('');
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
function purchaseSteps(build) {
    const steps = (build.core || []).map((item, index) => ({ item, label: String(index + 1) }));
    if (build.boots) {
        const at = build.boots_after == null ? steps.length : Math.min(build.boots_after, steps.length);
        steps.splice(at, 0, { item: build.boots, label: '👢', boots: true });
    }
    return steps;
}

function itemAdvice(item) {
    const reason = item.reason && !item.from_base ? `<span>${escapeHtml(item.reason)}</span>` : '';
    const tags = (item.stats || []).map(stat=>`<span>${escapeHtml(stat)}</span>`).join('');
    const targets = item.targets?.length ? `<b>Ante ${item.targets.map(escapeHtml).join(' · ')}</b>` : '';
    const timing = item.timing ? `<div class="gp-timing">${escapeHtml(item.timing)}</div>` : '';
    return `${reason}${timing}${tags || targets ? `<div class="gp-stats">${targets}${tags}</div>` : ''}
        ${item.corrected ? '<small class="gp-verified">Motivo corregido con datos del parche</small>' : ''}`;
}

function gamePlanBuildHtml(build) {
    if (!build) return '';
    const icon = (item) => `<img class="gp-item-img" src="${escapeHtml(item.icon)}" alt="" title="${escapeHtml(itemName(item))}" onerror="this.style.display='none'">`;
    const baseTag = (on) => on ? '<span class="gp-base-tag" title="Lo puso la app con los datos de Lolalytics: la IA no dio uno válido para este hueco">Lolalytics</span>' : '';
    const pct = (value) => `${Number(value).toLocaleString('es-ES', { maximumFractionDigits: 1 })}%`;
    // Situacional: qué objeto de la build dejarías de comprar para hacerle hueco
    const stepsByName = new Map(purchaseSteps(build).map(({item}) => [item.name, item]));
    const replacesTag = (item) => item.replaces && (!stepsByName.get(item.replaces)?.quest || item.quest)
        ? `<span class="gp-change swap" title="Objeto de la build que cambiarías por este">🔁 en lugar de ${escapeHtml(itemName(stepsByName.get(item.replaces) || {name:item.replaces}))}</span>` : '';
    // Qué cambió la IA frente a la build habitual de Lolalytics
    const changeTag = (item) => {
        const c = item.change;
        if (!c) return '';
        const usual = itemName({id:item.usual_id, name:c.of || ''});
        const text = { instead: `🔁 en vez de ${usual}`, earlier: '⬆️ antes de lo habitual',
                       later: '⬇️ más tarde de lo habitual', new: '✨ fuera de lo habitual',
                       fixed: `🔧 corregido (la IA puso ${usual})` }[c.kind];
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
            <div><strong>${escapeHtml(itemName(item))} ${item.quest ? '<span class="gp-base-tag">Mejora de misión</span>' : gamePlanGold(item.gold)} ${baseTag(item.from_base)} ${replacesTag(item)}</strong>${itemAdvice(item)}${warnLine(item)}</div>
        </div>`;

    // Inicio: objetos con su cantidad y el oro que usan (de 500)
    const starting = build.starting || [];
    const startGold = starting.reduce((sum, i) => sum + (i.gold || 0) * (i.count || 1), 0);
    const startHtml = starting.length ? `
        <div class="gp-build-label">Inicio ${startGold ? `<span class="gp-build-sub">${startGold} de ${Number(build.starting_gold) || 500} de oro</span>` : ''} ${baseTag(build.starting_from_base)}</div>
        ${starting.some(i=>i.corrected) ? '<small class="gp-verified">Inicio ajustado al rol</small>' : ''}
        <div class="gp-start-list">${starting.map(i => `
            <div class="gp-start-item" title="${escapeHtml(itemName(i))}">${icon(i)}<span>${(i.count || 1) > 1 ? `${i.count}× ` : ''}${escapeHtml(itemName(i))}</span></div>`).join('')}
        </div>
        ${usualLine(build.starting_usual)}` : '';

    // Orden de compra: el core numerado y las botas en el lugar en que se compran
    const steps = purchaseSteps(build);
    const orderHtml = steps.map(s => `
        <div class="gp-order-row ${s.boots ? 'boots' : ''}">
            <span class="gp-step">${s.label}</span>
            ${icon(s.item)}
            <div><strong>${escapeHtml(itemName(s.item))} ${s.item.quest ? '<span class="gp-base-tag">Mejora de misión</span>' : gamePlanGold(s.item.gold)} ${baseTag(s.item.from_base)} ${changeTag(s.item)}</strong>
                ${itemAdvice(s.item)}${warnLine(s.item)}</div>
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
            <div class="gp-option" title="${escapeHtml(itemName(o))}: lo compra el ${pct(o.pick)} de los jugadores de tu campeón en tu rol, que ganan el ${pct(o.wr)} de esas partidas">
                ${icon(o)}<div><strong>${escapeHtml(itemName(o))}</strong><span>${pct(o.pick)} · ${pct(o.wr)} WR</span></div>
            </div>`).join('')}
        </div>` : '';
    const cost = steps.filter(s=>!s.item.quest).reduce((sum,s)=>sum+(Number(s.item.gold)||0),0);
    const fullBuild = (build.core || []).length + (build.boots ? 1 : 0) >= 6;

    return `
        <div class="gp-build">
            <div class="gp-build-header">
                <span>Build contra este equipo ${cost ? `<small class="gp-bill">${cost.toLocaleString('es-AR')} de oro · sin inicio ni misión</small>` : ''}</span>
                ${gamePlanState.archived ? '' : '<button class="gp-btn gp-btn-ghost" id="injectAiBuildBtn" title="Añade esta build a la tienda del juego (tecla P)">📦 Guardar en la tienda</button>'}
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
    const phase = gamePlanState.archived ? 'Guardado' : data.phase === 'in_game' ? 'Pantalla de carga' : 'Plan de selección';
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
            <div class="gp-title">Plan de partida <span class="gp-meta">${gamePlanMeta()}${gamePlanState.lastData?.filtered ? ' · Consejos ajustados localmente' : ''}</span></div>
            <div class="gp-actions">
                ${hasPlan ? gamePlanNav(gamePlanState.lastData) : ''}
                ${hasPlan ? `<button class="gp-btn gp-btn-ghost" id="gamePlanCollapseBtn" title="Plegar o desplegar">${gamePlanState.collapsed ? '▸ Ver' : '▾ Ocultar'}</button>` : ''}
                ${gamePlanState.archived ? '' : `<button class="gp-btn" id="gamePlanBtn" title="Pedir un nuevo análisis consume tokens" ${btn.disabled ? 'disabled' : ''}>${btn.label}</button>`}
            </div>
        </div>
        <div class="gp-body" style="${hasPlan && gamePlanState.collapsed ? 'display: none;' : ''}">${gamePlanBody()}</div>
    `;
    if (btn.action) document.getElementById('gamePlanBtn')?.addEventListener('click', btn.action);
    const injectBtn = document.getElementById('injectAiBuildBtn');
    if (injectBtn) injectBtn.addEventListener('click', injectAiBuild);
    card.querySelectorAll('button[data-view]').forEach(b => b.addEventListener('click', () => setGamePlanView(b.dataset.view)));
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
    if (gamePlanState.archived || gamePlanState.loading) return;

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
