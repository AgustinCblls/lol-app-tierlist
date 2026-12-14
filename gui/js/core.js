// Estado global de la aplicacion en el frontend
let currentLane = 'all';
let currentBuildRole = 'all';
let currentLoadedBuild = null;
let autoRunesEnabled = true;
let lastScoutedPhase = null;
let champSelectTicks = 0;
let inGameTicks = 0;
let activeHotkey = null;
let pywebviewInitialized = false;

function syncAutoRunesUI(enabled) {
    autoRunesEnabled = Boolean(enabled);
    const runeToggle = document.getElementById('toggleSwitch');
    const container = document.getElementById('autoRuneToggle');
    if (runeToggle) runeToggle.classList.toggle('active', autoRunesEnabled);
    if (container) container.setAttribute('aria-checked', autoRunesEnabled ? 'true' : 'false');
}

function onPyWebViewReady() {
    if (pywebviewInitialized || !window.pywebview || !window.pywebview.api) return;
    pywebviewInitialized = true;
    console.log("[+] PyWebView API conectado exitosamente.");
    loadTierlist('all');
    checkLoLStatus();
    loadRiotKeyStatus();
    loadAiKeyStatus();

    if (window.pywebview.api.get_auto_runes) {
        window.pywebview.api.get_auto_runes().then(syncAutoRunesUI).catch(() => {});
    }

    if (window.pywebview.api.get_configured_hotkey) {
        window.pywebview.api.get_configured_hotkey().then(savedKey => {
            const sel = document.getElementById('hotkeySelector');
            if (sel && savedKey) {
                sel.value = savedKey;
                activeHotkey = savedKey;
            }
        }).catch(() => {});
    }

    // Monitoreo continuo de estado cada 3 segundos
    setInterval(checkLoLStatus, 3000);
}

document.addEventListener('DOMContentLoaded', () => {
    initTabs();
    initSidebar();
    initLaneFilters();
    initBuildRoleFilters();
    initTableSort();
    initSearch();
    initToggle();
    initMatchupSearch();
    initProfile();
    initDelegatedActions();
    initRiotKey();
    initAiKey();

    // Esperar a que la API de PyWebView este disponible (y cubrir el caso en que ya disparó antes)
    window.addEventListener('pywebviewready', onPyWebViewReady);
    if (window.pywebview && window.pywebview.api) onPyWebViewReady();
});

// Fecha de un guardado (epoch en segundos): "hoy 23:10", "ayer 18:02" o "24/11 18:02"
function formatSavedAt(epochSeconds) {
    if (!epochSeconds) return '';
    const d = new Date(epochSeconds * 1000);
    const time = d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
    const today = new Date();
    const yesterday = new Date(today); yesterday.setDate(today.getDate() - 1);
    if (d.toDateString() === today.toDateString()) return `hoy ${time}`;
    if (d.toDateString() === yesterday.toDateString()) return `ayer ${time}`;
    return `${d.toLocaleDateString([], { day: '2-digit', month: '2-digit' })} ${time}`;
}

