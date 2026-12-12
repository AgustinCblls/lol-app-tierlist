// 3. Comprobar conexion con el LoL local
function checkLoLStatus() {
    if (!window.pywebview || !window.pywebview.api) return;

    window.pywebview.api.get_client_status().then(status => {
        const dot = document.getElementById('clientStatusDot');
        const text = document.getElementById('clientStatusText');

        if (status.connected) {
            dot.classList.add('connected');
            text.innerText = `${status.summoner_name} (${status.soloq_rank})`;
        } else {
            dot.classList.remove('connected');
            text.innerText = 'Cliente LoL cerrado';
        }

        // Actualizar scouting si cambió de fase (ej. entró a selección o a partida). En selección de
        // campeones también cada 2 ciclos (~6 s): los picks rivales y tu lock-in llegan sobre la marcha
        const currentPhase = status.in_game ? 'in_game' : (status.in_champ_select ? 'champ_select' : 'idle');
        const scoutTabActive = document.getElementById('scout-tab').classList.contains('active');
        champSelectTicks = currentPhase === 'champ_select' ? champSelectTicks + 1 : 0;
        // Build en vivo: cada ~9 s durante la partida, con la pestaña de Scouting abierta
        if (currentPhase === 'in_game') {
            if (scoutTabActive && liveBuildTicks++ % 3 === 0) loadLiveBuild();
        } else {
            liveBuildTicks = 0;
            hideLiveBuild();
        }
        if (currentPhase !== lastScoutedPhase) {
            lastScoutedPhase = currentPhase;
            if (scoutTabActive) refreshLobby();
        } else if (currentPhase === 'in_game' && scoutTabActive && ++inGameTicks % 10 === 0) {
            // En partida, cada ~30 s: recoge las posiciones reales de los rivales cuando el juego las publica
            // (en la pantalla de carga pueden faltar); si cambian, la estrategia se regenera sola
            refreshLobby();
        } else if (currentPhase === 'champ_select' && scoutTabActive) {
            // El asesor de picks se actualiza en cada ciclo (~3 s); el resto del scouting cada 2
            loadPickAdvice(false);
            loadDraftVerdict(false);
            if (champSelectTicks % 2 === 0) refreshLobby();
        }
    });
}

