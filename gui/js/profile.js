// ========================================================
// 6. GESTOR DE MI PERFIL E HISTORIAL (ESTILO OP.GG)
// ========================================================
let cachedProfileData = null;
let currentProfileFilter = 'all';

function initProfile() {
    const refreshBtn = document.getElementById('refreshProfileBtn');
    const retryBtn = document.getElementById('retryProfileBtn');
    if (refreshBtn) refreshBtn.addEventListener('click', () => loadUserProfile());
    if (retryBtn) retryBtn.addEventListener('click', () => loadUserProfile());

    const filterBtns = document.querySelectorAll('.profile-filter-btn');
    filterBtns.forEach(btn => {
        btn.addEventListener('click', () => {
            filterBtns.forEach(b => b.classList.remove('active'));
            btn.classList.add('active');
            currentProfileFilter = btn.getAttribute('data-filter');
            if (cachedProfileData && cachedProfileData.matches) {
                renderMatchesList(cachedProfileData.matches, cachedProfileData.ddragon_version);
            }
        });
    });
}

function loadUserProfile() {
    const emptyState = document.getElementById('profileEmptyState');
    const mainContent = document.getElementById('profileMainContent');
    const sumNameEl = document.getElementById('profileSummonerName');

    if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.get_user_profile) return;

    if (sumNameEl && (!cachedProfileData || !cachedProfileData.summoner)) {
        sumNameEl.innerText = 'Cargando perfil e historial...';
    }

    window.pywebview.api.get_user_profile().then(data => {
        if (!data || data.status !== 'connected') {
            if (emptyState) emptyState.style.display = 'block';
            if (mainContent) mainContent.style.display = 'none';
            const note = document.getElementById('profileCacheNote');
            if (note) note.style.display = 'none';
            if (sumNameEl) sumNameEl.innerText = 'Cliente no conectado';
            return;
        }

        cachedProfileData = data;
        desktop.profile = data;
        renderHome();
        if (emptyState) emptyState.style.display = 'none';
        if (mainContent) mainContent.style.display = 'grid';
        renderProfileCacheNote(data);

        renderProfileData(data);
        loadPostGameAutopsy();
    }).catch(err => {
        console.error("[!] Error cargando perfil:", err);
        if (sumNameEl) sumNameEl.textContent = "Perfil no disponible";
        if (emptyState) emptyState.style.display = 'block';
        if (mainContent) mainContent.style.display = 'none';
    });
}

// Aviso de "perfil guardado" cuando el cliente está cerrado, u hora de la última actualización
function renderProfileCacheNote(data) {
    const note = document.getElementById('profileCacheNote');
    if (!note) return;
    if (data.from_cache) {
        note.className = 'cache-note offline';
        note.innerText = `📦 Cliente de LoL cerrado: mostrando tu perfil guardado ${formatSavedAt(data.saved_at)}. Abre el cliente y pulsa «Actualizar Perfil» para refrescarlo.`;
    } else {
        note.className = 'cache-note';
        note.innerText = `✅ Actualizado ${formatSavedAt(data.saved_at)}`;
    }
    note.style.display = data.saved_at ? 'block' : 'none';
}

