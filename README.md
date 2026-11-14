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
- El `config.json` que se copia junto al .exe solo lleva el atajo de teclado: la `riot_api_key` no se incluye.

### Opción 2: Desde el Código Fuente
La primera vez, instalar las dependencias:
```bash
pip install -r requirements.txt
```

Después, hacer **doble clic en `run_app.bat`** o ejecutar:
```bash
python app_gui.py
```

### Configuración opcional (`config.json`, no se versiona)
| Clave | Uso |
|---|---|
| `hotkey` | Atajo global para mostrar/ocultar la app (se cambia desde la propia app). |
| `riot_api_key` | Completa el scouting con la API oficial de Riot. También se puede definir con la variable de entorno `RIOT_API_KEY`. |
| `riot_platform` | Fuerza la plataforma de la Riot API (`la2`, `euw1`, `na1`...). Si no se indica, se detecta sola con la región del cliente de LoL. |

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
   - *Nota:* Para que la app se dibuje por encima del juego, configura LoL en **"Ventana sin bordes" (Borderless)**.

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
