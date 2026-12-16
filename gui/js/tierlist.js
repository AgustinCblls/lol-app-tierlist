// 1. Cargar, Filtrar y Ordenar Tier List desde Python
const TIER_SORT_WEIGHT = {
    'S+': 15, 'S': 14, 'S-': 13,
    'A+': 12, 'A': 11, 'A-': 10,
    'B+': 9,  'B': 8,  'B-': 7,
    'C+': 6,  'C': 5,  'C-': 4,
    'D+': 3,  'D': 2,  'D-': 1
};

let currentTierlistData = null;
let currentSortKey = 'rank';
let currentSortDirection = 'asc';
let currentTierSearch = '';
let tierlistRequestId = 0;

function initTableSort() {
    const headers = document.querySelectorAll('.meta-tier-table th[data-sort]');
    headers.forEach(th => {
        th.addEventListener('click', () => {
            const key = th.getAttribute('data-sort');
            if (currentSortKey === key) {
                currentSortDirection = (currentSortDirection === 'asc') ? 'desc' : 'asc';
            } else {
                currentSortKey = key;
                currentSortDirection = (key === 'rank' || key === 'name' || key === 'lane') ? 'asc' : 'desc';
            }
            renderTierlistTable();
        });
    });

    const searchInput = document.getElementById('tierSearchInput');
    if (searchInput) {
        searchInput.addEventListener('input', () => {
            currentTierSearch = searchInput.value.trim().toLowerCase();
            renderTierlistTable();
        });
    }
}

function tierBadgeClass(tier) {
    const clean = String(tier || 'B').trim();
    return 'tier-' + clean.replace('-', '-minus').replace('+', '-plus').replace(/[^a-zA-Z0-9-]/g, '');
}

function sortChampions(champions, key, direction) {
    const mult = direction === 'asc' ? 1 : -1;
    return [...champions].sort((a, b) => {
        if (key === 'rank') {
            const rA = a.rank != null ? a.rank : 999;
            const rB = b.rank != null ? b.rank : 999;
            return (rA - rB) * mult;
        }
        if (key === 'tier') {
            const tA = TIER_SORT_WEIGHT[a.tier] || 0;
            const tB = TIER_SORT_WEIGHT[b.tier] || 0;
            return (tA - tB) * mult;
        }
        if (key === 'name') {
            return (a.name || '').localeCompare(b.name || '') * mult;
        }
        if (key === 'lane') {
            return (a.lane || '').localeCompare(b.lane || '') * mult;
        }
        if (key === 'winrate') {
            return ((a.winrate || 0) - (b.winrate || 0)) * mult;
        }
        if (key === 'pickrate') {
            return ((a.pickrate || 0) - (b.pickrate || 0)) * mult;
        }
        if (key === 'banrate') {
            return ((a.banrate || 0) - (b.banrate || 0)) * mult;
        }
        return 0;
    });
}

function updateSortHeaders() {
    const thList = document.querySelectorAll('.meta-tier-table th[data-sort]');
    thList.forEach(th => {
        const key = th.getAttribute('data-sort');
        const icon = th.querySelector('.sort-icon');
        if (key === currentSortKey) {
            th.classList.add('sort-active');
            if (icon) icon.innerText = currentSortDirection === 'asc' ? '▲' : '▼';
        } else {
            th.classList.remove('sort-active');
            if (icon) icon.innerText = '⇅';
        }
    });
}