// 4. Refrescar Scouting de Partida (Champ Select o Pantalla de Carga / In-Game)
function refreshLobby(force = false) {
    const alertBox = document.getElementById('scoutPhaseAlert');
    const emptyState = document.getElementById('scoutEmptyState');
    const activeContent = document.getElementById('scoutActiveContent');
    const alliesContainer = document.getElementById('alliesCardsContainer');
    const enemiesSection = document.getElementById('enemiesSection');
    const enemiesContainer = document.getElementById('enemiesCardsContainer');
    const subtitle = document.getElementById('scoutPhaseSubtitle');
    const balanceContainer = document.getElementById('teamBalanceContainer');
    const matchupBanner = document.getElementById('directMatchupBanner');
    const counterBanner = document.getElementById('counterSuggestionsBanner');

    if (!window.pywebview || !window.pywebview.api) return;

    window.pywebview.api.get_lobby_scout(force).then(data => {
        if (!data || data.status === 'idle' || data.status === 'disconnected') {
            emptyState.style.display = 'block';
            activeContent.style.display = 'none';
            alertBox.style.display = 'none';
            if (balanceContainer) balanceContainer.style.display = 'none';
            if (matchupBanner) matchupBanner.style.display = 'none';
            if (counterBanner) counterBanner.style.display = 'none';
            subtitle.innerText = 'Esperando partida (Selección de Campeones o Pantalla de Carga)...';
            hideGamePlan();
            hidePickAdvice();
            hideDraftVerdict();
            return;
        }

        emptyState.style.display = 'none';
        activeContent.style.display = 'block';

        // Estrategia de Claude: el backend decide si ya hay datos suficientes y cachea por composición
        loadGamePlan(false);
        // En la carga, en partida y al terminar se siguen viendo los del draft de esta partida (guardados)
        loadPickAdvice(false);
        loadDraftVerdict(false);
        // Build en vivo: al momento al abrir Scouting en partida (luego se refresca cada pocos segundos)
        if (data.status === 'in_game') loadLiveBuild();
        else hideLiveBuild();

        // Renderizar Balance de Equipos y Predicción de Victoria
        if (data.team_balance && balanceContainer) {
            renderTeamBalance(data.team_balance, balanceContainer);
        } else if (balanceContainer) {
            balanceContainer.style.display = 'none';
        }

        // Renderizar banner de matchup directo si existe
        if (data.direct_matchup && matchupBanner) {
            const m = data.direct_matchup;
            const diffClass = `diff-${m.diff_level}`;
            const wrColor = m.winrate >= 50 ? '#22c55e' : '#ef4444';
            const mySlug = m.my_champion.toLowerCase().replace(/[^a-z0-9]/g, '');
            const enemySlug = m.enemy_champion.toLowerCase().replace(/[^a-z0-9]/g, '');

            let counterItemsHtml = '';
            if (m.counter_items && m.counter_items.length > 0) {
                counterItemsHtml = `
                    <div style="margin-top: 10px;">
                        <span style="font-size: 11px; font-weight: 700; color: #38bdf8; text-transform: uppercase;">🛡️ Objetos Counter Recomendados:</span>
                        <div style="display: flex; flex-wrap: wrap; gap: 6px; margin-top: 4px;">
                            ${m.counter_items.map(it => `<span class="rune-pill" style="border-color: #38bdf8; font-size: 11px;">${it}</span>`).join('')}
                        </div>
                    </div>
                `;
            }

            let counterNotesHtml = '';
            if (m.counter_notes && m.counter_notes.length > 0) {
                counterNotesHtml = `
                    <div style="margin-top: 8px; font-size: 12px; color: #94a3b8;">
                        ${m.counter_notes.map(n => `<div>• ${n}</div>`).join('')}
                    </div>
                `;
            }

            matchupBanner.style.display = 'block';
            matchupBanner.innerHTML = `
                <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px;">
                    <span style="font-weight: 800; font-size: 14px; color: #fff;">🥊 ENFRENTAMIENTO DIRECTO EN LÍNEA:</span>
                    <span class="diff-badge ${diffClass}">${m.difficulty}</span>
                </div>
                <div style="display: flex; align-items: center; justify-content: space-between; font-size: 15px; font-weight: 700; margin-bottom: 12px;">
                    <div style="display: flex; align-items: center; gap: 8px;">
                        <img src="https://cdn5.lolalytics.com/champx46/${mySlug}.webp" style="width: 32px; height: 32px; border-radius: 6px;" onerror="this.style.display='none'">
                        <span style="color: #38bdf8;">${escapeHtml(m.my_champion)}</span>
                    </div>
                    <span style="font-size: 13px; color: #64748b;">VS</span>
                    <div style="display: flex; align-items: center; gap: 8px;">
                        <span style="color: #f43f5e;">${escapeHtml(m.enemy_champion)}</span>
                        <img src="https://cdn5.lolalytics.com/champx46/${enemySlug}.webp" style="width: 32px; height: 32px; border-radius: 6px;" onerror="this.style.display='none'">
                    </div>
                    <span style="color: ${wrColor}; font-size: 14px; margin-left: 16px;">${m.winrate}% Winrate (${m.games.toLocaleString()} partidas${(m.patches || []).length > 1 ? ` en ${m.patches.length} parches` : ''})</span>
                </div>
                ${(m.patches || []).length > 1 ? `<div style="font-size: 11px; color: #94a3b8; margin: -6px 0 10px;" title="El ${m.winrate}% combina los parches: al empezar uno nuevo pesan más los anteriores y, a medida que el actual junta partidas, pasa a mandar él.">📊 Por parche: ${escapeHtml(patchCompareText(m.patches))}</div>` : ''}
                <div class="matchup-tip-box">
                    <strong>💡 Consejo Táctico:</strong> ${m.tip}
                    ${counterItemsHtml}
                    ${counterNotesHtml}
                </div>
            `;
        } else if (matchupBanner) {
            matchupBanner.style.display = 'none';
        }

        // Renderizar banner de sugerencias de counter en Champ Select si el enemigo eligió antes
        if (data.counter_suggestions && counterBanner) {
            const cs = data.counter_suggestions;
            const enemySlug = cs.enemy_champion.toLowerCase().replace(/[^a-z0-9]/g, '');
            counterBanner.style.display = 'block';
            counterBanner.innerHTML = `
                <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;">
                    <div style="display: flex; align-items: center; gap: 8px;">
                        <img src="https://cdn5.lolalytics.com/champx46/${enemySlug}.webp" style="width: 28px; height: 28px; border-radius: 6px;">
                        <span style="font-weight: 800; font-size: 13px; color: #e2e8f0;">Rival eligió a <strong style="color: #f43f5e;">${escapeHtml(cs.enemy_champion)}</strong>. ¡Counters recomendados para ganar la línea!</span>
                    </div>
                    <span style="font-size: 11px; color: #818cf8; font-weight: 600;">Lolalytics Meta</span>
                </div>
                <div style="display: flex; flex-wrap: wrap; gap: 10px; margin-top: 8px;">
                    ${cs.counters.map(c => `
                        <div class="counter-card-item" style="padding: 6px 12px; flex: 1 1 auto; max-width: 220px;" data-action="open-build" data-champ="${escapeHtml(c.name)}"
                             title="${escapeHtml(`Winrate de ${c.name} contra ${cs.enemy_champion} combinando parches${(c.patches || []).length ? ` · ${patchCompareText(c.patches)}` : ''}`)}">
                            <div class="counter-item-info">
                                <img src="${escapeHtml(c.avatar_url)}" style="width: 26px; height: 26px; border-radius: 6px;">
                                <strong style="font-size: 12px; color: #fff;">${escapeHtml(c.name)}</strong>
                            </div>
                            <span style="color: #22c55e; font-weight: 700; font-size: 12px;">${c.winrate}% vs ${escapeHtml(cs.enemy_champion)}</span>
                        </div>
                    `).join('')}
                </div>
            `;
        } else if (counterBanner) {
            counterBanner.style.display = 'none';
        }

        if (data.status === 'in_game') {
            subtitle.innerText = `🟢 ${data.phase_name} • 10 jugadores en partida`;
            alertBox.style.display = 'none';
            enemiesSection.style.display = 'block';
        } else if (data.status === 'last_game') {
            // La partida terminó (o el cliente está cerrado): se sigue mostrando la última vista
            subtitle.innerText = `🕘 Última partida vista • guardada ${formatSavedAt(data.saved_at)}`;
            enemiesSection.style.display = 'block';
            alertBox.style.display = 'block';
            alertBox.innerHTML = `<div class="last-game-note"><span><strong>🕘 Partida terminada.</strong> Te dejamos el último análisis de esa partida. Se reemplaza solo en cuanto entres a otra selección de campeones o partida.</span><button class="gp-btn gp-btn-ghost" id="clearLastGameBtn">✕ Descartar</button></div>`;
            document.getElementById('clearLastGameBtn').addEventListener('click', () => {
                window.pywebview.api.clear_last_game().then(() => { hideGamePlan(); refreshLobby(); });
            });
        } else if (data.status === 'champ_select') {
            subtitle.innerText = `🟡 ${data.phase_name}`;
            enemiesSection.style.display = (data.enemies && data.enemies.length > 0) ? 'block' : 'none';
            if (data.has_anonymous) {
                alertBox.style.display = 'block';
                alertBox.innerHTML = `<strong>ℹ️ Modo Anónimo de Riot (SoloQ Draft):</strong> Riot oculta los nombres en el lobby. En cuanto arranque la <strong>Pantalla de Carga</strong>, los 10 jugadores (aliados y rivales) aparecerán aquí automáticamente con el análisis completo.`;
            } else {
                alertBox.style.display = 'none';
            }
        }

        const renderPlayerCard = (p) => {
            const isMeClass = p.is_me ? 'is-me' : '';
            const rankStr = p.rank.tier !== 'UNRANKED' && p.rank.tier !== 'ANONIMO' ? `${p.rank.tier} ${p.rank.division} (${p.rank.lp} LP)` : p.rank.tier;
            const wrStr = p.rank.tier !== 'UNRANKED' && p.rank.tier !== 'ANONIMO' ? `${p.rank.winrate}% WR` : '';
            const champStr = p.champion_name ? `<span style="color: #f1f5f9; font-weight: 700;">${escapeHtml(p.champion_name)}</span>` : 'Eligiendo...';

            let badgesHtml = '';
            (p.badges || []).forEach(b => {
                let badgeClass = 'badge-info';
                if (b.includes('RACHA') || b.includes('ALTO') || b.includes('MAIN')) badgeClass = 'badge-streak';
                badgesHtml += `<div class="badge-pill ${badgeClass}">${escapeHtml(b)}</div>`;
            });

            return `
                <div class="scout-card ${isMeClass}">
                    <div class="scout-header">
                        <span class="player-name">${escapeHtml(p.name)} ${p.is_me ? '(TU)' : ''}</span>
                        <span class="player-role" ${p.position_inferred ? 'title="Posición deducida: el juego aún no la confirmó"' : ''}>${escapeHtml(p.assigned_position || 'FILL')}${p.position_inferred ? ' ?' : ''}</span>
                    </div>

                    <div style="font-size: 13px; color: #cbd5e1; margin-top: 2px;">
                        ${champStr}
                    </div>

                    <div class="player-rank">${rankStr}</div>

                    <div class="scout-stats">
                        <span>Ranked: ${wrStr || 'Sin datos'}</span>
                        <span>Racha: ${p.streak}</span>
                    </div>

                    <div style="font-size: 11px; color: #94a3b8;">
                        <strong>Champs:</strong> ${escapeHtml(p.top_champions.join(', ')) || 'Sin datos'}
                    </div>

                    <div class="badges-container">
                        ${badgesHtml}
                    </div>
                </div>
            `;
        };

        alliesContainer.innerHTML = (data.allies || []).map(renderPlayerCard).join('');
        if (data.enemies && data.enemies.length > 0) {
            enemiesContainer.innerHTML = (data.enemies || []).map(renderPlayerCard).join('');
        }
    });
}

