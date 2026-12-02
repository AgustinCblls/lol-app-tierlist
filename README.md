# LoL Companion - Asistente de Escritorio para League of Legends

Aplicación de escritorio estilo **Porofessor / Mobalytics** desarrollada con:
- **Frontend Web**: HTML5, CSS3 Gamer Dark Mode y JavaScript.
- **Ventana Nativa**: Motor Chromium WebView2 (ultraligero, ~40MB RAM).
- **Backend**: Python conectándose a **Lolalytics**, a **Data Dragon** y a la **API Local del Cliente LoL (LCU)**.

---

## 🚀 Cómo Iniciar la Aplicación

### Opción 1: Ejecutable Compilado (.exe)
- Compila con doble clic en `build_exe.bat`. El ejecutable queda en `dist\LoLCompanion\LoLCompanion.exe`.
- Puedes crearle un acceso directo en tu escritorio haciendo clic derecho en `LoLCompanion.exe` -> **"Enviar a" -> "Escritorio (crear acceso directo)"**.

### Opción 2: Desde el Código Fuente
La primera vez, instalar las dependencias:
```bash
pip install -r requirements.txt
```

Después, hacer **doble clic en `run_app.bat`** o ejecutar:
```bash
python app_gui.py
```

### Configuración opcional (`config.json`)

Se guarda en `%APPDATA%\LoLCompanion\config.json`: se mantiene al recompilar el `.exe` y es la misma tanto si abres la app con `run_app.bat` como con el `.exe`. No se versiona ni se copia al `.exe`. Las keys se pegan desde la app (botones «🧠 IA» y «🔑 Riot API» en Scouting).
| Clave | Uso |
|---|---|
| `hotkey` | Atajo global para mostrar/ocultar la app (se cambia desde la propia app). |
| `riot_api_key` | Con ella, en la pantalla de carga los 10 jugadores salen de la Riot API (Spectator-v5) en una sola petición, en vez de buscarlos uno a uno en el cliente local. Se pega desde la app (botón «🔑 Riot API» en Scouting) o con la variable `RIOT_API_KEY`. Las keys de desarrollo caducan cada 24 h; una «Personal API Key» no. |
| `riot_platform` | Fuerza la plataforma de la Riot API (`la2`, `euw1`, `na1`...). Si no se indica, se detecta sola con la región del cliente de LoL. |
| `gemini_api_key` | Activa la estrategia de partida con Gemini (key de Google AI Studio). Se puede pegar desde la propia app (pestaña Scouting) o definir con `GEMINI_API_KEY` / `GOOGLE_API_KEY`. |
| `anthropic_api_key` | Activa la estrategia de partida con Claude. También desde la app o con `ANTHROPIC_API_KEY`. |
| `ai_provider` | `gemini` o `claude`. Si no se indica, se usa el que tenga key (Claude primero). La app lo ajusta al guardar una key. |
| `gemini_model` | Opcional: modelo de Gemini (`gemini-3.5-flash-lite` por defecto: es el de más cuota gratuita). |
| `claude_model` / `claude_effort` | Opcionales: modelo (`claude-opus-5-5` por defecto) y esfuerzo (`low` por defecto, para que responda rápido en la selección de campeones). |

### Logs
La app guarda un log rotativo en `%APPDATA%\LoLCompanion\logs\lolcompanion.log`. Si algo falla en el .exe (que no tiene consola), ese archivo indica qué pasó. Las respuestas de Lolalytics y los datos de Data Dragon se cachean en `%APPDATA%\LoLCompanion\cache` y `...\ddragon`.

---

## 🌟 Funcionalidades en la Interfaz

1. **🏆 Meta & Tier List (Lolalytics):**
   - Filtros por rol: General, Top, Jungle, Mid, ADC, Support.
   - Tabla con Avatares, Tiers (S+, S, A), Winrates y Delta normalizado.
   - Al hacer clic en cualquier campeón, se abre automáticamente su build.
   - Si Lolalytics no responde o cambia el formato de su web, la app lo indica en vez de mostrar una lista vacía.

2. **⚡ Builds & Runas:**
   - Buscador de campeón con acceso rápido.
   - Árbol visual de runas: Rama Principal, Rama Secundaria y Shards de estadísticas.
   - Objetos recomendados (Iniciales y Core Build) y orden de habilidades (Q > W > E).
   - Botón **"Inyectar Runas al Cliente de LoL"** con 1 clic.
   - Los roles viables de cada campeón se calculan con las tier lists por línea de Lolalytics (no con una lista fija).

