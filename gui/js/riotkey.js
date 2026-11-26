// 8. API keys (Riot e IA): se configuran desde la cabecera de la pestaña Scouting, antes de entrar a partida
function renderRiotKeyStatus(status) {
    const btn = document.getElementById('riotKeyBtn');
    const text = document.getElementById('riotKeyStatusText');
    if (!btn || !text) return;

    btn.classList.remove('rk-ok', 'rk-bad');
    if (!status || !status.configured) {
        btn.innerText = '🔑 Riot API';
        text.innerText = 'Sin key: los jugadores se leen solo del cliente local (más lento y a veces incompleto).';
    } else if (status.valid) {
        btn.classList.add('rk-ok');
        btn.innerText = '🔑 Riot API ✓';
        text.innerText = `Key válida${status.platform ? ` (${status.platform.toUpperCase()})` : ''}. En la pantalla de carga los 10 jugadores salen de la Riot API.`;
    } else {
        btn.classList.add('rk-bad');
        btn.innerText = '🔑 Riot API ✗';
        text.innerText = 'La key fue rechazada: es inválida o caducó (las de desarrollo duran 24 h). Pega una nueva.';
    }
    if (status && status.message) text.innerText = status.message;
}

function initRiotKey() {
    const btn = document.getElementById('riotKeyBtn');
    const panel = document.getElementById('riotKeyPanel');
    if (!btn || !panel) return;

    btn.addEventListener('click', () => {
        const opening = panel.style.display === 'none';
        closeKeyPanels();
        panel.style.display = opening ? 'block' : 'none';
        if (opening && window.pywebview && window.pywebview.api) {
            window.pywebview.api.get_riot_api_status(true).then(renderRiotKeyStatus);
        }
    });

    document.getElementById('riotKeySaveBtn').addEventListener('click', () => {
        const input = document.getElementById('riotKeyInput');
        const saveBtn = document.getElementById('riotKeySaveBtn');
        saveBtn.disabled = true;
        window.pywebview.api.set_riot_api_key(input.value).then(status => {
            saveBtn.disabled = false;
            if (status.configured || !input.value) input.value = '';
            renderRiotKeyStatus(status);
            if (status.valid) refreshLobby(true);
        }).catch(() => { saveBtn.disabled = false; });
    });
}

function loadRiotKeyStatus() {
    if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.get_riot_api_status) return;
    // Al abrir la app se comprueba la key de verdad (una petición barata), no solo que esté guardada
    window.pywebview.api.get_riot_api_status(true).then(renderRiotKeyStatus);
}

function closeKeyPanels() {
    ['riotKeyPanel', 'aiKeyPanel'].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.style.display = 'none';
    });
}

// --- IA de la estrategia (Gemini o Claude)
function renderAiKeyStatus(status) {
    const btn = document.getElementById('aiKeyBtn');
    const text = document.getElementById('aiKeyStatusText');
    if (!btn || !text) return;

    btn.classList.remove('rk-ok', 'rk-bad');
    if (!status || !status.configured) {
        btn.innerText = '🧠 IA';
        text.innerText = 'Sin key: no se genera la estrategia de partida. Pega una key de Gemini o de Anthropic.';
    } else if (status.valid === false) {
        btn.classList.add('rk-bad');
        btn.innerText = `🧠 ${status.provider} ✗`;
        text.innerText = status.message || `La key de ${status.provider} fue rechazada. Pega una nueva.`;
    } else {
        if (status.valid) btn.classList.add('rk-ok');
        btn.innerText = `🧠 ${status.provider}${status.valid ? ' ✓' : ''}`;
        text.innerText = status.message || `Usando ${status.provider} (${status.model})${status.valid ? ': la key funciona' : ''}. La estrategia se genera al llegar a la selección de campeones.`;
    }
}

function initAiKey() {
    const btn = document.getElementById('aiKeyBtn');
    const panel = document.getElementById('aiKeyPanel');
    if (!btn || !panel) return;

    btn.addEventListener('click', () => openAiKeyPanel(panel.style.display === 'none'));

    document.getElementById('aiKeySaveBtn').addEventListener('click', () => {
        const input = document.getElementById('aiKeyInput');
        const saveBtn = document.getElementById('aiKeySaveBtn');
        saveBtn.disabled = true;
        window.pywebview.api.set_ai_api_key(input.value).then(ok => {
            if (!ok) {
                saveBtn.disabled = false;
                document.getElementById('aiKeyStatusText').innerText = 'Esa key no parece válida. Revisa que la pegaste completa.';
                return;
            }
            input.value = '';
            window.pywebview.api.get_ai_status(true).then(status => {
                saveBtn.disabled = false;
                renderAiKeyStatus(status);
                // Si ya hay partida, generar la estrategia con la key nueva
                if (document.getElementById('scoutActiveContent').style.display === 'block') loadGamePlan(false);
            });
        }).catch(() => { saveBtn.disabled = false; });
    });
}

function openAiKeyPanel(open = true) {
    const panel = document.getElementById('aiKeyPanel');
    if (!panel) return;
    closeKeyPanels();
    panel.style.display = open ? 'block' : 'none';
    if (open && window.pywebview && window.pywebview.api) {
        window.pywebview.api.get_ai_status(true).then(renderAiKeyStatus);
    }
}

function loadAiKeyStatus() {
    if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.get_ai_status) return;
    window.pywebview.api.get_ai_status(true).then(renderAiKeyStatus);
}
