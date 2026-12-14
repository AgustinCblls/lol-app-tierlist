// 5. Buscador de Matchups y Counters (Pestaña Matchups)
function initMatchupSearch() {
    const mode1v1Btn = document.getElementById('mode1v1Btn');
    const modeCountersBtn = document.getElementById('modeCountersBtn');
    const section1v1 = document.getElementById('matchup1v1Section');
    const sectionCounters = document.getElementById('matchupCountersSection');

    // Cambiar de modo 1v1 vs Counters
    if (mode1v1Btn && modeCountersBtn) {
        mode1v1Btn.addEventListener('click', () => {
            mode1v1Btn.classList.add('active');
            modeCountersBtn.classList.remove('active');
            section1v1.style.display = 'block';
            sectionCounters.style.display = 'none';
        });

        modeCountersBtn.addEventListener('click', () => {
            modeCountersBtn.classList.add('active');
            mode1v1Btn.classList.remove('active');
            sectionCounters.style.display = 'block';
            section1v1.style.display = 'none';
        });
    }

    // Modo 1: Comparador 1v1
    const btn1v1 = document.getElementById('compareMatchupBtn');
    const swapBtn = document.getElementById('swapMatchupBtn');
    const myInput = document.getElementById('matchupMyChamp');
    const enemyInput = document.getElementById('matchupEnemyChamp');
    const emptyState1v1 = document.getElementById('matchupEmptyState');
    const resultContent1v1 = document.getElementById('matchupResultContent');
    let matchup1v1ReqId = 0;

    const handleCompare1v1 = () => {
        const myChamp = myInput.value.trim();
        const enemyChamp = enemyInput.value.trim();

        if (!myChamp || !enemyChamp) {
            showToast('Por favor ingresa ambos campeones para comparar.', 'warn');
            return;
        }

        emptyState1v1.style.display = 'block';
        emptyState1v1.innerHTML = `<h3>Consultando estadísticas del matchup en Lolalytics...</h3>`;
        resultContent1v1.style.display = 'none';

        if (!window.pywebview || !window.pywebview.api) return;

        const reqId = ++matchup1v1ReqId;
        window.pywebview.api.get_matchup(myChamp, enemyChamp).then(m => {
            if (reqId !== matchup1v1ReqId) return;
            if (!m) {
                emptyState1v1.style.display = 'block';
                emptyState1v1.innerHTML = `<h3 style="color: #ef4444;">Sin datos para ese enfrentamiento</h3><p>Revisa los nombres de ambos campeones e inténtalo de nuevo.</p>`;
                return;
            }
            emptyState1v1.style.display = 'none';
            resultContent1v1.style.display = 'block';

            const diffLevel = String(m.diff_level || 'even').replace(/[^a-z0-9_-]/gi, '');
            const diffClass = `diff-${diffLevel}`;
            const wrPercent = Number(m.winrate) || 50;
            const patches = m.patches || [];   // con 2+ parches el winrate es el combinado
            const enemyWr = (100 - wrPercent).toFixed(2);
            const myAvatar = escapeHtml(championAvatarUrl(m.my_champion));
            const enemyAvatar = escapeHtml(championAvatarUrl(m.enemy_champion));
            const gamesCount = Number(m.games || 0).toLocaleString();

            let counterItemsHtml = '';
            if (m.counter_items && m.counter_items.length > 0) {
                counterItemsHtml = `
                    <div style="margin-top: 14px;">
                        <span style="font-size: 12px; font-weight: 700; color: #38bdf8; text-transform: uppercase;">🛡️ Objetos Clave de Counter:</span>
                        <div style="display: flex; flex-wrap: wrap; gap: 8px; margin-top: 6px;">
                            ${m.counter_items.map(it => `<span class="rune-pill" style="border-color: #38bdf8;">${escapeHtml(it)}</span>`).join('')}
                        </div>
                    </div>
                `;
            }

            let counterNotesHtml = '';
            if (m.counter_notes && m.counter_notes.length > 0) {
                counterNotesHtml = `
                    <div style="margin-top: 10px; font-size: 13px; color: #94a3b8; line-height: 1.6;">
                        ${m.counter_notes.map(n => `<div>• ${escapeHtml(n)}</div>`).join('')}
                    </div>
                `;
            }

            resultContent1v1.innerHTML = `
                <div class="matchup-container-card">
                    <div class="matchup-header">
                        <div class="champs-comparison">
                            <div class="champ-profile">
                                <img class="champ-profile-img" src="${myAvatar}" onerror="this.style.display='none'">
                                <div>
                                    <div style="font-size: 16px; font-weight: 800; color: #fff;">${escapeHtml(m.my_champion)}</div>
                                    <div style="font-size: 12px; color: #38bdf8; font-weight: 600;">Tu Campeón</div>
                                </div>
                            </div>
                            <span style="font-size: 18px; font-weight: 900; color: #64748b;">VS</span>
                            <div class="champ-profile">
                                <img class="champ-profile-img" src="${enemyAvatar}" onerror="this.style.display='none'">
                                <div>
                                    <div style="font-size: 16px; font-weight: 800; color: #fff;">${escapeHtml(m.enemy_champion)}</div>
                                    <div style="font-size: 12px; color: #f43f5e; font-weight: 600;">Rival</div>
                                </div>
                            </div>
                        </div>

                        <div class="diff-badge ${diffClass}">${escapeHtml(m.difficulty || '')}</div>
                    </div>

                    <div class="matchup-wr-bar-container">
                        <div class="matchup-wr-labels">
                            <span style="color: #22c55e;">${escapeHtml(m.my_champion)}: ${escapeHtml(m.winrate)}%</span>
                            <span style="color: #94a3b8; font-size: 11px;">${gamesCount} partidas analizadas${patches.length > 1 ? ` en ${patches.length} parches` : ''}</span>
                            <span style="color: #ef4444;">${escapeHtml(m.enemy_champion)}: ${enemyWr}%</span>
                        </div>
                        <div class="wr-progress-bar">
                            <div class="wr-progress-fill" style="width: ${Math.max(0, Math.min(100, wrPercent))}%;"></div>
                        </div>
                        ${patches.length > 1 ? `<div style="font-size: 11px; color: #94a3b8; margin-top: 8px;" title="El ${escapeHtml(m.winrate)}% combina los parches: al empezar uno nuevo pesan más los anteriores y, a medida que el actual junta partidas, pasa a mandar él.">📊 ${escapeHtml(m.my_champion)} por parche: ${escapeHtml(patchCompareText(patches))}</div>` : ''}
                    </div>

                    <div class="matchup-tip-box" style="margin-top: 18px;">
                        <h4 style="font-size: 13px; font-weight: 700; color: #fff; margin-bottom: 4px;">💡 Recomendación Estratégica:</h4>
                        <p>${escapeHtml(m.tip || '')}</p>
                        ${counterItemsHtml}
                        ${counterNotesHtml}
                    </div>
                </div>
            `;
        }).catch(err => {
            if (reqId !== matchup1v1ReqId) return;
            emptyState1v1.style.display = 'block';
            emptyState1v1.innerHTML = `<h3 style="color: #ef4444;">Error al consultar el matchup</h3><p>${escapeHtml(err)}</p>`;
        });
    };

    if (btn1v1) {
        btn1v1.addEventListener('click', handleCompare1v1);
        [myInput, enemyInput].forEach(inp => inp.addEventListener('keydown', e => {
            if (e.key === 'Enter') handleCompare1v1();
        }));
    }

    if (swapBtn && myInput && enemyInput) {
        swapBtn.addEventListener('click', () => {
            const tmp = myInput.value;
            myInput.value = enemyInput.value;
            enemyInput.value = tmp;
            if (myInput.value.trim() && enemyInput.value.trim()) handleCompare1v1();
        });
    }

    // Modo 2: Explorador de Counters
    const btnCounters = document.getElementById('searchCountersBtn');
    const inputCounters = document.getElementById('countersChampInput');
    const emptyStateCounters = document.getElementById('countersEmptyState');
    const resultContentCounters = document.getElementById('countersResultContent');
    let countersReqId = 0;

    const handleSearchCounters = () => {
        const champ = inputCounters.value.trim();
        if (!champ) {
            showToast('Por favor ingresa un campeón para buscar sus counters.', 'warn');
            return;
        }

        emptyStateCounters.style.display = 'block';
        emptyStateCounters.innerHTML = `<h3>Obteniendo mejores y peores enfrentamientos de ${escapeHtml(champ)} en Lolalytics...</h3>`;
        resultContentCounters.style.display = 'none';

        if (!window.pywebview || !window.pywebview.api) return;

        const reqId = ++countersReqId;
        window.pywebview.api.get_champion_counters(champ).then(data => {
            if (reqId !== countersReqId) return;
            if (!data) {
                emptyStateCounters.style.display = 'block';
                emptyStateCounters.innerHTML = `<h3 style="color: #ef4444;">No se encontraron counters para ${escapeHtml(champ)}</h3><p>Verifica el nombre del campeón e inténtalo de nuevo.</p>`;
                return;
            }
            emptyStateCounters.style.display = 'none';
            resultContentCounters.style.display = 'block';

            const worstHtml = (data.worst || []).map(c => counterExplorerCard(data.champion, c, false)).join('');
            const bestHtml = (data.best || []).map(c => counterExplorerCard(data.champion, c, true)).join('');
            const patchNames = (data.patches || []).map(p => p.patch);

            resultContentCounters.innerHTML = `
                ${patchNames.length > 1 ? `<div style="font-size: 11px; color: #94a3b8; margin-bottom: 10px;">📊 Winrate de ${escapeHtml(data.champion)} combinando los parches ${escapeHtml(patchNames.join(' + '))}: al empezar un parche pesan más los anteriores. Debajo de cada rival, lo de cada parche.</div>` : ''}
                <div class="counters-grid">
                    <div class="counter-column">
                        <div class="counter-col-header">
                            <div>
                                <h3 style="font-size: 14px; font-weight: 800; color: #ef4444;">🔴 PEORES ENFRENTAMIENTOS</h3>
                                <p style="font-size: 11px; color: #94a3b8;">Campeones que más vencen a ${escapeHtml(data.champion)}</p>
                            </div>
                            <span class="rune-pill" style="border-color: #ef4444; color: #ef4444;">Counters</span>
                        </div>
                        <div class="counter-list">
                            ${worstHtml || '<div style="color: #64748b; padding: 20px;">Sin datos suficientes</div>'}
                        </div>
                    </div>

                    <div class="counter-column">
                        <div class="counter-col-header">
                            <div>
                                <h3 style="font-size: 14px; font-weight: 800; color: #22c55e;">🟢 MEJORES ENFRENTAMIENTOS</h3>
                                <p style="font-size: 11px; color: #94a3b8;">Campeones que ${escapeHtml(data.champion)} más destruye</p>
                            </div>
                            <span class="rune-pill" style="border-color: #22c55e; color: #22c55e;">Ventaja</span>
                        </div>
                        <div class="counter-list">
                            ${bestHtml || '<div style="color: #64748b; padding: 20px;">Sin datos suficientes</div>'}
                        </div>
                    </div>
                </div>
            `;
        }).catch(err => {
            if (reqId !== countersReqId) return;
            emptyStateCounters.style.display = 'block';
            emptyStateCounters.innerHTML = `<h3 style="color: #ef4444;">Error al cargar counters</h3><p>${escapeHtml(err)}</p>`;
        });
    };

    if (btnCounters) {
        btnCounters.addEventListener('click', handleSearchCounters);
        inputCounters.addEventListener('keydown', e => {
            if (e.key === 'Enter') handleSearchCounters();
        });
    }
}