3. **👥 Scouting de Lobby & Pantalla de Carga:**
   - Detecta Selección de Campeones y Pantalla de Carga / In-Game en tiempo real.
   - En **Selección de Campeones** respeta el draft anónimo de SoloQ: los aliados ocultos por Riot aparecen como "Aliado N" y solo se ven los picks rivales.
   - En **Pantalla de Carga / Partida** analiza a los 10 jugadores (los mismos nombres que muestra el juego), en paralelo.
   - **⚖️ Balance de Equipos & Probabilidad de Victoria:** barra de probabilidad dual, veredicto, análisis de composición de daño (AD/AP/Tanque) con alertas, y jugadores clave (MVP Aliado y Mayor Amenaza Rival).
   - Etiquetas positivas de rendimiento (`[!] EN RACHA`, `[+] KDA SOLIDO`, `[+] MAIN ...`). La app no pone etiquetas negativas a otros jugadores.
   - Muestra el enfrentamiento directo de tu carril con winrate, dificultad y consejos tácticos.
   - **🧠 Estrategia de Partida con IA (Gemini o Claude):** con los campeones, roles, matchup y composición, la IA escribe un plan para tu partida: ruta de jungla o fase de línea, duelo con tu rival, condición de victoria y alertas. Se genera sola una vez, en la pantalla de carga, cuando el draft ya terminó (durante la selección de campeones solo si pulsas «Generar ahora», para no gastar cuota en drafts a medias). Si hay posiciones de rivales deducidas espera hasta ~90 s a que el juego confirme las reales; si luego cambian, avisa y regeneras con el botón. Así cada partida gasta como mucho tres consultas automáticas: el pick (en tu turno), el veredicto del draft y la estrategia. Cada estrategia es una llamada a la API del proveedor (puede tener coste) y se reutiliza mientras la composición no cambie.
   - **Vista nueva / clásica:** la estrategia se muestra como resumen de 3 líneas (Haz / Evita / Objetivo), línea de tiempo por fases (0–3, 3–14, 14–25 y 25+ min, con quién es más fuerte en cada una) y curva de fuerza de los dos equipos. El selector «Nueva / Clásica» de la tarjeta vuelve a los puntos por categorías de antes (sale de la misma consulta a la IA). La versión anterior completa de la app está en el tag de git `version-clasica` y compilada en `dist_backups\LoLCompanion-clasica\`.
   - **🛡️ Build contra este equipo:** sale de la misma consulta de la estrategia (sin cuota extra). La IA parte de la build más jugada en Lolalytics y la adapta al rival: objetos de inicio (sin pasar de 500 de oro), orden de compra con las botas en su lugar y un motivo para cada objeto, prioridad de habilidades y situacionales, todo con su precio. Cada objeto se comprueba contra Data Dragon; si el inicio, las botas o las habilidades no son válidos se usan los de Lolalytics (marcados así). Lo que la IA cambió frente a la build habitual se marca en cada objeto («🔁 en vez de…», «⬆️ antes» o «⬇️ más tarde de lo habitual», «✨ fuera de lo habitual»), y el inicio y las habilidades habituales se muestran cuando son distintos. «Inyectar en la tienda» añade el inicio, el orden de compra y los situacionales a la tienda del juego (tecla P).
   - **🔴 Build en vivo (sin IA):** durante la partida, cada pocos segundos (y al volver a la app con el atajo) lee la API local del juego —tu oro y los objetos y el KDA de todos, lo mismo que ves con Tab— y muestra la próxima compra del orden de la build: el objeto entero si te alcanza (contando los componentes que ya tienes) o sus componentes más caros que puedas pagar ya, y qué objetos del orden ya tienes (las mejoras del objeto de support se marcan como de misión). Avisa cuando conviene adelantar un situacional: un rival fed (defensa contra su tipo de daño), mucha curación rival (anticuración) o un equipo rival cargado de daño AP o AD. Sigue la build de la IA de esa partida o, si no la hay, la más jugada en Lolalytics.
   - **⚖️ Veredicto del draft:** cuando los 10 campeones están fijados, compara línea por línea (winrate del matchup en Lolalytics, con las posiciones rivales deducidas marcadas con «?»), la composición de los dos equipos (daño AD/AP, frontline) y da una nota global. Es local; la IA lo explica con una sola consulta automática por selección (sinergias, condición de victoria, peligros) y ese resumen se pasa a la estrategia de la pantalla de carga. Si el draft es muy desfavorable lo avisa, pero la decisión de dodgear es tuya.
   - **🚫 Qué banear:** durante tu baneo, sugerencias locales (sin IA) en tres bloques: para tu línea (fuertes en tu línea y los que más les ganan a tus mains), los más baneados del parche y los de winrate absurdo en cualquier línea (2+ puntos sobre la media con al menos 1% de pick). Nunca sugiere lo que está mirando un aliado.
   - **🎯 Qué pickear:** arriba, la recomendación final (la de la IA en tu turno o, mientras tanto, la mejor según los datos) con el botón «👀 Mostrar a mi equipo», que marca el campeón en la selección sin fijarlo. Debajo, tres columnas con 5 candidatos cada una (y «Ver más» hasta 10):
     - **Mejores picks (meta + matchup)** y **Tu pool**, puntuados sobre todo contra **tu rival de línea**: se deduce por pickrate entre los rivales ya elegidos y se usan sus datos en tu línea.
     - **⚔️ Counters de tu rival** si ya eligió, o **🛡️ Seguros a ciegas** si aún no: los picks con menos counters duros entre los rivales habituales que el enemigo todavía puede elegir.
     - Cada candidato muestra el desglose de su puntuación (Meta, vs rival, A ciegas, Equipo, Tú). Los picks de nicho (menos de 1% de pick) cuentan menos porque su winrate es de especialistas, y tu maestría cuenta menos con un campeón fuera de su rol habitual.
     - Los datos de Lolalytics se descargan en segundo plano, así que la tarjeta no se bloquea; la consulta automática a la IA espera a tener los de tu rival de línea.
   - **Tu historial en los picks:** la lista de tu pool usa tu winrate real reciente con cada campeón (últimas ~60 partidas de la Grieta, desde el historial del cliente), no solo la maestría.
   - **🔮 Runas de la IA:** en la consulta del veredicto del draft la IA ajusta la página de Lolalytics al equipo rival. La página se valida contra Data Dragon (árboles, filas y piedra angular) y se aplica con «Aplicar runas», o sola si tienes «Auto-runas» activado. Los fragmentos se mantienen los de Lolalytics.

4. **🥊 Análisis de Matchups & Counters:**
   - Comparador 1v1 directo entre cualquier pareja de campeones con winrate relativo, dificultad y objetos counter.
   - Explorador de Counters: los 5 peores enfrentamientos y las 5 presas fáciles de cualquier campeón.

5. **👤 Mi Perfil & Historial de Partidas (Estilo OP.GG):**
   - **Rangos Actuales:** Ranked Solo/Duo y Ranked Flex con LP, winrate y victorias/derrotas.
   - **Campeones Más Jugados:** KDA, CS promedio, winrate y partidas.
   - **Resumen Reciente:** donut de winrate, ratio KDA global, participación en asesinatos y roles preferidos.
   - **Historial de Partidas:** tus últimas 20 partidas con KDA, CS/min, objetos, hechizos y los 10 jugadores.
   - **Filtros rápidos:** Todas, SoloQ, Flex, Normal o ARAM.

6. **🖥️ Superponer App sobre el Juego (Atajo Global `Ctrl + Shift + X`):**
   - Presiona **`Ctrl + Shift + X`** (o la combinación que elijas: `Alt + X`, `F6`, `F9`, etc.) para traer la app al frente sobre League of Legends; vuelve a presionarla para minimizarla.
   - La app no queda "siempre encima": si cambias a otra ventana, se comporta como una ventana normal.
   - El atajo se registra en todo Windows: mientras la app está abierta, esa combinación deja de funcionar en otros programas (por eso no se recomienda `Ctrl + X`, que es "Cortar").
   - Funciona también con la partida en primer plano: el atajo se detecta con un hook de teclado (la misma técnica que usan Discord u OBS), porque el juego bloquea los atajos normales de Windows.
   - *Nota:* Para que la app se dibuje por encima del juego, configura LoL en **"Ventana sin bordes" (Borderless)**. En pantalla completa exclusiva, Windows minimiza el juego al traer otra ventana.

7. **⚡ Auto-Runas & Objetos en la Tienda del Juego:**
   - Al fijar campeón, aplica runas e inyecta los Item Sets de Lolalytics en la tienda de LoL (tecla `P`).
   - Los objetos se validan contra Data Dragon: los que Riot retira en un parche no aparecen en la tienda.

---

## 🧱 Estructura del Proyecto

| Archivo | Contenido |
|---|---|
| `app_gui.py` | Ventana, API expuesta a JavaScript, auto-runas y vigilancia del cliente. |
| `lcu_connector.py` | Conexión al cliente de LoL (lockfile / proceso), WebSocket de eventos, runas e Item Sets. |
| `lolalytics.py` | Lectura de tier lists, builds, matchups y counters de Lolalytics (con caché). |
| `scout.py` | Scouting de selección de campeones y partida. |
| `player_profile.py` / `team_balance.py` | Cálculos puros del perfil de jugador y del balance de equipos. |
| `riot_api.py` | Cliente de la Riot API con límite de peticiones. |
| `game_plan.py` | Estrategia de partida generada con la API de Gemini o de Claude. |
| `live_build.py` | Build en vivo durante la partida: próxima compra y avisos (sin IA). |
| `pick_advisor.py` / `draft_verdict.py` | Asesor de picks y baneos, y veredicto del draft. |
| `ddragon.py` | Datos estáticos del juego (campeones, runas, hechizos, objetos). |
| `profile_service.py` / `postgame_service.py` | Pestaña de perfil y autopsia post-partida. |
| `hotkey_manager.py`, `config.py`, `cache.py`, `roles.py`, `app_logging.py` | Utilidades. |
| `gui/` | `index.html`, `css/` y `js/` separados por pestaña. |
| `tests/` | Tests con `pytest`. |

### Tests
```bash
python -m pytest
```

---

## ⚖️ Aviso

LoL Companion no está respaldado por Riot Games. Lolalytics no ofrece una API pública: la app lee sus páginas web, así que revisa sus términos de uso antes de distribuirla. Para publicar la app con una clave de producción de la Riot API, revisa las [políticas para desarrolladores de Riot](https://developer.riotgames.com/policies/general).