function renderTeamBalance(tb, container) {
    if (!tb) {
        container.style.display = 'none';
        return;
    }

    container.style.display = 'block';

    const allyProb = tb.ally_win_prob || 50;
    const enemyProb = tb.enemy_win_prob || 50;
    const allyDmg = tb.allies_stats?.damage_profile || { ad_pct: 50, ap_pct: 50, tank_pct: 0, summary: 'N/A' };
    const enemyDmg = tb.enemies_stats?.damage_profile || { ad_pct: 50, ap_pct: 50, tank_pct: 0, summary: 'N/A' };

    let enemyAlertHtml = '';
    if (enemyDmg.alert) {
        enemyAlertHtml = `<div class="tb-alert-badge">${enemyDmg.alert}</div>`;
    }

    const key = tb.key_players || {};

    container.innerHTML = `
        <div class="team-balance-card">
            <!-- Header con Probabilidad de Victoria -->
            <div class="tb-header">
                <div class="tb-team-badge">
                    <span style="font-size: 24px;">🔵</span>
                    <div>
                        <div class="tb-team-name blue">Tu Equipo (Aliados)</div>
                        <div class="tb-win-prob blue">${allyProb}% <span style="font-size: 13px; font-weight: 600; color: #94a3b8;">Prob. Victoria</span></div>
                    </div>
                </div>

                <div class="tb-vs-badge">
                    <span>⚖️</span>
                    <span>BALANCE DE PARTIDA</span>
                </div>

                <div class="tb-team-badge" style="text-align: right; flex-direction: row-reverse;">
                    <span style="font-size: 24px;">🔴</span>
                    <div>
                        <div class="tb-team-name red">Equipo Rival</div>
                        <div class="tb-win-prob red">${enemyProb}% <span style="font-size: 13px; font-weight: 600; color: #94a3b8;">Prob. Victoria</span></div>
                    </div>
                </div>
            </div>

            <!-- Barra Progresiva Dual -->
            <div class="tb-bar-container">
                <div class="tb-bar-blue" style="width: ${allyProb}%;"></div>
                <div class="tb-bar-red" style="width: ${enemyProb}%;"></div>
                <div class="tb-bar-indicator" style="left: ${allyProb}%;"></div>
            </div>

            <!-- Veredicto Táctico -->
            <div class="tb-verdict-box ${tb.verdict_type || 'balanced'}">
                <div class="tb-verdict-title">${tb.verdict_title}</div>
                <div class="tb-verdict-desc">${tb.verdict_desc}</div>
            </div>

            <!-- 3 Columnas Comparativas -->
            <div class="tb-grid">
                <!-- Columna 1: Estadísticas Colectivas -->
                <div class="tb-card">
                    <div class="tb-card-title">📊 Rendimiento Colectivo</div>
                    <div class="tb-stat-row">
                        <span class="tb-stat-label">Winrate Promedio</span>
                        <div class="tb-stat-val-group">
                            <span style="color: #38bdf8;">${tb.allies_stats?.avg_winrate || 50}%</span>
                            <span style="color: #64748b;">vs</span>
                            <span style="color: #f43f5e;">${tb.enemies_stats?.avg_winrate || 50}%</span>
                        </div>
                    </div>
                    <div class="tb-stat-row">
                        <span class="tb-stat-label">Tier / Elo Medio</span>
                        <div class="tb-stat-val-group">
                            <span style="color: #38bdf8;">${tb.allies_stats?.avg_tier || 'N/A'}</span>
                            <span style="color: #64748b;">vs</span>
                            <span style="color: #f43f5e;">${tb.enemies_stats?.avg_tier || 'N/A'}</span>
                        </div>
                    </div>
                    <div class="tb-stat-row">
                        <span class="tb-stat-label">KDA Promedio</span>
                        <div class="tb-stat-val-group">
                            <span style="color: #38bdf8;">${tb.allies_stats?.avg_kda || 2.0}:1</span>
                            <span style="color: #64748b;">vs</span>
                            <span style="color: #f43f5e;">${tb.enemies_stats?.avg_kda || 2.0}:1</span>
                        </div>
                    </div>
                    <div class="tb-stat-row">
                        <span class="tb-stat-label">Rachas Positivas</span>
                        <div class="tb-stat-val-group">
                            <span style="color: #22c55e;">🔥 ${tb.allies_stats?.streaks_win || 0}</span>
                            <span style="color: #64748b;">vs</span>
                            <span style="color: #f43f5e;">🔥 ${tb.enemies_stats?.streaks_win || 0}</span>
                        </div>
                    </div>
                </div>

                <!-- Columna 2: Perfil de Daño y Composición -->
                <div class="tb-card">
                    <div class="tb-card-title">🛡️ Perfil y Balance de Daño</div>
                    <div style="font-size: 11px; color: #94a3b8; display: flex; justify-content: space-between; margin-top: 2px;">
                        <span>Aliados: ${allyDmg.summary}</span>
                        <span style="color: #38bdf8; font-weight: 700;">${allyDmg.ad_pct}% AD / ${allyDmg.ap_pct}% AP</span>
                    </div>
                    <div class="tb-dmg-bar">
                        <div class="tb-dmg-ad" style="width: ${allyDmg.ad_pct}%;"></div>
                        <div class="tb-dmg-ap" style="width: ${allyDmg.ap_pct}%;"></div>
                        <div class="tb-dmg-tank" style="width: ${allyDmg.tank_pct}%;"></div>
                    </div>

                    <div style="font-size: 11px; color: #94a3b8; display: flex; justify-content: space-between; margin-top: 6px;">
                        <span>Rivales: ${enemyDmg.summary}</span>
                        <span style="color: #f43f5e; font-weight: 700;">${enemyDmg.ad_pct}% AD / ${enemyDmg.ap_pct}% AP</span>
                    </div>
                    <div class="tb-dmg-bar">
                        <div class="tb-dmg-ad" style="width: ${enemyDmg.ad_pct}%;"></div>
                        <div class="tb-dmg-ap" style="width: ${enemyDmg.ap_pct}%;"></div>
                        <div class="tb-dmg-tank" style="width: ${enemyDmg.tank_pct}%;"></div>
                    </div>

                    ${enemyAlertHtml}
                </div>

                <!-- Columna 3: Focos Tácticos Clave -->
                <div class="tb-card">
                    <div class="tb-card-title">🎯 Jugadores Clave</div>
                    ${!key.ally_mvp && !key.enemy_threat ? `<div class="tb-key-sub">Sin datos suficientes (bots o cuentas sin historial).</div>` : ''}
                    ${key.ally_mvp ? `
                        <div class="tb-key-item">
                            <div class="tb-key-title">
                                <span style="color: #38bdf8;">👑 ${escapeHtml(key.ally_mvp.champion)} (${escapeHtml(key.ally_mvp.name)})</span>
                                <span class="tb-key-role" style="color: #38bdf8;">${escapeHtml(key.ally_mvp.role)}</span>
                            </div>
                            <div class="tb-key-sub">Tu Mejor Apuesta: ${escapeHtml(key.ally_mvp.reason)}</div>
                        </div>
                    ` : ''}

                    ${key.enemy_threat ? `
                        <div class="tb-key-item" style="border-color: rgba(244, 63, 94, 0.4);">
                            <div class="tb-key-title">
                                <span style="color: #f43f5e;">⚠️ ${escapeHtml(key.enemy_threat.champion)} (${escapeHtml(key.enemy_threat.name)})</span>
                                <span class="tb-key-role" style="color: #f43f5e;">${escapeHtml(key.enemy_threat.role)}</span>
                            </div>
                            <div class="tb-key-sub">Mayor Amenaza Rival: ${escapeHtml(key.enemy_threat.reason)}</div>
                        </div>
                    ` : ''}

                </div>
            </div>
        </div>
    `;
}
