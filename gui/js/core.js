// Estado global de la aplicacion en el frontend
let currentLane = 'all';
let currentBuildRole = 'all';
let currentLoadedBuild = null;
let autoRunesEnabled = true;
let lastScoutedPhase = null;
let champSelectTicks = 0;
let inGameTicks = 0;
let activeHotkey = null;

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

    // Esperar a que la API de PyWebView este disponible
    window.addEventListener('pywebviewready', () => {
        console.log("[+] PyWebView API conectado exitosamente.");
        loadTierlist('all');
        checkLoLStatus();
        loadRiotKeyStatus();
        loadAiKeyStatus();

        if (window.pywebview.api.get_configured_hotkey) {
            window.pywebview.api.get_configured_hotkey().then(savedKey => {
                const sel = document.getElementById('hotkeySelector');
                if (sel && savedKey) {
                    sel.value = savedKey;
                    activeHotkey = savedKey;
                }
            });
        }

        // Monitoreo continuo de estado cada 3 segundos
        setInterval(checkLoLStatus, 3000);
    });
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
    const panes = document.querySelectorAll('.tab-pane');

    tabs.forEach(tab => {
        tab.addEventListener('click', () => {
            tabs.forEach(t => t.classList.remove('active'));
            panes.forEach(p => p.classList.remove('active'));

            tab.classList.add('active');
            const targetId = tab.getAttribute('data-tab');
            document.getElementById(targetId).classList.add('active');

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
    document.getElementById('applyRunesBtn').addEventListener('click', () => {
        if (!currentLoadedBuild) return;
        const champName = currentLoadedBuild.champion;
        const role = currentBuildRole || 'all';
        if (window.pywebview && window.pywebview.api) {
            window.pywebview.api.apply_runes_and_items(champName, role, false).then(success => {
                if (success) {
                    alert(`¡Runas y Conjunto de Objetos (${role.toUpperCase()}) para ${champName} aplicados con éxito!\n\nLos objetos aparecerán en la tienda de LoL al presionar la tecla P.`);
                } else {
                    alert('No se pudo aplicar. Asegúrate de tener el cliente de LoL abierto.');
                }
            });
        }
    });

    // Botón: Inyectar Todas las Builds del Campeón (Multi-Rol / Flex)
    const multiBtn = document.getElementById('applyMultiBuildsBtn');
    if (multiBtn) {
        multiBtn.addEventListener('click', () => {
            if (!currentLoadedBuild) return;
            const champName = currentLoadedBuild.champion;
            const role = currentBuildRole || 'all';
            if (window.pywebview && window.pywebview.api) {
                window.pywebview.api.apply_runes_and_items(champName, role, true).then(success => {
                    if (success) {
                        alert(`¡Todas las variantes de build para ${champName} (Multi-Rol / Flex) fueron inyectadas a la tienda!\n\nAl presionar la tecla P en el juego, podrás alternar en el menú desplegable superior entre todos sus roles (Mid, Support, Multi-Rol, etc.).`);
                    } else {
                        alert('No se pudo aplicar. Asegúrate de tener el cliente de LoL abierto.');
                    }
                });
            }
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
    const runeToggle = document.getElementById('toggleSwitch');
    if (runeToggle) {
        runeToggle.addEventListener('click', () => {
            autoRunesEnabled = !autoRunesEnabled;
            runeToggle.classList.toggle('active', autoRunesEnabled);
            if (window.pywebview && window.pywebview.api) {
                window.pywebview.api.set_auto_runes(autoRunesEnabled);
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
                        console.log(`[+] Tecla rápida actualizada a ${selectedKey.toUpperCase()}`);
                    } else {
                        // Windows no dejó registrar la combinación: el atajo anterior sigue activo
                        if (activeHotkey) hotkeySelector.value = activeHotkey;
                        alert(`No se pudo registrar ${selectedKey.toUpperCase()}: probablemente otra aplicación ya usa esa combinación.`);
                    }
                });
            }
        });
    }
}
