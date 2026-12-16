// ----------------------------------------------------
// 6. Autopsia Post-Partida (Medallas & Rendimiento)
// ----------------------------------------------------
function loadPostGameAutopsy(force = false) {
    if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.get_postgame_autopsy) return;
    const cardEl = document.getElementById('postGameAutopsyCard');
    if (!cardEl) return;

    window.pywebview.api.get_postgame_autopsy(force).then(data => {
        if (!data || data.status !== 'ready') {
            cardEl.style.display = 'none';
            return;
        }
        renderPostGameAutopsy(data);
    }).catch(err => {
        console.error("[!] Error cargando autopsia post-partida:", err);
    });
}

function planComparisonHtml(comparison) {
    if (!comparison) return '';
    return `<div class="gp-review"><small>Plan original</small><strong>${escapeHtml(comparison.goal)}</strong>
        <p>${comparison.facts.map(escapeHtml).join(' · ')}</p>
        <small>Para revisar en la repetición</small>${escapeHtml(comparison.question)}
        <p class="gp-memory">El marcador final no indica en qué momento cambió la ventaja.</p></div>`;
}

function renderPostGameAutopsy(data) {
    const cardEl = document.getElementById('postGameAutopsyCard');
    const headerEl = document.getElementById('autopsyHeader');
    const verdictEl = document.getElementById('autopsyVerdict');
    const gridEl = document.getElementById('autopsyGrid');

    if (!cardEl || !headerEl || !verdictEl || !gridEl) return;

    const isRemake = Boolean(data.is_remake);

    // Ajustar borde y estilos según resultado
    cardEl.classList.remove('win-border', 'defeat-border', 'remake-border');
    verdictEl.classList.remove('win-verdict', 'defeat-verdict', 'remake-verdict');

    if (isRemake) {
        cardEl.classList.add('remake-border');
        verdictEl.classList.add('remake-verdict');
    } else if (data.win) {
        cardEl.classList.add('win-border');
        verdictEl.classList.add('win-verdict');
    } else {
        cardEl.classList.add('defeat-border');
        verdictEl.classList.add('defeat-verdict');
    }

    const titleColor = isRemake ? '#94a3b8' : (data.win ? '#22c55e' : '#f43f5e');
    const kdaColor = data.kda_ratio >= 3.0 ? '#22c55e' : (data.kda_ratio >= 2.0 ? '#38bdf8' : '#94a3b8');
    const kpText = data.kill_participation != null ? `${data.kill_participation}%` : '--';
    const resourceMetric = data.lane === 'support'
        ? `<div>Visión: <span class="autopsy-stat-val">${data.vision_score ?? 0}</span></div>`
        : `<div>CS: <span class="autopsy-stat-val">${data.cs} (${data.cs_per_min}/min)</span></div>`;

    // 1. Header
    headerEl.innerHTML = `
        <div class="autopsy-header-left">
            <img class="autopsy-champ-img" src="https://cdn5.lolalytics.com/champx46/${escapeHtml(data.champion_slug)}.webp" onerror="this.style.display='none'">
            <div>
                <div class="autopsy-title-tag" style="color: ${titleColor};">🔬 ${escapeHtml(data.verdict_title)}</div>
                <div class="autopsy-champ-meta">${escapeHtml(data.champion_name)} • ${escapeHtml(data.duration_str)}</div>
            </div>
        </div>
        <div class="autopsy-stats-strip">
            <div>KDA: <span class="autopsy-stat-val" style="color: ${kdaColor};">${data.kills}/${data.deaths}/${data.assists} (${data.kda_ratio}:1)</span></div>
            ${resourceMetric}
            <div>P/Kill: <span class="autopsy-stat-val" style="color: #f43f5e;">${kpText}</span></div>
            <button class="btn-secondary" id="reloadAutopsyBtn" style="font-size: 11px; padding: 4px 10px;" title="Forzar análisis de la partida más reciente">↻ Recalcular</button>
        </div>
    `;
    const reloadBtn = headerEl.querySelector('#reloadAutopsyBtn');
    if (reloadBtn) reloadBtn.addEventListener('click', () => loadPostGameAutopsy(true));

    // 2. Veredicto
    verdictEl.innerHTML = `
        <strong>Diagnóstico Táctico:</strong> ${escapeHtml(data.verdict_summary)}
        ${data.comparison ? `<details class="gp-review-toggle"><summary>Comparar plan y resultado · sin IA</summary>${planComparisonHtml(data.comparison)}</details>` : ''}
    `;

    // 3. Medallas / Fortalezas y Puntos Críticos (ocultar rejilla en remakes)
    if (isRemake) {
        gridEl.innerHTML = '';
        gridEl.style.display = 'none';
        cardEl.style.display = 'block';
        return;
    }
    gridEl.style.display = '';

    const strengthsHtml = (data.strengths && data.strengths.length > 0)
        ? data.strengths.map(s => `
            <div class="autopsy-badge-card positive">
                <div class="autopsy-badge-name" style="color: #22c55e;">
                    <span>${escapeHtml(s.badge)}</span>
                </div>
                <div class="autopsy-badge-metric">${escapeHtml(s.title)}</div>
                <div class="autopsy-badge-desc">${escapeHtml(s.desc)}</div>
            </div>
        `).join('')
        : `<div style="font-size: 11px; color: #64748b; font-style: italic; padding: 8px 0;">No se registraron medallas destacadas en esta partida.</div>`;

    const weaknessesHtml = (data.weaknesses && data.weaknesses.length > 0)
        ? data.weaknesses.map(w => `
            <div class="autopsy-badge-card negative">
                <div class="autopsy-badge-name" style="color: #f43f5e;">
                    <span>${escapeHtml(w.badge)}</span>
                </div>
                <div class="autopsy-badge-metric">${escapeHtml(w.title)}</div>
                <div class="autopsy-badge-desc">${escapeHtml(w.desc)}</div>
            </div>
        `).join('')
        : `<div style="font-size: 11px; color: #22c55e; font-style: italic; padding: 8px 0;">✨ ¡Partida limpia! No se detectaron fallos críticos individuales.</div>`;

    gridEl.innerHTML = `
        <div class="autopsy-col">
            <div class="autopsy-section-title" style="color: #22c55e;">🌟 Lo Que Hiciste Bien</div>
            <div class="autopsy-badge-list">
                ${strengthsHtml}
            </div>
        </div>
        <div class="autopsy-col">
            <div class="autopsy-section-title" style="color: #f43f5e;">⚠️ Puntos Críticos / Qué Costó la Partida</div>
            <div class="autopsy-badge-list">
                ${weaknessesHtml}
            </div>
        </div>
    `;

    cardEl.style.display = 'block';
}
