// 8. API keys (Riot e IA): se configuran desde la cabecera de la pestaña Scouting, antes de entrar a partida
function renderRiotKeyStatus(status) {
    const btn = document.getElementById('riotKeyBtn');
    const text = document.getElementById('riotKeyStatusText');
    if (!btn || !text) return;

    btn.classList.remove('rk-ok', 'rk-bad');
    if (!status || !status.configured) {
        btn.innerText = 'Riot API';
        text.innerText = 'Sin clave: los jugadores se leen solo del cliente local (más lento y a veces incompleto).';
    } else if (status.valid === true) {
        btn.classList.add('rk-ok');
        btn.innerText = 'Riot API ✓';
        text.innerText = `Clave válida${status.platform ? ` (${status.platform.toUpperCase()})` : ''}. En la pantalla de carga los 10 jugadores salen de la Riot API.`;
    } else if (status.valid === false) {
        btn.classList.add('rk-bad');
        btn.innerText = 'Riot API ✗';
        text.innerText = 'La clave fue rechazada: es inválida o caducó (las de desarrollo duran 24 h). Pega una nueva.';
    } else {
        btn.innerText = 'Riot API';
        text.innerText = `Clave guardada${status.platform ? ` (${status.platform.toUpperCase()})` : ''}, pero no se pudo comprobar ahora mismo (¿sin conexión?).`;
    }
    if (status && status.message) text.innerText = status.message;
}

let keyPanelEscBound = false;

function bindKeyPanelEscape() {
    if (keyPanelEscBound) return;
    keyPanelEscBound = true;
    document.addEventListener('keydown', e => {
        if (e.key === 'Escape') closeKeyPanels();
    });
}

function initRiotKey() {
    const btn = document.getElementById('riotKeyBtn');
    const panel = document.getElementById('riotKeyPanel');
    if (!btn || !panel) return;
    bindKeyPanelEscape();

    btn.addEventListener('click', () => {
        const opening = panel.style.display === 'none';
        closeKeyPanels();
        panel.style.display = opening ? 'block' : 'none';
        if (opening && window.pywebview && window.pywebview.api) {
            window.pywebview.api.get_riot_api_status(true).then(renderRiotKeyStatus).catch(() => {});
        }
    });

    const input = document.getElementById('riotKeyInput');
    const saveBtn = document.getElementById('riotKeySaveBtn');
    const handleSaveRiotKey = () => {
        if (!window.pywebview || !window.pywebview.api) return;
        saveBtn.disabled = true;
        window.pywebview.api.set_riot_api_key(input.value).then(status => {
            saveBtn.disabled = false;
            if (!status) return;
            if (status.configured || !input.value) input.value = '';
            renderRiotKeyStatus(status);
            if (status.valid) refreshLobby(true);
        }).catch(() => { saveBtn.disabled = false; });
    };

    if (saveBtn) saveBtn.addEventListener('click', handleSaveRiotKey);
    if (input) input.addEventListener('keydown', e => {
        if (e.key === 'Enter') handleSaveRiotKey();
    });
}

function loadRiotKeyStatus() {
    if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.get_riot_api_status) return;
    // Al abrir la app se comprueba la clave de verdad (una petición barata), no solo que esté guardada
    window.pywebview.api.get_riot_api_status(true).then(renderRiotKeyStatus).catch(() => {});
}

function closeKeyPanels() {
    ['riotKeyPanel', 'aiKeyPanel'].forEach(id => {
        const el = document.getElementById(id);
        if (el) el.style.display = 'none';
    });
}

// --- IA (Claude o Gemini): keys, modelo e historial
function renderAiKeyStatus(status) {
    const btn = document.getElementById('aiKeyBtn');
    const text = document.getElementById('aiKeyStatusText');
    if (!btn || !text) return;

    const provider = (status && status.provider) || 'IA';
    btn.classList.remove('rk-ok', 'rk-bad');
    if (!status || !status.configured) {
        btn.innerText = 'IA';
        text.innerText = 'Sin clave: la IA no recomienda picks ni escribe la estrategia. Pega una clave de Claude o de Gemini.';
    } else if (status.valid === false) {
        btn.classList.add('rk-bad');
        btn.innerText = `${provider} ✗`;
        text.innerText = status.message || `La clave de ${provider} fue rechazada. Pega una nueva.`;
    } else {
        if (status.valid) btn.classList.add('rk-ok');
        btn.innerText = `${provider}${status.valid ? ' ✓' : ''}`;
        text.innerText = status.message || `Usando ${status.model_name || status.model || provider}${status.valid ? ': la clave funciona' : ''}.`;
    }
    renderAiKeys(status);
    renderAiModels(status);
}

// Qué keys hay guardadas (nunca se muestran las keys)
function renderAiKeys(status) {
    const el = document.getElementById('aiKeysText');
    if (!el) return;
    const keys = (status && status.keys) || {};
    const mark = saved => (saved ? '✓ guardada' : '— sin clave');
    el.innerText = `Clave de Claude: ${mark(keys.claude)} · Clave de Gemini: ${mark(keys.gemini)}`;
}

