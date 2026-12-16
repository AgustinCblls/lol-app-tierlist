// Las curvas se leen de izquierda a derecha, con los registros más recientes al final.
let reportId = 0;
function curve(title, rows, key, suffix='') {
    const samples = rows.filter(r=>Number.isFinite(r[key]));
    const values = samples.map(r=>r[key]);
    if (!values.length) return `<div class="plot"><small>${title}</small><p>Sin registros</p></div>`;
    const min = Math.min(...values), max = Math.max(...values);
    const xy = values.map((v,i)=>[8 + 284*i/Math.max(1,values.length-1),max===min ? 38 : 66-55*(v-min)/(max-min)]);
    const date = r => r.minute ? r.minute + " min" : !r.at && !r.played_at ? 'Partida ' + (samples.indexOf(r)+1) : new Date((r.at || r.played_at)*1000).toLocaleDateString('es-AR',{day:'numeric',month:'short'});
    const label = (r,v) => (r.tier ? r.tier+' '+r.division+' · ' : '') + v + suffix;
    return `<div class="plot"><small>${title}</small><strong>${escapeHtml(label(samples.at(-1),values.at(-1)))}</strong>
      <svg viewBox="0 0 300 76" role="img" aria-label="${title}"><path stroke="#324453" d="M8 12H292 M8 38H292 M8 66H292"/>
      <polyline points="${xy.map(p=>p.join(',')).join(' ')}" stroke="currentColor" fill="none" stroke-width="2.4"/>
      ${xy.map(([x,y],i)=>`<circle cx="${x}" cy="${y}" r="3" fill="currentColor"><title>${escapeHtml(date(samples[i])+' · '+label(samples[i],values[i]))}</title></circle>`).join('')}</svg>
      <small>${date(samples[0])} · ${values.length} registros · ${date(samples.at(-1))}</small></div>`;
}
function breakdown(title, values) {
    return `<div class="panel"><h2>${title}</h2><div class="breakdown">${!values.length ? "<p>Sin horarios guardados. Actualizá el perfil con el cliente abierto.</p>" : ""}${values.map(v=>`<div class="row">
        <span>${escapeHtml(roleName(v.label))}</span><small>${v.games} P</small><strong>${v.wr}%</strong></div>`).join('')}</div></div>`;
}
async function renderProgress() {
    const root=byId('progressContent'), days=Number(byId('range').value), id=++reportId;
    root.innerHTML='<p>Consultando el historial local…</p>';
    try {
        const r=await api().get_progress(days);
        if (id!==reportId) return;
        if (!r.current.games && !r.ranks.length) {
            root.innerHTML=`<div class="panel empty-progress">${icon('chart')}<h2>Sin partidas registradas en este período</h2><p>Abrí el cliente y actualizá tu perfil. Se registran hasta 20 partidas por lectura y tu rango actual de Solo/Dúo.</p>
              <button class="desk-btn primary" data-go="profile">Ir a mi perfil</button> <button class="desk-btn" data-go="demo">Ver una demostración</button></div>`;
            return;
        }
        const metrics=[['games','Partidas',''],['wr','Victorias','%'],['kda','KDA medio',''],['cs','CS/min',''],['kp','Participación','%']];
        const format=(v,s)=>v==null?'—':v+s;
        root.innerHTML=`<p>${escapeHtml(desktop.profile?.summoner?.name || 'Perfil local')} · ${days ? 'Comparación con los ' + days + ' días anteriores.' : 'Últimas partidas del perfil, de la más antigua a la más reciente.'} Solo se incluyen partidas registradas, sin remakes.</p>
          <div class="metrics">${metrics.map(([k,label,s])=>`<div><small>${label}</small><strong>${format(r.current[k],s)}</strong>
            ${days ? '<small>Antes · '+format(r.previous[k],s)+'</small>' : ''}</div>`).join('')}</div>
          <div class="panel coach"><div class="desk-head"><h2>Entrenador personal</h2><button class="desk-btn primary" id="coach" ${r.current.games<3?'disabled':''}>Analizar con IA</button></div>
            <p id="coachInfo">${r.current.games<3?'Necesitás tres partidas en el período.':localTip(r.games.at(-1))}</p>
            <small>Se envían estadísticas agrupadas al proveedor configurado. Cada consulta puede tener costo.</small></div>
          <div class="panel"><h2>Evolución</h2><div class="plots">${curve('LP por división · Solo/Dúo',r.ranks,'lp',' LP')}${curve('KDA',r.games,'kda_ratio')}${curve('CS/min',r.games,'cs_per_min')}${curve('Participación',r.games,'kill_participation','%')}</div><p>LP por lectura del perfil. El eje de LP vuelve a empezar al cambiar de división. Las otras curvas muestran partidas en orden cronológico.</p></div>
          <div class="three">${breakdown('Por campeón',r.champions)}${breakdown('Por rol o modo',r.roles)}${breakdown('Por hora local',r.hours)}</div>`;
        byId('coach').onclick = async e=>{
            const btn=e.currentTarget, info=byId('coachInfo');
            btn.disabled=true; info.textContent='Analizando tendencias…';
            try {
                const c=await api().get_coaching(days);
                info.innerHTML=c.error?escapeHtml(c.error):['pattern','practice','goal'].map((k,i)=>`<strong>${['Patrón','Ejercicio','Meta'][i]}</strong> · ${escapeHtml(c[k])}`).join('<br>')+'<br>'+escapeHtml(c.model);
            } catch { info.textContent='No se pudo completar el análisis.'; }
            finally { btn.disabled=false; }
        };
    } catch {root.textContent='No se pudo leer el progreso local.';}
}
async function showUsage() {
    const el=byId('usage');
    el.textContent='Consultando consumo…';
    try {
        const {rows,rates,models}=await api().get_usage();
        const names=[...new Set([...rows.map(r=>r.model),...models.map(m=>m.id)])];
        const labels={plan:'Plan de partida',picks:'Selección',draft:'Veredicto y runas',coach:'Entrenamiento',legacy:'Anterior al desglose'};
        const count=n=>Number(n).toLocaleString('es-AR');
        const detail=r=>(r.tasks||[]).map(t=>{
            const total=t.tokens.reduce((a,b)=>a+b,0);
            return `<div class="usage-task"><strong>${labels[t.task]||'Otros'}</strong>
                <span>${count(t.calls)} consultas</span><span>${count(total)} tokens</span>
                <span>${count(Math.round(total/t.calls))} por consulta</span>
                <b>${t.cost==null?'—':'USD '+t.cost.toFixed(4)}</b></div>`;
        }).join('');
        el.innerHTML=`<p>Entrada / salida / lectura de caché / escritura de caché. El costo usa tus tarifas actuales.</p>
        ${rows.length ? rows.map(r=>`<div class="row usage-row"><strong>${escapeHtml(r.model)}</strong><span>${r.calls} consultas</span><span>${r.tokens.map(count).join(' / ')}</span><b>${r.cost==null?'Sin tarifa':'USD '+r.cost.toFixed(4)}</b></div>${detail(r)}`).join('') : '<p>Todavía no hay respuestas con consumo registrado este mes.</p>'}
        <details><summary>Editar precios por millón de tokens</summary><form id="rates" class="row">
          <select id="rateModel" aria-label="Modelo">${names.map(n=>`<option>${escapeHtml(n)}</option>`).join('')}</select>
          ${['Entrada','Salida','Lectura','Escritura'].map(k=>`<label>${k}<input type="number" required step="any" min="0" max="99999"></label>`).join('')}
          <button class="desk-btn">Guardar</button></form><small>Usá cero en las categorías gratuitas. El proveedor puede aplicar descuentos o cargos adicionales.</small></details>`;
        const fields=el.querySelectorAll('input'), select=byId('rateModel');
        select.onchange=()=>fields.forEach((f,i)=>f.value=rates[select.value]?.[i]??'');
        select.onchange();
        byId('rates').onsubmit=async e=>{
            e.preventDefault();
            if (await api().save_rates(select.value, Array.from(fields,f=>Number(f.value)))) {
                showToast('Tarifas guardadas.','ok'); showUsage();
            } else showToast('Revisá las tarifas.', 'error');
        };
    } catch { el.textContent='No se pudo consultar el consumo.'; }
}

