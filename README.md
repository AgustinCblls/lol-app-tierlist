# LoL Companion - Asistente de Escritorio para League of Legends

Aplicación de escritorio estilo **Porofessor / Mobalytics** desarrollada con:
- **Frontend Web**: HTML5, CSS3 Gamer Dark Mode y JavaScript.
- **Ventana Nativa**: Motor Chromium WebView2 (ultraligero, ~40MB RAM).
- **Backend**: Python conectándose a **Lolalytics**, a **Data Dragon** y a la **API Local del Cliente LoL (LCU)**.

---

## Versión 2.2.1

- **Partida → Fases** separa la lectura del equipo de tu acción personal. En la Grieta, cada plan nuevo incluye un pronóstico para Top, Jungla, Mid, ADC y Soporte en cuatro tramos. La columna activa se destaca al recibir el reloj del juego. Verde indica ventaja aliada, amarillo un cruce parejo y rojo ventaja rival. El gráfico compara equipos y cada celda compara el impacto previsto de dos jugadores.
- Los cruces probables se identifican como tales. Si se confirman posiciones distintas, se omiten las previsiones que dejaron de corresponder. Los planes anteriores conservan los datos de su época y muestran las notas del draft cuando coinciden ambos campeones.
- El pronóstico comparte la consulta del plan y aumenta la extensión de la respuesta. Abrir Fases y consultar el archivo sigue sin consumir tokens.

## Versión 2.2.0

- **Build inteligente.** La app verifica los objetos con el catálogo del parche, el modo y el rol. Conserva la misión de soporte, descarta componentes como compras finales y evita duplicar la anticuración. En Build podés ver los atributos, las amenazas relevantes y cuándo conviene adelantar una compra. El total excluye el inicio y la mejora gratuita de misión. En vivo se reconocen las alternativas ya compradas.
- **Partida.** En la Grieta, si faltan participantes, se comprueba la selección final equipo por equipo. Los recuperados llevan la marca «Del draft». Si faltan datos para hacerlo, el plan automático espera. Generar ahora permite continuar con información parcial y consume una consulta.
- **Consejos.** El resumen muestra prioridades de equipo y acciones condicionadas al rival. Los combos locales se habilitan al comprobar las habilidades disponibles. El filtro revisa errores conocidos de equipo, habilidad, fase y mapa. También revisa en memoria la vista del último plan sin reescribir el archivo.
- **Historial y resultado.** Si el perfil guardado corresponde a la cuenta activa y hay al menos tres partidas válidas del rol, la solicitud del plan incluye promedios de hasta 20 partidas. En la última partida, Comparar resultado contrasta el objetivo con el marcador cuando coincide el historial. Los avisos en vivo y la comparación se calculan localmente.
- **Consumo.** Se mantienen las tres etapas automáticas de IA. Claude usa Haiku 5.5 con esfuerzo bajo cuando no hay otra selección guardada. Los nuevos campos del plan pueden variar la cantidad de tokens de cada consulta.

## Versión 2.1.0

- **Partida** muestra el resumen, el consejo del tramo actual y el orden de compra. Podés abrir Fases, Build o Clásica sin consumir tokens. Al salir queda la última partida en modo de solo lectura, con fecha, campeón y rol. Descartarla requiere confirmación.
- **Ajustes** desglosa el consumo mensual por modelo y función, con tokens por consulta. Los registros anteriores mantienen sus totales sin atribuirlos a una función. Los importes se calculan con las tarifas que ingreses.
- **IA** genera una sola versión del plan. La app arma la vista clásica y el titular. Si generaste el plan durante la selección, se reutiliza en la carga cuando coinciden el identificador, el modo, ambos equipos completos, tu campeón, tu rol y el rival de línea.

## Versión 2.0.0