// Escapa texto externo (nombres de jugadores, datos de Lolalytics, errores) antes de insertarlo con innerHTML
function escapeHtml(value) {
    return String(value ?? '')
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

// Slug canónico de Lolalytics para iconos de campeones (mismas excepciones que lolalytics.py)
const CHAMPION_SLUG_OVERRIDES = {
    'wukong': 'wukong',
    'monkeyking': 'wukong',
    'nunu & willump': 'nunu',
    'nunu and willump': 'nunu',
    'renata glasc': 'renata',
};

function championSlug(name, fallbackSlug = '') {
    if (fallbackSlug && /^[a-z0-9]+$/.test(fallbackSlug)) return fallbackSlug;
    const clean = String(name || '').trim().toLowerCase();
    if (CHAMPION_SLUG_OVERRIDES[clean]) return CHAMPION_SLUG_OVERRIDES[clean];
    return clean.replace(/[^a-z0-9]/g, '');
}

function championAvatarUrl(name, slug = '') {
    return `https://cdn5.lolalytics.com/champx46/${championSlug(name, slug)}.webp`;
}

// Autocompletado compartido de campeones para buscadores de Builds y Matchups
const knownChampionNames = new Set();
function populateChampionDatalist(names) {
    const dl = document.getElementById('championsDatalist');
    if (!dl || !Array.isArray(names)) return;
    let added = false;
    names.forEach(n => {
        const clean = String(n || '').trim();
        if (clean && !knownChampionNames.has(clean)) {
            knownChampionNames.add(clean);
            added = true;
        }
    });
    if (!added) return;
    dl.innerHTML = '';
    [...knownChampionNames].sort((a, b) => a.localeCompare(b)).forEach(name => {
        const opt = document.createElement('option');
        opt.value = name;
        dl.appendChild(opt);
    });
}

// Notificación toast no bloqueante (reemplaza window.alert)
function showToast(message, type = 'info', duration = 3800) {
    const container = document.getElementById('toastContainer');
    if (!container) return;
    const toast = document.createElement('div');
    toast.className = `toast ${type}`;
    toast.textContent = String(message || '');
    container.appendChild(toast);
    const remove = () => {
        toast.classList.add('hiding');
        setTimeout(() => toast.remove(), 260);
    };
    toast.addEventListener('click', remove);
    setTimeout(remove, duration);
}

// Cambio unificado de pestaña
function activateTab(tabId) {
    const tabs = document.querySelectorAll('.nav-tab');
    const panes = document.querySelectorAll('.tab-pane');
    tabs.forEach(t => t.classList.toggle('active', t.getAttribute('data-tab') === tabId));
    panes.forEach(p => p.classList.toggle('active', p.id === tabId));
}

// Partidas en corto: 950, 4,1k, 16k
function shortGames(n) {
    n = Number(n) || 0;
    if (n >= 10000) return `${Math.round(n / 1000)}k`;
    if (n >= 1000) return `${(n / 1000).toFixed(1).replace('.', ',')}k`;
    return String(n);
}

// Un matchup en cada parche: [{patch, winrate, games}] -> "16.24 50.7% (1,1k) · 16.23 49.5% (16k)"
function patchCompareText(patches, withGames = true) {
    return (patches || []).map(p => `${p.patch} ${Number(p.winrate).toFixed(1)}%${withGames ? ` (${shortGames(p.games)})` : ''}`).join(' · ');
}

// Clics en tarjetas generadas dinámicamente: el campeón viaja en atributos data-* en vez de
// armarse dentro de un onclick, así funcionan los nombres con apóstrofe (Kai'Sa, Cho'Gath...)
function initDelegatedActions() {
    document.addEventListener('click', (e) => {
        const el = e.target.closest('[data-action]');
        if (!el) return;
        if (el.dataset.action === 'open-build') {
            switchToBuild(el.dataset.champ, el.dataset.role || 'all');
        } else if (el.dataset.action === 'compare') {
            directCompareFromCounter(el.dataset.myChamp, el.dataset.enemyChamp);
        } else if (el.dataset.action === 'hover-pick') {
            hoverPick(el.dataset.champ);   // el botón está dentro de la fila: no abre la build
        }
    });
}

// Navegacion entre Pestañas
function initTabs() {
    const tabs = document.querySelectorAll('.nav-tab');

    tabs.forEach(tab => {
        tab.addEventListener('click', () => {
            const targetId = tab.getAttribute('data-tab');
            activateTab(targetId);

            if (targetId === 'scout-tab') {
                refreshLobby();
            } else if (targetId === 'profile-tab') {
                loadUserProfile();
            }
        });
    });
}

// Control del Menú Lateral (Sidebar)
function initSidebar() {
    const sidebar = document.getElementById('appSidebar');
    const toggleBtn = document.getElementById('sidebarToggleBtn');
    const collapseBtn = document.getElementById('sidebarCollapseBtn');

    const toggleSidebar = () => {
        if (!sidebar) return;
        const isCollapsed = sidebar.classList.toggle('collapsed');
        localStorage.setItem('lol_companion_sidebar_collapsed', isCollapsed ? '1' : '0');
    };

    if (toggleBtn) toggleBtn.addEventListener('click', toggleSidebar);
    if (collapseBtn) collapseBtn.addEventListener('click', toggleSidebar);

    // Restaurar preferencia previa del usuario
    if (localStorage.getItem('lol_companion_sidebar_collapsed') === '1' && sidebar) {
        sidebar.classList.add('collapsed');
    }
}

// Filtros por linea en Tier List
function initLaneFilters() {
    const buttons = document.querySelectorAll('.lane-btn');
    buttons.forEach(btn => {
        btn.addEventListener('click', () => {
            buttons.forEach(b => b.classList.remove('active'));
            btn.classList.add('active');
            currentLane = btn.getAttribute('data-lane');
            loadTierlist(currentLane);
        });
    });
}

// Buscador de Campeones
function initSearch() {
    const input = document.getElementById('champSearchInput');
    const btn = document.getElementById('searchBtn');

    const handleSearch = () => {
        const query = input.value.trim();
        if (query) {
            loadBuild(query, currentBuildRole);
        }
    };

    btn.addEventListener('click', handleSearch);
    input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') handleSearch();
    });

    // Botón: Inyectar Runas y Build del Rol Actual
    const applyBtn = document.getElementById('applyRunesBtn');
    applyBtn.addEventListener('click', () => {
        if (!currentLoadedBuild || !window.pywebview || !window.pywebview.api) return;
        const champName = currentLoadedBuild.champion;
        const role = currentBuildRole || 'all';
        applyBtn.disabled = true;
        window.pywebview.api.apply_runes_and_items(champName, role, false).then(success => {
            applyBtn.disabled = false;
            if (success) {
                showToast(`Runas y Build (${role.toUpperCase()}) para ${champName} aplicadas. Pulsa P en el juego para ver los objetos.`, 'ok');
            } else {
                showToast('No se pudo aplicar. Asegúrate de tener el cliente de LoL abierto.', 'error');
            }
        }).catch(() => {
            applyBtn.disabled = false;
            showToast('Error al aplicar las runas y objetos.', 'error');
        });
    });

    // Botón: Inyectar Todas las Builds del Campeón (Multi-Rol / Flex)
    const multiBtn = document.getElementById('applyMultiBuildsBtn');
    if (multiBtn) {
        multiBtn.addEventListener('click', () => {
            if (!currentLoadedBuild || !window.pywebview || !window.pywebview.api) return;
            const champName = currentLoadedBuild.champion;
            const role = currentBuildRole || 'all';
            multiBtn.disabled = true;
            window.pywebview.api.apply_runes_and_items(champName, role, true).then(success => {
                multiBtn.disabled = false;
                if (success) {
                    showToast(`Todas las builds viables de ${champName} fueron inyectadas a la tienda (tecla P).`, 'ok');
                } else {
                    showToast('No se pudo aplicar. Asegúrate de tener el cliente de LoL abierto.', 'error');
                }
            }).catch(() => {
                multiBtn.disabled = false;
                showToast('Error al inyectar las builds multi-rol.', 'error');
            });
        });
    }

    document.getElementById('refreshLobbyBtn').addEventListener('click', () => refreshLobby(true));
}

