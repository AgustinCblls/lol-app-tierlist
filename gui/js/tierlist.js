// 1. Cargar y Ordenar Tier List desde Python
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

function initTableSort() {
    const headers = document.querySelectorAll('th[data-sort]');
    headers.forEach(th => {
        th.addEventListener('click', () => {
            const key = th.getAttribute('data-sort');
            if (currentSortKey === key) {
                currentSortDirection = (currentSortDirection === 'asc') ? 'desc' : 'asc';
            } else {
                currentSortKey = key;
                // Por defecto: Porcentajes y Tiers ordenan descendente primero (mejor a peor)
                // Nombres, roles y rank numérico ordenan ascendente primero (1, 2, 3 o A-Z)
                currentSortDirection = (key === 'rank' || key === 'name' || key === 'lane') ? 'asc' : 'desc';
            }
            renderTierlistTable();
        });
    });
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
    const thList = document.querySelectorAll('th[data-sort]');
    thList.forEach(th => {
        const key = th.getAttribute('data-sort');
        const icon = th.querySelector('.sort-icon');
        if (key === currentSortKey) {
            th.classList.add('sort-active');
            if (icon) {
                icon.innerText = currentSortDirection === 'asc' ? '▲' : '▼';
            }
        } else {
            th.classList.remove('sort-active');
            if (icon) {
                icon.innerText = '⇅';
            }
        }
    });
}

function renderTierlistTable() {
    if (!currentTierlistData || !currentTierlistData.champions) return;
    const tbody = document.getElementById('tierTableBody');
    if (!tbody) return;

    updateSortHeaders();

    const sortedChamps = sortChampions(currentTierlistData.champions, currentSortKey, currentSortDirection);

    let rowsHtml = '';
    sortedChamps.forEach(c => {
        const deltaSign = c.delta >= 0 ? '+' : '';
        const deltaColor = c.delta >= 0 ? 'wr-green' : 'wr-red';
        const tierClass = `tier-${(c.tier || 'B').replace('+', '-plus')}`;
        const slug = (c.name || '').toLowerCase().replace(/[^a-z0-9]/g, '');
        const avatarUrl = `https://cdn5.lolalytics.com/champx46/${slug}.webp`;

        rowsHtml += `
            <tr data-action="open-build" data-champ="${escapeHtml(c.name)}">
                <td class="col-rank" style="font-weight: 700; color: #94a3b8;">${c.rank != null ? c.rank : '-'}</td>
                <td class="col-tier"><span class="tier-badge ${tierClass}">${escapeHtml(c.tier)}</span></td>
                <td class="col-champ">
                    <div class="champ-cell">
                        <img class="champ-avatar" src="${avatarUrl}" onerror="this.style.display='none'">
                        <span>${escapeHtml(c.name)}</span>
                    </div>
                </td>
                <td class="col-lane" style="text-transform: capitalize; color: #94a3b8;">${escapeHtml(c.lane)}</td>
                <td class="col-wr">
                    <span class="${deltaColor}">${c.winrate}%</span>
                    <span class="wr-delta">(${deltaSign}${c.delta}%)</span>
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
    tbody.innerHTML = `<tr><td colspan="7" style="text-align: center; padding: 30px; color: #64748b;">Cargando campeones en ${lane.toUpperCase()}...</td></tr>`;

    if (!window.pywebview || !window.pywebview.api) return;

    window.pywebview.api.get_tierlist(lane).then(data => {
        if (!data || !data.champions) return;

        currentTierlistData = data;
        document.getElementById('patchPill').innerText = `Parche ${data.patch} • Media Esmeralda+: ${data.average_winrate}% • (${data.champions.length} Campeones)`;

        renderTierlistTable();
    }).catch(err => {
        tbody.innerHTML = `<tr><td colspan="7" style="text-align: center; color: #ef4444;">Error al cargar: ${escapeHtml(err)}</td></tr>`;
    });
}

// Cambiar a la pestaña de builds desde la tabla
function switchToBuild(champName, lane = 'all') {
    document.querySelectorAll('.nav-tab').forEach(t => t.classList.remove('active'));
    document.querySelectorAll('.tab-pane').forEach(p => p.classList.remove('active'));

    document.querySelector('[data-tab="build-tab"]').classList.add('active');
    document.getElementById('build-tab').classList.add('active');

    document.getElementById('champSearchInput').value = champName;
    currentBuildRole = lane || 'all';

    // Actualizar botones de rol en la barra
    document.querySelectorAll('.build-role-btn').forEach(b => {
        b.classList.toggle('active', b.getAttribute('data-role') === currentBuildRole);
    });

    loadBuild(champName, currentBuildRole);
}