- **Inicio** muestra tus últimas partidas, rango, racha y campeones. Las cifras del parche se comparan con el último parche que abriste, por campeón y rol. La primera lectura establece la referencia.
- En **Builds y runas** elegí una posición o ARAM. Podés combinar los objetos más usados con las runas de mayor porcentaje de victoria, o viceversa. Guardar favorito recuerda una combinación por campeón. El botón de aplicar informa el resultado de cada operación. La página reservada se llama «LoL Companion». También se reconocen las páginas antiguas «IA: campeón» y «Lolalytics - campeón».
- En **Partida** el índice de ventaja resume rango e historial reciente. No mide la probabilidad de ganar. La vista compacta se cierra con Ampliar o Escape.
- **Progreso** permite analizar las últimas 20 partidas incluso con un perfil antiguo guardado. Para comparar los últimos 7 o 30 días con el período anterior, actualizá el perfil con el cliente abierto. Cada lectura incorpora hasta 20 partidas y un registro del rango de Solo/Dúo si cambió. No se reconstruyen LP ni horarios desconocidos. Se omiten remakes. El historial SQLite local se separa por cuenta y conserva hasta 366 días.
- El **entrenador** requiere tres partidas y solo se consulta al pulsar Analizar con IA. Envía estadísticas agregadas por rol, campeón y franja horaria, sin nombres de jugadores ni identificadores de partida. Puede generar un cargo del proveedor.
- En **Ajustes** elegí idioma de objetos y habilidades, atajo y proveedores. Configurá las tarifas de entrada, salida y caché por millón de tokens en USD. El consumo mensual cuenta las respuestas con métricas recibidas desde esta versión. La estimación usa las tarifas que ingreses, no sustituye la factura.
- **Buscar en GitHub** comprueba las versiones públicas de AgustinCblls/lol-app-tierlist. Al publicar una versión usá una etiqueta con el formato v2.0.1 y adjuntá el paquete completo. La descarga e instalación son manuales.
- **Demostración** incluye una selección, un plan de carga, cuatro momentos de partida y un resultado ficticio. No ejecuta acciones del cliente ni consultas de IA. Los servicios habituales de la aplicación continúan activos si hay una partida real.
- Si falla Lolalytics, la tabla y las builds pueden mostrar la última respuesta válida guardada durante siete días. La interfaz indica la antigüedad de esos datos.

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

Se guarda en `%APPDATA%\LoLCompanion\config.json`: se mantiene al recompilar el `.exe` y es la misma tanto si abres la app con `run_app.bat` como con el `.exe`. No se versiona ni se copia al `.exe`. Las claves se ingresan en Ajustes. En Windows se migran al Administrador de credenciales del usuario. El archivo conserva referencias y las preferencias. Si el almacén no está disponible se utiliza DPAPI. Una versión anterior a 2.0 puede requerir volver a ingresar las claves.
| Clave | Uso |
|---|---|
| `hotkey` | Atajo global para mostrar/ocultar la app (se cambia desde la propia app). |
| `riot_api_key` | Con ella, en la pantalla de carga los 10 jugadores salen de la Riot API (Spectator-v5) en una sola petición, en vez de buscarlos uno a uno en el cliente local. Se pega desde la app (botón «Riot API» en Ajustes) o con la variable `RIOT_API_KEY`. Las keys de desarrollo caducan cada 24 h; una «Personal API Key» no. |
| `riot_platform` | Fuerza la plataforma de la Riot API (`la2`, `euw1`, `na1`...). Si no se indica, se detecta sola con la región del cliente de LoL. |
| `gemini_api_key` | Activa la IA con Gemini (key de Google AI Studio). Se pega desde la app (botón «IA» en Ajustes) o con `GEMINI_API_KEY` / `GOOGLE_API_KEY`. |
| `anthropic_api_key` | Activa la IA con Claude (key de console.anthropic.com → API Keys; no hace falta instalar nada). Se pega en el mismo campo de «IA» (la app reconoce las que empiezan por `sk-ant-`) o con `ANTHROPIC_API_KEY`. |
| `ai_provider` | `gemini` o `claude`. Si no se indica, se usa el que tenga key (Claude primero). La app lo ajusta al guardar una key o al elegir modelo. |
| `claude_model` / `gemini_model` | Modelo de cada proveedor. Se eligen en la lista «Modelo» de «IA»: Claude Haiku 5.5 (por defecto), Sonnet 5.5 u Opus 5.5; Gemini 3.5 Flash-Lite (por defecto, el de más cuota gratuita) o 3.8 Flash. Si el de Gemini está saturado o sin cuota se prueba el otro, y si los dos están saturados se reintenta a los 3 s cuando todavía llega a tiempo. Un modelo escrito a mano aquí también aparece en la lista. |
| `claude_effort` / `gemini_thinking` | Opcionales. Claude usa `low` por defecto, sin razonamiento extendido para los picks, el veredicto y el plan en Haiku 5.5. Elegí `medium` o `high` para recuperar el razonamiento adaptativo del veredicto y del plan. Gemini conserva `medium` para el plan y `low` para selección y veredicto. |