function renderProfileData(data) {
    const ddragonVer = data.ddragon_version || '14.21.1';

    // 1. Header del Invocador
    const avatarEl = document.getElementById('profileAvatar');
    const nameEl = document.getElementById('profileSummonerName');
    const levelEl = document.getElementById('profileLevel');

    if (avatarEl && data.summoner.icon_url) avatarEl.src = data.summoner.icon_url;
    if (nameEl) nameEl.innerText = data.summoner.name || 'Invocador';
    if (levelEl) levelEl.innerText = `Nv. ${data.summoner.level || 1}`;

    // 2. Tarjetas de Rango (SoloQ y Flex)
    const solo = data.ranked?.soloq || { tier: 'UNRANKED', division: '', lp: 0, winrate: 0, wins: 0, losses: 0 };
    const flex = data.ranked?.flex || { tier: 'UNRANKED', division: '', lp: 0, winrate: 0, wins: 0, losses: 0 };

    const soloqTierEl = document.getElementById('profileSoloqTier');
    const soloqLpEl = document.getElementById('profileSoloqLp');
    const soloqWrEl = document.getElementById('profileSoloqWr');
    if (soloqTierEl) soloqTierEl.innerText = solo.tier !== 'UNRANKED' ? `${solo.tier} ${solo.division}` : 'UNRANKED';
    if (soloqLpEl) soloqLpEl.innerText = solo.tier !== 'UNRANKED' ? `${solo.lp} LP` : 'Sin clasificar';
    if (soloqWrEl) soloqWrEl.innerText = (solo.wins + solo.losses > 0) ? `${solo.winrate}% WR (${solo.wins}V ${solo.losses}D)` : '--';

    const flexTierEl = document.getElementById('profileFlexTier');
    const flexLpEl = document.getElementById('profileFlexLp');
    const flexWrEl = document.getElementById('profileFlexWr');
    if (flexTierEl) flexTierEl.innerText = flex.tier !== 'UNRANKED' ? `${flex.tier} ${flex.division}` : 'UNRANKED';
    if (flexLpEl) flexLpEl.innerText = flex.tier !== 'UNRANKED' ? `${flex.lp} LP` : 'Sin clasificar';
    if (flexWrEl) flexWrEl.innerText = (flex.wins + flex.losses > 0) ? `${flex.winrate}% WR (${flex.wins}V ${flex.losses}D)` : '--';

    // 3. Campeones Más Jugados de la Temporada
    const mostPlayedContainer = document.getElementById('profileMostPlayedList');
    if (mostPlayedContainer) {
        if (!data.most_played_champions || data.most_played_champions.length === 0) {
            mostPlayedContainer.innerHTML = '<div style="font-size: 12px; color: #94a3b8; padding: 8px 0;">No hay partidas registradas aún.</div>';
        } else {
            mostPlayedContainer.innerHTML = data.most_played_champions.slice(0, 7).map(c => {
                const wrColor = c.winrate >= 50 ? '#22c55e' : '#ef4444';
                const kdaColor = c.kda_ratio >= 3.0 ? '#22c55e' : (c.kda_ratio >= 2.0 ? '#38bdf8' : '#94a3b8');
                return `
                    <div class="most-played-item" style="cursor: pointer;" data-action="open-build" data-champ="${escapeHtml(c.champion_name)}">
                        <div class="most-played-left">
                            <img class="most-played-avatar" src="https://cdn5.lolalytics.com/champx46/${escapeHtml(c.champion_slug)}.webp" onerror="this.style.display='none'">
                            <div>
                                <div class="most-played-name">${escapeHtml(c.champion_name)}</div>
                                <div class="most-played-cs">CS ${c.avg_cs} • ${c.games} ${c.games === 1 ? 'partida' : 'partidas'}</div>
                            </div>
                        </div>
                        <div class="most-played-right">
                            <div class="most-played-kda" style="color: ${kdaColor};">${c.kda_ratio}:1 KDA</div>
                            <div class="most-played-wr" style="color: ${wrColor};">${c.winrate}% (${c.wins}V/${c.losses}D)</div>
                        </div>
                    </div>
                `;
            }).join('');
        }
    }

    // 4. Resumen Superior de Rendimiento Reciente (Donut + Stats + Roles)
    const summaryContainer = document.getElementById('profileRecentSummary');
    if (summaryContainer && data.recent_summary) {
        const sum = data.recent_summary;
        const donutWr = sum.winrate || 0;
        const kdaColor = sum.kda_ratio >= 3.0 ? '#22c55e' : (sum.kda_ratio >= 2.0 ? '#38bdf8' : '#94a3b8');

        let recentChampsHtml = '';
        if (sum.recent_champions && sum.recent_champions.length > 0) {
            recentChampsHtml = sum.recent_champions.map(rc => `
                <div class="summary-champ-row">
                    <div class="summary-champ-left">
                        <img src="https://cdn5.lolalytics.com/champx46/${escapeHtml(rc.champion_slug)}.webp" onerror="this.style.display='none'">
                        <strong style="color: #fff; font-size: 11px;">${escapeHtml(rc.champion_name)}</strong>
                    </div>
                    <div style="font-size: 11px;">
                        <span style="color: ${rc.winrate >= 50 ? '#22c55e' : '#ef4444'}; font-weight: 700;">${rc.winrate}%</span>
                        <span style="color: #64748b; margin-left: 4px;">(${rc.wins}V/${rc.losses}D)</span>
                        <span style="color: #38bdf8; margin-left: 6px; font-weight: 700;">${rc.kda_ratio}:1</span>
                    </div>
                </div>
            `).join('');
        } else {
            recentChampsHtml = '<span style="font-size: 11px; color: #94a3b8;">Sin datos recientes</span>';
        }

        const roles = sum.role_distribution || { top: 0, jungle: 0, mid: 0, adc: 0, support: 0 };
        const roleBarH = (pct) => (pct > 0 ? Math.max(pct, 6) : 0);
        const sumKpText = sum.kill_participation != null ? `${sum.kill_participation}%` : '--';

        summaryContainer.innerHTML = `
            <!-- Donut Winrate -->
            <div class="summary-donut-col">
                <div class="summary-donut-circle" style="background: conic-gradient(#2563eb 0% ${donutWr}%, #f43f5e ${donutWr}% 100%);">
                    <div class="summary-donut-inner">${donutWr}%</div>
                </div>
                <div>
                    <div style="font-size: 12px; font-weight: 800; color: #f1f5f9;">${sum.total_games} Partidas</div>
                    <div style="font-size: 11px; font-weight: 700; margin-top: 2px;">
                        <span style="color: #38bdf8;">${sum.wins}V</span>
                        <span style="color: #64748b;"> - </span>
                        <span style="color: #f43f5e;">${sum.losses}D</span>
                    </div>
                </div>
            </div>

            <!-- KDA Stats -->
            <div class="summary-kda-col">
                <div class="summary-kda-numbers">${sum.avg_kills} / <span style="color: #f43f5e;">${sum.avg_deaths}</span> / ${sum.avg_assists}</div>
                <div class="summary-kda-ratio" style="color: ${kdaColor};">${sum.kda_ratio}:1 KDA</div>
                <div class="summary-pkill">P/Kill ${sumKpText}</div>
            </div>

            <!-- Top 3 Campeones Recientes -->
            <div class="summary-champs-col">
                <div style="font-size: 10px; font-weight: 800; color: #94a3b8; text-transform: uppercase;">Más Jugados (Reciente)</div>
                ${recentChampsHtml}
            </div>

            <!-- Barras de Rol Preferido -->
            <div class="summary-roles-col">
                <div style="font-size: 10px; font-weight: 800; color: #94a3b8; text-transform: uppercase;">Rol Preferido</div>
                <div class="role-bars-container">
                    <div class="role-bar-item">
                        <div class="role-bar-track" title="Top: ${roles.top}%">
                            <div class="role-bar-fill" style="height: ${roleBarH(roles.top)}%;"></div>
                        </div>
                        <span class="role-bar-label">TOP</span>
                    </div>
                    <div class="role-bar-item">
                        <div class="role-bar-track" title="Jungle: ${roles.jungle}%">
                            <div class="role-bar-fill" style="height: ${roleBarH(roles.jungle)}%;"></div>
                        </div>
                        <span class="role-bar-label">JUG</span>
                    </div>
                    <div class="role-bar-item">
                        <div class="role-bar-track" title="Mid: ${roles.mid}%">
                            <div class="role-bar-fill" style="height: ${roleBarH(roles.mid)}%;"></div>
                        </div>
                        <span class="role-bar-label">MID</span>
                    </div>
                    <div class="role-bar-item">
                        <div class="role-bar-track" title="ADC: ${roles.adc}%">
                            <div class="role-bar-fill" style="height: ${roleBarH(roles.adc)}%;"></div>
                        </div>
                        <span class="role-bar-label">ADC</span>
                    </div>
                    <div class="role-bar-item">
                        <div class="role-bar-track" title="Support: ${roles.support}%">
                            <div class="role-bar-fill" style="height: ${roleBarH(roles.support)}%;"></div>
                        </div>
                        <span class="role-bar-label">SUP</span>
                    </div>
                </div>
            </div>
        `;
    }

    // 5. Lista de Partidas Recientes
    renderMatchesList(data.matches || [], ddragonVer);
}