// Lista de modelos agrupada por proveedor; los de un proveedor sin clave no se pueden elegir
function renderAiModels(status) {
    const select = document.getElementById('aiModelSelect');
    if (!select) return;
    const models = (status && status.models) || [];
    select.innerHTML = '';
    [['claude', 'Claude (de pago)'], ['gemini', 'Gemini (gratis, con límites)']].forEach(([provider, label]) => {
        const group = document.createElement('optgroup');
        group.label = label;
        models.filter(m => m.provider === provider).forEach(m => {
            const option = document.createElement('option');
            option.value = m.id;
            option.textContent = `${m.name} — ${m.note}${m.available ? '' : ' (falta la clave)'}`;
            option.disabled = !m.available;
            option.selected = !!m.selected;
            group.appendChild(option);
        });
        if (group.children.length) select.appendChild(group);
    });
    select.disabled = !models.some(m => m.available);
}

function pct(wins, games) {
    return games ? `${Math.round((wins * 100) / games)}%` : '-';
}

function renderAiHistory(history) {
    const box = document.getElementById('aiHistory');
    if (!box) return;
    box.innerHTML = '';
    if (!history || history.status !== 'ok') return;

    const lines = [];
    const waiting = n => `${n} ${n === 1 ? 'consulta esperando' : 'consultas esperando'} el resultado de su partida`;
    if (!history.games) {
        lines.push(history.pending
            ? `${waiting(history.pending)} (se completa al terminarla).`
            : 'Todavía no hay partidas con consejos de la IA. Cada consulta se guarda y, al terminar la partida, se le suma si ganaste.');
    } else {
        lines.push(`${history.games} partidas con consejos de la IA: ${history.wins} ganadas (${pct(history.wins, history.games)}).`);
        (history.by_model || []).forEach(m => lines.push(`• ${m.name || m.model}: ${m.wins} de ${m.games} (${pct(m.wins, m.games)})`));
        const picks = history.picks || {};
        const followed = picks.followed || { games: 0, wins: 0 };
        const other = picks.other || { games: 0, wins: 0 };
        if (followed.games || other.games) {
            lines.push(`Picks: jugaste el recomendado en ${followed.games} (${pct(followed.wins, followed.games)} ganadas) `
                + `y otro campeón en ${other.games} (${pct(other.wins, other.games)} ganadas).`);
        }
        if (history.pending) lines.push(`${waiting(history.pending)}.`);
        if (history.games < 20) lines.push('El resultado depende de mucho más que la IA: con menos de 20 partidas estos porcentajes dicen poco.');
    }

    const title = document.createElement('div');
    title.className = 'rk-history-title';
    title.textContent = '📊 Historial de la IA';
    box.appendChild(title);
    lines.forEach(text => {
        const line = document.createElement('div');
        line.textContent = text;
        box.appendChild(line);
    });
}

function loadAiHistory() {
    if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.get_ai_history) return;
    window.pywebview.api.get_ai_history().then(renderAiHistory).catch(() => {});
}

function initAiKey() {
    const btn = document.getElementById('aiKeyBtn');
    const panel = document.getElementById('aiKeyPanel');
    if (!btn || !panel) return;
    bindKeyPanelEscape();

    btn.addEventListener('click', () => openAiKeyPanel(panel.style.display === 'none'));

    const select = document.getElementById('aiModelSelect');
    if (select) {
        select.addEventListener('change', () => {
            if (!window.pywebview || !window.pywebview.api) return;
            select.disabled = true;
            document.getElementById('aiKeyStatusText').innerText = 'Cambiando de modelo...';
            window.pywebview.api.set_ai_model(select.value)
                .then(renderAiKeyStatus)
                .catch(() => { select.disabled = false; });
        });
    }

    const input = document.getElementById('aiKeyInput');
    const saveBtn = document.getElementById('aiKeySaveBtn');
    const handleSaveAiKey = () => {
        if (!window.pywebview || !window.pywebview.api) return;
        saveBtn.disabled = true;
        document.getElementById('aiKeyStatusText').innerText = 'Comprobando la clave...';
        window.pywebview.api.set_ai_api_key(input.value).then(result => {
            if (!result || result.ok === false || result === false) {
                saveBtn.disabled = false;
                document.getElementById('aiKeyStatusText').innerText = (result && result.message)
                    || 'Esa key no parece válida. Revisa que la pegaste completa.';
                return;
            }
            input.value = '';
            return window.pywebview.api.get_ai_status(true).then(status => {
                saveBtn.disabled = false;
                renderAiKeyStatus(status);
                // Si ya hay partida, generar la estrategia con la clave nueva
                const active = document.getElementById('scoutActiveContent');
                if (active && active.style.display && active.style.display !== 'none') loadGamePlan(false);
            });
        }).catch(() => { saveBtn.disabled = false; });
    };

    if (saveBtn) saveBtn.addEventListener('click', handleSaveAiKey);
    if (input) input.addEventListener('keydown', e => {
        if (e.key === 'Enter') handleSaveAiKey();
    });
}

function openAiKeyPanel(open = true) {
    const panel = document.getElementById('aiKeyPanel');
    if (!panel) return;
    closeKeyPanels();
    panel.style.display = open ? 'block' : 'none';
    if (open && window.pywebview && window.pywebview.api) {
        window.pywebview.api.get_ai_status(true).then(renderAiKeyStatus).catch(() => {});
        loadAiHistory();
    }
}

function loadAiKeyStatus() {
    if (!window.pywebview || !window.pywebview.api || !window.pywebview.api.get_ai_status) return;
    window.pywebview.api.get_ai_status(true).then(renderAiKeyStatus).catch(() => {});
}