### Logs
La app guarda un log rotativo en `%APPDATA%\LoLCompanion\logs\lolcompanion.log`. Si algo falla en el .exe (que no tiene consola), ese archivo indica qué pasó. Las respuestas de Lolalytics y los datos de Data Dragon se cachean en `%APPDATA%\LoLCompanion\cache` y `...\ddragon` (ahí también `kits.json`, las habilidades de cada campeón para la IA). Cada consulta a la IA queda en `%APPDATA%\LoLCompanion\ai_history.json` con su modelo y, cuando termina la partida, el resultado.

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
   - Botón **"Aplicar runas y build"** con 1 clic.
   - Los roles viables de cada campeón se calculan con las tier lists por línea de Lolalytics (no con una lista fija).
   - **⚔️ Counters del campeón:** debajo de la build, los 8 rivales de su línea contra los que más gana y más pierde según el **WR combinado** de los últimos parches (ver abajo; solo matchups con partidas suficientes: al menos 100 y el 0,3% de las de la línea), con el winrate del parche actual al lado (en color si cambió claramente) y lo de cada parche al pasar el ratón. La tabla completa, ordenable por columna, trae el WR combinado, las columnas de Lolalytics del parche actual (WR, WR de todos contra ese rival, Δ1 = WR − WR de todos, Δ2 = Δ1 descontando lo fuerte que es el campeón en general, partidas) y las partidas de todos los parches; incluye los rivales que todavía no tienen datos en el parche nuevo.

   - **📊 Winrates de matchups combinando parches:** al salir un parche, Lolalytics tiene pocas partidas de cada matchup (un 44% con 243 partidas, cuando el parche anterior daba 50,7% con 4.600) y muchos rivales ni aparecen. Por eso, en todo lo que usa matchups (qué pickear, qué banear, el veredicto del draft, los banners de Scouting, los counters de la pestaña de builds y la pestaña Matchups & Counters), el parche actual se combina con los **dos anteriores** (`?patch=16.23` en Lolalytics):
     - Los parches anteriores se llevan al momento actual antes de mezclarlos: se les suma cuánto cambió cada rival (la columna «WR de todos» del parche actual, que sale de todas sus partidas y recoge sus buffs y nerfs) y cuánto cambió el campeón (comparando rival a rival los que aparecen en los dos parches).
     - Después valen como mucho 1.000 partidas (el anterior entero, el de antes a la mitad): al empezar un parche mandan los anteriores y, a medida que el actual junta partidas, pasa a mandar él. Si con 500 partidas o más el parche actual se aparta claramente de lo esperado, se marca «↑ mejor en 16.24» o «↓ peor en 16.24».
     - Cada matchup trae lo de cada parche para compararlos («📊 16.24 50.7% · 16.23 49.5% · 16.22 48.9%»), y la IA de picks recibe lo mismo. Entre 48,5% y 51,5% un matchup se muestra como «parejo», no como «flojo».
     - Las páginas de parches ya cerrados no cambian: se guardan 3 semanas en `%APPDATA%\LoLCompanion\cache\lolalytics_patches.json`. La primera vez que aparece un campeón (o tras un parche nuevo) se descargan 3 páginas en vez de 1 (~2 s); después salen de la caché. La lista de parches sale de Data Dragon.