const demo = {step:0, champ:'Ekko', minute:12};
const demoPlans = {
    Ekko:['Usá la Q para limpiar la oleada y buscá intercambios cortos.','Evitá entrar si Ahri conserva el encanto.','Empujá antes de rotar con tu jungla.','Perdición del liche'],
    Lux:['Buscá daño desde el borde de tu E.','Guardá distancia cuando Ahri tenga disponible su definitiva.','Controlá los accesos al río con tu equipo.','Compañera de Luden'],
    Orianna:['Mové la esfera para presionar los últimos golpes.','No te adelantes sin visión de los laterales.','Coordiná la definitiva con la entrada de Malphite.','Bastón del arcángel']
};
function renderDemo() {
    const steps=['Selección','Carga','Partida','Resultado'], root=byId('demoContent');
    const {step,champ,minute}=demo;
    const [play,avoid,goal,item]=demoPlans[champ];
    const team=(label,names)=>`<div class="panel"><h2>${label}</h2>${names.map((n,i)=>`<div class="champ-row">${face(n)}<strong>${n}</strong><small class="end">${['Top','Jungla','Mid','ADC','Soporte'][i]}</small></div>`).join('')}</div>`;
    const stats=[[3,'0 / 0 / 0',18,370],[12,'2 / 1 / 3',85,1120],[24,'5 / 3 / 6',169,1850],[34,'8 / 4 / 11',230,2570]];
    const [t,kda,cs,gold]=stats.filter(row=>row[0]<=minute).at(-1);
    const summary=`<div class="three">${[play,avoid,goal].map((v,i)=>`<div class="panel"><h2>${['Enfrentamiento','Qué evitar','Cómo ganar'][i]}</h2><p>${v}</p></div>`).join('')}</div>`;
    const body=[
        `<div class="panel row spread"><h2>Elegí tu campeón de Mid</h2><div class="row">${Object.keys(demoPlans).map(c=>`<button class="desk-btn ${c===champ?'primary':''}" data-pick="${c}">${c}</button>`).join('')}</div></div>
        <div class="split">${team('Tu equipo',['Malphite','Vi',champ,'Jinx','Thresh'])}${team('Rivales',['Fiora','Lee Sin','Ahri','Jhin','Nami'])}</div>`,
        `<div class="panel versus">${face(champ)}<h1>${champ} vs. Ahri</h1>${face('Ahri')}</div>${summary}`,
        `<div class="panel"><div class="desk-head"><h2>${champ} · Minuto ${t}</h2><strong class="mint">${gold} de oro</strong></div>
        <input aria-label="Momento de la partida" type="range" id="demoMinute" min="0" max="3" value="${stats.findIndex(r=>r[0]===t)}">
        <div class="row spread">${stats.map(r=>`<small>${r[0]} min</small>`).join('')}</div>
        <p>${kda} · ${cs} súbditos</p><h2>${t<12?'Inicio · Anillo de Doran':t<24?'Primera compra · '+item:t<34?'Alternativa defensiva · Reloj de arena de Zhonya':'Build completa'}</h2></div>${summary}`,
        `<div class="panel versus">${face(champ)}<div><h1>Victoria · 34 min</h1><p>${champ} · 8 / 4 / 11 · 6,8 CS/min · 63% de participación</p></div></div>
        <div class="panel"><h2>Revisión de la partida</h2><p>Entre los minutos 12 y 24 sumaste dos muertes. Revisá la visión antes de las rotaciones y compará ese tramo con el cierre de la partida.</p>${curve('Súbditos por minuto',stats.map(([m,,v])=>({minute:m,cs: +(v/m).toFixed(1)})),'cs')}</div>`
    ];
    root.innerHTML=`<div class="desk-head"><h1>Demostración</h1><button class="desk-btn" id="demoNext">${step===3?'Volver a empezar':steps[step+1]} ${icon('arrow')}</button></div>
      <p>Datos ficticios · Esta simulación no modifica el cliente, el historial ni la cuota de IA.</p>
      <div class="demo-steps">${steps.map((s,i)=>`<button class="desk-btn ${step===i?'primary':''}" data-step="${i}">${i+1} · ${s}</button>`).join('')}</div>${body[step]}`;
    root.querySelectorAll('[data-step]').forEach(b=>b.onclick=()=>{demo.step=Number(b.dataset.step);renderDemo();});
    root.querySelectorAll('[data-pick]').forEach(b=>b.onclick=()=>{demo.champ=b.dataset.pick;renderDemo();});
    byId('demoNext').onclick=()=>{demo.step=(step+1)%4;demo.minute=12;renderDemo();};
    if (byId('demoMinute')) byId('demoMinute').onchange=e=>{demo.minute=stats[+e.target.value][0];renderDemo();byId('demoMinute').focus();};
}