function renderMatchesList(matches, ddragonVer) {
    const listContainer = document.getElementById('profileMatchesList');
    if (!listContainer) return;

    // Filtrar partidas según botón activo
    let filtered = matches;
    if (currentProfileFilter === 'soloq') {
        filtered = matches.filter(m => (m.queue_name || '').toLowerCase().includes('solo'));
    } else if (currentProfileFilter === 'flex') {
        filtered = matches.filter(m => (m.queue_name || '').toLowerCase().includes('flex'));
    } else if (currentProfileFilter === 'normal') {
        filtered = matches.filter(m => (m.queue_name || '').toLowerCase().includes('normal'));
    } else if (currentProfileFilter === 'aram') {
        filtered = matches.filter(m => (m.queue_name || '').toLowerCase().includes('aram'));
    }

    if (!filtered || filtered.length === 0) {
        listContainer.innerHTML = '<div class="empty-state"><h3>No se encontraron partidas con este filtro</h3></div>';
        return;
    }

    const safeVer = escapeHtml(ddragonVer);
    listContainer.innerHTML = filtered.map(m => {
        const isRemake = Boolean(m.is_remake);
        const isWin = m.win;
        const resultClass = isRemake ? 'remake' : (isWin ? 'win' : 'defeat');
        const resultText = isRemake ? 'Remake' : (isWin ? 'Victoria' : 'Derrota');
        const kdaColor = m.kda_ratio >= 3.0 ? '#22c55e' : (m.kda_ratio >= 2.0 ? '#38bdf8' : '#94a3b8');
        const kpText = m.kill_participation != null ? `${m.kill_participation}%` : '--';

        // Renderizar slots de objetos con nombres reales de Data Dragon
        const itemNames = m.item_names || [];
        const itemsHtml = (m.items || []).map((itId, idx) => {
            if (itId && itId > 0) {
                const label = itemNames[idx] || `Objeto ${itId}`;
                return `<div class="match-item-slot" title="${escapeHtml(label)}"><img src="https://ddragon.leagueoflegends.com/cdn/${safeVer}/img/item/${itId}.png" onerror="this.style.display='none'"></div>`;
            }
            return `<div class="match-item-slot"></div>`;
        }).join('');

        // Renderizar 10 jugadores (5 aliados, 5 rivales)
        const renderMiniPlayer = (p) => {
            const isMeClass = p.is_me ? 'is-me' : '';
            const shortName = String(p.name || '').split('#')[0].slice(0, 8);
            return `
                <div class="match-mini-player ${isMeClass}" title="${escapeHtml(p.name)} (${escapeHtml(p.champion_name)})">
                    <img src="https://cdn5.lolalytics.com/champx46/${escapeHtml(p.champion_slug)}.webp" onerror="this.style.display='none'">
                    <span>${escapeHtml(shortName)}</span>
                </div>
            `;
        };

        const alliesMiniHtml = (m.allies || []).map(renderMiniPlayer).join('');
        const enemiesMiniHtml = (m.enemies || []).map(renderMiniPlayer).join('');

        return `
            <div class="match-card ${resultClass}">
                <!-- Info Cola y Tiempo -->
                <div class="match-info-col">
                    <span class="match-queue-name">${escapeHtml(m.queue_name)}</span>
                    <span class="match-time-ago">${escapeHtml(m.time_ago)}</span>
                    <span class="match-result-text">${resultText}</span>
                    <span class="match-duration">${escapeHtml(m.duration_str)}</span>
                </div>

                <!-- Campeón, Nivel y Hechizos -->
                <div class="match-champ-col">
                    <div class="match-avatar-wrapper" style="cursor: pointer;" data-action="open-build" data-champ="${escapeHtml(m.champion_name)}">
                        <img class="match-avatar-img" src="https://cdn5.lolalytics.com/champx46/${escapeHtml(m.champion_slug)}.webp" onerror="this.style.display='none'">
                        <div class="match-level-badge">${m.champ_level}</div>
                    </div>
                    <div class="match-spells-col">
                        <img class="match-spell-icon" src="https://ddragon.leagueoflegends.com/cdn/${safeVer}/img/spell/${escapeHtml(m.spell1_name)}.png" onerror="this.style.display='none'">
                        <img class="match-spell-icon" src="https://ddragon.leagueoflegends.com/cdn/${safeVer}/img/spell/${escapeHtml(m.spell2_name)}.png" onerror="this.style.display='none'">
                    </div>
                    <div style="font-size: 12px; font-weight: 700; color: #f1f5f9;">${escapeHtml(m.champion_name)}</div>
                </div>

                <!-- KDA, CS y Participación -->
                <div class="match-kda-col">
                    <div class="match-kda-text">${m.kills} / <span style="color: #f43f5e;">${m.deaths}</span> / ${m.assists}</div>
                    <div class="match-kda-ratio" style="color: ${kdaColor};">${m.kda_ratio}:1 KDA</div>
                    <div class="match-cs-text">CS ${m.cs} (${m.cs_per_min})</div>
                    <div class="match-pkill-text">P/Kill ${kpText}</div>
                </div>

                <!-- Objetos Finales -->
                <div class="match-items-grid">
                    ${itemsHtml}
                </div>

                <!-- 10 Invocadores de la Partida -->
                <div class="match-players-grid">
                    <div>${alliesMiniHtml}</div>
                    <div>${enemiesMiniHtml}</div>
                </div>
            </div>
        `;
    }).join('');
}