3. **👥 Scouting de Lobby & Pantalla de Carga:**
   - Detecta Selección de Campeones y Pantalla de Carga / In-Game en tiempo real.
   - **ARAM y ARAM: Mayhem:** se reconocen por el mapa (Abismo de los Lamentos) y la cola, no solo por el nombre del modo (Mayhem no llega como «ARAM»). En ARAM no se deducen carriles ni hay rol de support, y la estrategia, la build de la IA, la build en vivo y las Auto-Runas parten de la build de ARAM de Lolalytics (`/lol/{campeón}/aram/build/`), no de la de la Grieta. En Mayhem la IA sabe que hay aumentos.
   - En **Selección de Campeones** respeta el draft anónimo de SoloQ: los aliados ocultos por Riot aparecen como "Aliado N" y solo se ven los picks rivales.
   - En **Pantalla de Carga / Partida** analiza a los 10 jugadores (los mismos nombres que muestra el juego), en paralelo.
   - **⚖️ Balance de equipos:** índice de ventaja orientativo, veredicto, análisis de composición de daño (AD/AP/Tanque) con alertas, y jugadores clave (MVP Aliado y Mayor Amenaza Rival).
   - Etiquetas positivas de rendimiento (`[!] EN RACHA`, `[+] KDA SOLIDO`, `[+] MAIN ...`). La app no pone etiquetas negativas a otros jugadores.
   - Muestra el enfrentamiento directo de tu carril con winrate (combinando parches, con lo de cada uno), dificultad y consejos tácticos. En la selección, si tu rival ya eligió, los counters recomendados muestran tu winrate contra él.
   - **🧠 Estrategia de Partida con IA (Gemini o Claude):** con los campeones, roles, matchup y composición, más los hechizos de cada jugador, sus campeones más jugados últimamente (y si juega uno fuera de ellos), las rachas de victorias y las habilidades propias y del enfrentamiento directo, más las definitivas del resto del equipo y los rivales disponibles en Data Dragon, la IA escribe un plan para tu partida: ruta de jungla o fase de línea, duelo con tu rival, condición de victoria y alertas. Se genera sola una vez, en la pantalla de carga, cuando el draft ya terminó (durante la selección de campeones solo si pulsas «Generar ahora», para no gastar cuota en drafts a medias). Si hay posiciones de rivales deducidas espera hasta ~90 s a que el juego confirme las reales; si luego cambian, avisa y regeneras con el botón. Así cada partida gasta como mucho tres consultas automáticas: el pick (en tu turno), el veredicto del draft y la estrategia. Cada estrategia es una llamada a la API del proveedor (puede tener coste) y se reutiliza mientras la composición no cambie.
   - **Vistas del plan**. Resumen destaca el tramo actual según el reloj local del juego. Fases muestra los cuatro tramos y la curva de fuerza. Build detalla las compras y Clásica organiza el plan por categorías.
   - **🛡️ Build contra este equipo:** sale de la misma consulta de la estrategia (sin cuota extra). La IA parte de la build más jugada en Lolalytics y de la lista de objetos que construye tu campeón en tu rol (con su popularidad y winrate) y la adapta al rival: objetos de inicio (sin pasar de 500 de oro), la build completa de 6 huecos en orden de compra (las botas en su lugar) con un motivo para cada objeto, prioridad de habilidades, de 3 a 6 situacionales que dicen a qué objeto de la build reemplazan («🔁 en lugar de…») y debajo otras opciones habituales de Lolalytics con su % de compra y de victorias, todo con su precio. El prompt dice el tipo de daño de cada rival y el catálogo marca qué objetos dan armadura, resistencia mágica o anticuración, y solo trae objetos que encajan con tu campeón.
     - **Controles que no dependen de la IA:** cada objeto se comprueba contra Data Dragon y se descartan los que no encajan con tu campeón (crítico o daño de tirador en un tanque o un AP, poder de habilidad en un AD, objetos de support fuera de support; los que tu campeón construye según Lolalytics siempre valen), una segunda anticuración entre los situacionales (no se acumula; solo vale como reemplazo de la que ya hay) y un segundo objeto de support. Contra un rival casi todo AD o AP, las botas de la resistencia equivocada se cambian por las correctas («🔧 corregido») y los objetos que solo dan la resistencia que casi no sirve llevan un aviso. Si el inicio, las botas, las habilidades o algún hueco de la build no son válidos, se completan con lo más jugado en Lolalytics (marcado así).
     - Lo que la IA cambió frente a la build habitual se marca en cada objeto («🔁 en vez de…», «⬆️ antes» o «⬇️ más tarde de lo habitual», «✨ fuera de lo habitual»), y el inicio y las habilidades habituales se muestran cuando son distintos. «Guardar en la tienda» añade el inicio, el orden de compra, los situacionales y las otras opciones a la tienda del juego (tecla P).
   - **🔴 Build en vivo (sin IA):** durante la partida, cada pocos segundos (y al volver a la app con el atajo) lee la API local del juego —tu oro y los objetos y el KDA de todos, lo mismo que ves con Tab— y muestra la próxima compra del orden de la build: el objeto entero si te alcanza (contando los componentes que ya tienes) o sus componentes más caros que puedas pagar ya, y qué objetos del orden ya tienes (las mejoras del objeto de support se marcan como de misión). Avisa cuando conviene adelantar un situacional: un rival fed (defensa contra su tipo de daño), mucha curación rival (anticuración) o un equipo rival cargado de daño AP o AD. Sigue la build de la IA de esa partida o, si no la hay, la más jugada en Lolalytics.
   - **⚖️ Veredicto del draft:** cuando los 10 campeones están fijados, compara línea por línea (winrate del matchup en Lolalytics, con las posiciones rivales deducidas marcadas con «?»), la composición de los dos equipos (daño AD/AP, frontline) y da una nota global. Es local; la IA lo explica con una sola consulta automática por selección (sinergias, condición de victoria, peligros) y ese resumen se pasa a la estrategia de la pantalla de carga. Si el draft es muy desfavorable lo avisa, pero la decisión de dodgear es tuya.
   - **🚫 Qué banear:** durante tu baneo, sugerencias locales (sin IA) en tres bloques: para tu línea (fuertes en tu línea y los que más les ganan a tus mains), los más baneados del parche y los de winrate absurdo en cualquier línea (2+ puntos sobre la media con al menos 1% de pick). Nunca sugiere lo que está mirando un aliado.
   - **🎯 Qué pickear:** arriba, la recomendación final (la de la IA en tu turno o, mientras tanto, la mejor según los datos) con el botón «👀 Mostrar a mi equipo», que marca el campeón en la selección sin fijarlo. Debajo, tres columnas con 5 candidatos cada una (y «Ver más» hasta 10):
     - **Mejores picks (meta + matchup)** y **Tu pool**, puntuados sobre todo contra **tu rival de línea**: se deduce por pickrate entre los rivales ya elegidos y se usan sus datos en tu línea.
     - **⚔️ Counters de tu rival** si ya eligió, o **🛡️ Seguros a ciegas** si aún no: los picks con menos counters duros entre los rivales habituales que el enemigo todavía puede elegir.
     - Cada candidato muestra el desglose de su puntuación (Meta, vs rival, A ciegas, Equipo, Tú). Los picks de nicho (menos de 1% de pick) cuentan menos porque su winrate es de especialistas, y tu maestría cuenta menos con un campeón fuera de su rol habitual.
     - Los datos de Lolalytics se descargan en segundo plano, así que la tarjeta no se bloquea; la consulta automática a la IA espera a tener los de tu rival de línea.
     - Una respuesta lenta de Claude ya no dispara otra consulta en paralelo. Si falla, podés reintentar desde la tarjeta.
   - **Tu historial en los picks:** la lista de tu pool usa tu winrate real reciente con cada campeón (últimas ~60 partidas de la Grieta, desde el historial del cliente), no solo la maestría.
   - **🔮 Runas de la IA:** en la consulta del veredicto del draft la IA ajusta la página de Lolalytics al equipo rival. La página se valida contra Data Dragon (árboles, filas y piedra angular) y se aplica con «Aplicar runas», o sola si tienes «Auto-runas» activado. Los fragmentos se mantienen los de Lolalytics.
   - **📊 Historial de la IA (panel «IA»):** cada consejo (picks, veredicto y estrategia) se guarda con el modelo que lo dio y, al terminar la partida, se le suma el resultado desde el historial del cliente (los remakes no cuentan). El panel muestra cuántas partidas ganaste con consejos de la IA, por modelo, y si te fue mejor jugando el pick recomendado o otro. Con pocas partidas esos porcentajes dicen poco: el resultado depende de mucho más que la IA.
   - **Cómo responde la IA:** en las tres consultas el modelo escribe primero el análisis y al final la conclusión (la recomendación de pick, el veredicto o el resumen de la estrategia), que así sale de lo que analizó. Todo lo que devuelve se comprueba contra los datos: solo campeones de las listas, objetos y runas que existen en el parche.

