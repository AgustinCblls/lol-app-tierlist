// 11. Build en vivo durante la partida (sin IA): próxima compra, avance del orden de la build y avisos para
// adelantar un situacional. Sale de lo que el juego publica en su API local (lo mismo que ves con Tab).
let liveBuildLoading = false;
let liveBuildTicks = 0;
let liveBuildLastKey = '';

function liveBuildCard() {
    return document.getElementById('liveBuildCard');
}

function hideLiveBuild() {
    const card = liveBuildCard();
    if (card) card.style.display = 'none';
    liveBuildLastKey = '';
    updatePlanPhase(null);
}

function liveClock(seconds) {
    const s = Math.max(0, Math.floor(seconds || 0));
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

function liveGold(n) {
    return Number(n || 0).toLocaleString('es-ES');
}

function liveItemIcon(item, size) {
    if (!item || !item.icon) return '';
    return `<img class="lb-icon ${size || ''}" src="${escapeHtml(item.icon)}" alt="" title="${escapeHtml(item.name || '')}" onerror="this.style.visibility='hidden'">`;
}

function liveNextHtml(d) {
    const n = d.next || {};
    if (!n.target) {
        return (n.progress || []).length
            ? '<div class="lb-next lb-done">✅ Completaste el orden de compra: sigue con los situacionales.</div>'
            : '<div class="lb-next lb-done">Todavía no hay una build que seguir.</div>';
    }
    let action;
    if (n.missing <= 0) {
        action = !n.buy?.length ? '<div class="lb-buy">Revisá el espacio en el inventario antes de comprar.</div>' : `<div class="lb-buy ready">¡Te alcanza! Cómprala entera (${liveGold(n.remaining)} de oro).</div>`;
    } else if ((n.buy || []).length) {
        action = `<div class="lb-buy">Compra ya: ${n.buy.map(i => `<span class="lb-buy-item">${liveItemIcon(i, 'sm')}${escapeHtml(itemName(i))}</span>`).join('<span class="lb-plus">+</span>')}
            <span class="lb-muted">(${liveGold(n.spent)} de oro)</span></div>`;
    } else {
        action = `<div class="lb-buy lb-muted">Sin compra disponible ahora. Para terminarlo necesitás ${liveGold(n.missing)} de oro más.</div>`;
    }
    return `
        <div class="lb-next">
            ${liveItemIcon(n.target, 'lg')}
            <div>
                <div class="lb-label">Próxima compra</div>
                <div class="lb-target">${escapeHtml(itemName(n.target))}
                    ${n.missing > 0 ? `<span class="lb-muted">te faltan ${liveGold(n.missing)} de oro</span>` : ''}</div>
                ${action}
            </div>
        </div>`;
}

// Orden de compra con lo que ya tienes marcado (📜 = se completa con la misión del objeto de support)
function liveProgressHtml(d) {
    const steps = (d.next && d.next.progress) || [];
    if (!steps.length) return '';
    const current = d.next.target && d.next.target.id;
    return `<div class="lb-progress">${steps.map(s => `
        <span class="lb-step ${s.done ? 'done' : ''} ${s.id === current ? 'current' : ''}"
              title="${escapeHtml(s.name || '')}${s.quest ? ' (se completa con la misión)' : s.done ? ' (ya lo tienes)' : ''}">
            ${liveItemIcon(s, 'xs')}${s.done ? '<span class="lb-check">✓</span>' : s.quest ? '<span class="lb-check">📜</span>' : ''}
        </span>`).join('<span class="lb-arrow">›</span>')}</div>`;
}

const LIVE_ALERT_ICONS = { fed: '🔥', antiheal: '🩸', ap: '🔮', ad: '🗡️' };

function liveAlertsHtml(d) {
    const alerts = d.alerts || [];
    if (!alerts.length) return '';
    return `<div class="lb-alerts">${alerts.map(a => `
        <div class="lb-alert">
            <span>${LIVE_ALERT_ICONS[a.kind] || '⚠️'}</span>
            <span class="lb-alert-text">${escapeHtml(a.text)}</span>
            ${a.item ? `<span class="lb-suggest" title="Situacional que conviene adelantar">${liveItemIcon(a.item, 'sm')}${escapeHtml(itemName(a.item))}
                ${a.missing != null ? `<span class="lb-muted">${a.missing ? 'Faltan '+liveGold(a.missing)+' de oro' : 'Te alcanza'}</span>` : ''}</span>` : ''}
        </div>`).join('')}</div>`;
}

function renderLiveBuild(d) {
    const card = liveBuildCard();
    if (!card) return;
    if (gamePlanState.archived || !d || d.status !== 'ok') return hideLiveBuild();
    updatePlanPhase(d.game_time);
    const key = JSON.stringify(d);
    if (key === liveBuildLastKey && card.style.display === 'block') return;
    liveBuildLastKey = key;
    card.style.display = 'block';
    const source = { ia: 'build de la IA', lolalytics: 'build de Lolalytics (sin build de la IA)' }[d.source] || '';
    card.innerHTML = `
        <div class="gp-header">
            <div class="gp-title">🔴 Build en vivo
                <span class="gp-meta">${escapeHtml(d.champion || '')} · ${liveClock(d.game_time)} · ${liveGold(d.gold)} de oro${source ? ` · ${source}` : ''}</span>
            </div>
        </div>
        ${(d.guidance || []).map(text=>`<div class="gp-combo"><b>Ahora</b> ${escapeHtml(text)}</div>`).join('')}
        ${(d.changes || []).map(change=>`<div class="gp-inventory">${change.skip ? 'Omitido por incompatibilidad' : 'Alternativa comprada'} · ${escapeHtml(itemName({id:change.new || change.old,name:change.name}))}</div>`).join('')}
        ${liveNextHtml(d)}
        ${liveProgressHtml(d)}
        ${liveAlertsHtml(d)}
        <div class="lb-foot">Usa lo que ves en el juego con Tab (tu oro y los objetos y el KDA de todos). Sin IA: no gasta cuota.</div>`;
}

function loadLiveBuild() {
    const api = window.pywebview && window.pywebview.api;
    if (!api || !api.get_live_build || liveBuildLoading) return;
    liveBuildLoading = true;
    api.get_live_build().then(d => {
        liveBuildLoading = false;
        renderLiveBuild(d);
    }).catch(() => { liveBuildLoading = false; });
}

// Al volver a la app (por ejemplo con el atajo) se actualiza al momento si Scouting está visible
window.addEventListener('focus', () => {
    const scoutActive = document.getElementById('scout-tab')?.classList.contains('active');
    if (scoutActive && typeof lastScoutedPhase !== 'undefined' && lastScoutedPhase === 'in_game') loadLiveBuild();
});