function renderTierlistTable() {
    if (!currentTierlistData || !currentTierlistData.champions) return;
    const tbody = document.getElementById('tierTableBody');
    if (!tbody) return;

    updateSortHeaders();

    let list = currentTierlistData.champions;
    if (currentTierSearch) {
        const q = currentTierSearch.replace(/[^a-z0-9]/g, '');
        list = list.filter(c => {
            const name = String(c.name || '').toLowerCase();
            return name.includes(currentTierSearch) || (q && name.replace(/[^a-z0-9]/g, '').includes(q));
        });
    }

    const sortedChamps = sortChampions(list, currentSortKey, currentSortDirection);
    if (!sortedChamps.length) {
        tbody.innerHTML = '<tr><td colspan="7" style="text-align: center; padding: 30px; color: #64748b;">Ningún campeón coincide con el filtro.</td></tr>';
        return;
    }

    const laneOverride = currentLane && currentLane !== 'all' ? currentLane : '';
    let rowsHtml = '';
    sortedChamps.forEach(c => {
        const hasDelta = typeof c.delta === 'number' && !Number.isNaN(c.delta);
        const deltaSign = hasDelta && c.delta >= 0 ? '+' : '';
        const deltaColor = hasDelta && c.delta >= 0 ? 'wr-green' : 'wr-red';
        const deltaHtml = hasDelta ? `<span class="wr-delta">(${deltaSign}${c.delta}%)</span>` : '';
        const tierClass = tierBadgeClass(c.tier);
        const avatarUrl = championAvatarUrl(c.name, c.slug);
        const targetRole = laneOverride || (c.lane && c.lane !== 'all' ? c.lane : 'all');

        rowsHtml += `
            <tr data-action="open-build" data-champ="${escapeHtml(c.name)}" data-role="${escapeHtml(targetRole)}">
                <td class="col-rank" style="font-weight: 700; color: #94a3b8;">${c.rank != null ? c.rank : '-'}</td>
                <td class="col-tier"><span class="tier-badge ${tierClass}">${escapeHtml(c.tier)}</span></td>
                <td class="col-champ">
                    <div class="champ-cell">
                        <img class="champ-avatar" src="${escapeHtml(avatarUrl)}" onerror="this.style.display='none'">
                        <span>${escapeHtml(c.name)}</span>
                    </div>
                </td>
                <td class="col-lane" style="text-transform: capitalize; color: #94a3b8;">${escapeHtml(roleName(c.lane))}</td>
                <td class="col-wr">
                    <span class="${deltaColor}">${c.winrate}%</span>
                    ${deltaHtml}
                </td>
                <td class="col-pr">${c.pickrate}%</td>
                <td class="col-br">${c.banrate}%</td>
            </tr>
        `;
    });

    tbody.innerHTML = rowsHtml;
}

function loadTierlist(lane) {
    const tbody = document.getElementById('tierTableBody');
    const reqId = ++tierlistRequestId;
    tbody.innerHTML = `<tr><td colspan="7" style="text-align: center; padding: 30px; color: #64748b;">Cargando campeones en ${escapeHtml(String(lane || 'all').toUpperCase())}...</td></tr>`;

    if (!window.pywebview || !window.pywebview.api) return;

    window.pywebview.api.get_tierlist(lane).then(data => {
        if (reqId !== tierlistRequestId) return;
        if (!data || !Array.isArray(data.champions)) {
            tbody.innerHTML = '<tr><td colspan="7" style="text-align: center; padding: 30px; color: #f43f5e;">No se recibieron datos de la Tier List.</td></tr>';
            return;
        }

        currentTierlistData = data;
        if (lane === 'all') { desktop.meta = data; renderHome(); }
        if (typeof populateChampionDatalist === 'function') {
            populateChampionDatalist(data.champions.map(c => c.name));
        }
        document.getElementById('patchPill').innerText = `Parche ${data.patch} · Esmeralda+ · ${data.champions.length} campeones${data.stale_at ? " · Guardado " + formatSavedAt(data.stale_at) : ""}`;

        renderTierlistTable();
    }).catch(err => {
        if (reqId !== tierlistRequestId) return;
        if (lane === 'all') { desktop.metaError = true; renderHome(); }
        document.getElementById('patchPill').textContent = 'Sin conexión a Lolalytics';
        tbody.innerHTML = `<tr><td colspan="7" style="text-align: center; padding: 30px; color: #ef4444;">Error al cargar: ${escapeHtml(err)}</td></tr>`;
    });
}

// Cambiar a la pestaña de builds desde la tabla
function switchToBuild(champName, lane = 'all') {
    activateTab('build-tab');

    const normalized = ({ mid: 'middle', adc: 'bottom', utility: 'support' }[String(lane || '').toLowerCase()]) || lane || 'all';
    document.getElementById('champSearchInput').value = champName;
    currentBuildRole = normalized;

    // Actualizar botones de rol en la barra
    document.querySelectorAll('.build-role-btn').forEach(b => {
        b.classList.toggle('active', b.getAttribute('data-role') === currentBuildRole);
    });

    loadBuild(champName, currentBuildRole);
}