4. **🥊 Análisis de Matchups & Counters:**
   - Comparador 1v1 directo entre cualquier pareja de campeones con winrate relativo (combinando parches, con lo de cada uno), dificultad y objetos counter.
   - Explorador de Counters: los 5 peores enfrentamientos y las 5 presas fáciles de cualquier campeón, por winrate combinando parches y con lo de cada parche debajo de cada rival.

5. **👤 Mi Perfil & Historial de Partidas (Estilo OP.GG):**
   - **Rangos Actuales:** Ranked Solo/Duo y Ranked Flex con LP, winrate y victorias/derrotas.
   - **Campeones Más Jugados:** KDA, CS promedio, winrate y partidas.
   - **Resumen Reciente:** donut de winrate, ratio KDA global, participación en asesinatos y roles preferidos.
   - **Historial de Partidas:** tus últimas 20 partidas con KDA, CS/min, objetos, hechizos y los 10 jugadores.
   - **Filtros rápidos:** Todas, SoloQ, Flex, Normal o ARAM.

6. **🖥️ Superponer App sobre el Juego (Atajo Global `Ctrl + Shift + X`):**
   - Presiona **`Ctrl + Shift + X`** (o la combinación que elijas: `Alt + X`, `F6`, `F9`, etc.) para traer la app al frente sobre League of Legends; vuelve a presionarla para minimizarla.
   - La app no queda "siempre encima": si cambias a otra ventana, se comporta como una ventana normal.
   - El atajo se registra en todo Windows: mientras la app está abierta, esa combinación deja de funcionar en otros programas (si se había guardado `Ctrl + X`, la aplicación lo cambia por `Ctrl + Shift + X` para conservar Cortar).
   - Funciona también con la partida en primer plano: el atajo se detecta con un hook de teclado (la misma técnica que usan Discord u OBS), porque el juego bloquea los atajos normales de Windows.
   - *Nota:* Para que la app se dibuje por encima del juego, configura LoL en **"Ventana sin bordes" (Borderless)**. En pantalla completa exclusiva, Windows minimiza el juego al traer otra ventana.