// Tarjeta de un rival en el explorador de counters: winrate combinando parches y lo de cada parche
function counterExplorerCard(champion, c, good) {
    const patches = c.patches || [];
    const tip = patches.length > 1 ? `${champion} vs ${c.name} por parche: ${patchCompareText(patches)}` : '';
    const avatarUrl = c.avatar_url || championAvatarUrl(c.name);
    const gamesCount = Number(c.games || 0).toLocaleString();
    return `
        <div class="counter-card-item" data-action="compare" data-my-champ="${escapeHtml(champion)}" data-enemy-champ="${escapeHtml(c.name)}"${tip ? ` title="${escapeHtml(tip)}"` : ''}>
            <div class="counter-item-info">
                <img class="counter-avatar" src="${escapeHtml(avatarUrl)}" onerror="this.style.display='none'">
                <div>
                    <div style="font-weight: 700; color: #fff; font-size: 13px;">${escapeHtml(c.name)}</div>
                    <div style="font-size: 11px; color: #94a3b8;">${gamesCount} partidas${patches.length > 1 ? ` en ${patches.length} parches` : ''}</div>
                    ${patches.length > 1 ? `<div style="font-size: 10px; color: #64748b;">📊 ${escapeHtml(patchCompareText(patches, false))}</div>` : ''}
                </div>
            </div>
            <div class="counter-item-stats">
                <div style="color: ${good ? '#22c55e' : '#ef4444'}; font-weight: 800; font-size: 14px; white-space: nowrap;">${escapeHtml(c.winrate)}% WR</div>
                <div style="font-size: 11px; color: ${good ? '#4ade80' : '#f87171'};">${good ? 'Presa Fácil' : 'Counter Fuerte'}</div>
            </div>
        </div>`;
}

// Utilidad para cambiar directamente a la comparación 1v1 desde un counter
function directCompareFromCounter(myChamp, enemyChamp) {
    activateTab('matchup-tab');

    const mode1v1Btn = document.getElementById('mode1v1Btn');
    if (mode1v1Btn) mode1v1Btn.click();

    const myInput = document.getElementById('matchupMyChamp');
    const enemyInput = document.getElementById('matchupEnemyChamp');
    const compareBtn = document.getElementById('compareMatchupBtn');

    if (myInput && enemyInput && compareBtn) {
        myInput.value = myChamp;
        enemyInput.value = enemyChamp;
        compareBtn.click();
    }
}