// Control de Filtros de Rol en Builds & Runas
function initBuildRoleFilters() {
    const roleBtns = document.querySelectorAll('.build-role-btn');
    roleBtns.forEach(btn => {
        btn.addEventListener('click', () => {
            roleBtns.forEach(b => b.classList.remove('active'));
            btn.classList.add('active');
            currentBuildRole = btn.getAttribute('data-role');
            if (currentLoadedBuild && currentLoadedBuild.champion) {
                loadBuild(currentLoadedBuild.champion, currentBuildRole);
            }
        });
    });
}

// Switch de Auto-Runas y Selector de Atajo para Superponer App
function initToggle() {
    const toggleBox = document.getElementById('autoRuneToggle') || document.getElementById('toggleSwitch');
    if (toggleBox) {
        const flip = () => {
            const next = !autoRunesEnabled;
            syncAutoRunesUI(next);
            if (window.pywebview && window.pywebview.api && window.pywebview.api.set_auto_runes) {
                window.pywebview.api.set_auto_runes(next);
            }
        };
        toggleBox.addEventListener('click', flip);
        toggleBox.addEventListener('keydown', (e) => {
            if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                flip();
            }
        });
    }

    const hotkeySelector = document.getElementById('hotkeySelector');
    if (hotkeySelector) {
        hotkeySelector.addEventListener('change', (e) => {
            const selectedKey = e.target.value;
            if (window.pywebview && window.pywebview.api) {
                window.pywebview.api.set_hotkey_config(selectedKey).then(ok => {
                    if (ok) {
                        activeHotkey = selectedKey;
                        showToast(`Atajo global actualizado a ${selectedKey.toUpperCase()}.`, 'ok', 2500);
                    } else {
                        // Windows no dejó registrar la combinación: el atajo anterior sigue activo
                        if (activeHotkey) hotkeySelector.value = activeHotkey;
                        showToast(`No se pudo registrar ${selectedKey.toUpperCase()}: otra aplicación ya usa esa combinación.`, 'error', 4500);
                    }
                });
            }
        });
    }
}