7. **⚡ Auto-Runas & Objetos en la Tienda del Juego:**
   - Al fijar campeón, aplica runas e inyecta los Item Sets de Lolalytics en la tienda de LoL (tecla `P`).
   - Los objetos se validan contra Data Dragon: los que Riot retira en un parche no aparecen en la tienda.

---

## 🧱 Estructura del Proyecto

| Archivo | Contenido |
|---|---|
| `companion.py` y `progress.py` | Preferencias, progreso, consumo, traducciones y actualizaciones. |
| `build_install.py` | Aplicación de runas y objetos con resultados independientes. |
| `windows_vault.py` | Integración con el Administrador de credenciales de Windows. |
| `plan_prompts.py` | Instrucciones y esquemas de salida de IA. |
| `app_gui.py` | Ventana, API expuesta a JavaScript, auto-runas y vigilancia del cliente. |
| `lcu_connector.py` | Conexión al cliente de LoL (lockfile / proceso), WebSocket de eventos, runas e Item Sets. |
| `lolalytics.py` | Lectura de tier lists, builds, matchups y counters de Lolalytics (con caché). |
| `scout.py` | Scouting de selección de campeones y partida. |
| `player_profile.py` / `team_balance.py` | Cálculos puros del perfil de jugador y del balance de equipos. |
| `riot_api.py` | Cliente de la Riot API con límite de peticiones. |
| `match_advice.py` y `build_advice.py` | Revisión de equipos, acciones, recomendaciones de compra y comparación de resultados. |
| `game_plan.py` | Consultas a la IA (Gemini o Claude): picks, veredicto del draft y estrategia; selector de modelo. |
| `ai_history.py` | Historial de la IA: cada consejo con su modelo y el resultado de la partida. |
| `live_build.py` | Build en vivo durante la partida: próxima compra y avisos (sin IA). |
| `pick_advisor.py` / `draft_verdict.py` | Asesor de picks y baneos, y veredicto del draft. |
| `matchup_patches.py` | Winrates de matchups combinando el parche actual con los anteriores (cálculo puro). |
| `ddragon.py` | Datos estáticos del juego (campeones, runas, hechizos, objetos). |
| `profile_service.py` / `postgame_service.py` | Pestaña de perfil y autopsia post-partida. |
| `hotkey_manager.py`, `config.py`, `cache.py`, `roles.py`, `app_logging.py` | Utilidades. |
| `gui/` | `index.html`, `css/` y `js/` separados por pestaña. |
| `tests/` | Tests con `pytest`. |

### Tests
Las pruebas de interfaz requieren Chrome o Edge. Usan perfiles temporales sin datos reales ni conexión a la red desde la página.
```bash
python -m pytest
```

---

## ⚖️ Aviso

LoL Companion no está respaldado por Riot Games. Lolalytics no ofrece una API pública: la app lee sus páginas web, así que revisa sus términos de uso antes de distribuirla. Para publicar la app con una clave de producción de la Riot API, revisa las [políticas para desarrolladores de Riot](https://developer.riotgames.com/policies/general).
