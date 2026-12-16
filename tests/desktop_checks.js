const errors = [];
window.addEventListener('error', e => errors.push(String(e.message)));
window.addEventListener('unhandledrejection', e => errors.push(String(e.reason)));
const example = {name:'Lux', lane:'middle', rank:1, tier:'S+', winrate:51, pickrate:10, banrate:2};
const build = {runes:{primary_runes:[],secondary_runes:[],shards:[]}, winrate:51, games:10,
    summoner_spells:[], skills:{priority:'QEW'}, items:{starting:[],core:[{id:5,name:'Test'}]}};
const profile = {status:'connected',summoner:{name:'Prueba'},matches:[{champion_name:'Lux',win:true,
    kills:2,deaths:1,assists:3,cs_per_min:7}],recent_summary:{winrate:100,kda_ratio:5}};
const result = {current:{games:5}, previous:{games:1}, champions:[],roles:[],hours:[],
    ranks:[{at:1700000000,tier:'Gold',division:'I',lp:78}],games:[{played_at:1700000000,kda_ratio:2.2,cs_per_min:6}]};
const fake = {
    get_preferences:async()=>({favorites:{},locale:'es_MX',version:'2.2.1'}),
    get_user_profile:async()=>profile, get_client_status:async()=>({connected:false}),
    get_catalog:async(locale,champion)=>champion?{Q:'Prisma'}:{items:{5:'Traducido'}},
    get_tierlist:async()=>({champions:[example],patch:'16.1'}),
    get_champion_build:async()=>({champion:'Lux',most_popular:build,highest_winrate:{...build,winrate:56}}),
    get_progress:async()=>result, get_coaching:async()=>({pattern:'Análisis', practice:'Práctica',goal:'Objetivo'}),
    set_compact:async()=>true,save_favorite:async()=>true,
    get_usage:async()=>({rows:[{model:'ejemplo',calls:2,tokens:[100,50,0,0],
        tasks:[{task:'plan',calls:2,tokens:[100,50,0,0]}]}],rates:{},models:[{id:'ejemplo'}]}),
    apply_runes_and_items:async()=>({ok:false,message:'Error parcial'}),
};
window.pywebview={api:fake};
document.addEventListener('DOMContentLoaded',async()=>{
    const pause=()=>new Promise(resolve=>setTimeout(resolve,40));
    const assert=(test,msg)=>{if(!test)throw Error(msg);};
    const output=document.createElement('output');
    output.id='check';
    document.body.appendChild(output);
    try {
        await pause();
        assert(byId('homeName').textContent.includes('Prueba'),'perfil');
        assert(new Set([...document.querySelectorAll('[id]')].map(n=>n.id)).size===document.querySelectorAll('[id]').length,'IDs repetidos');
        goTab('tierlist');
        document.querySelector('#tierTableBody tr').click();
        await pause();
        assert(byId('coreItemsList').textContent.includes('Traducido'),'objetos');
        assert(byId('skillsPill').textContent.includes('Prisma'),'habilidades');
        byId('runeVariant').value='1';byId('runeVariant').onchange();
        assert(byId('buildWinrateBadge').innerText.includes('56'),'variante');
        byId('favoriteBtn').click();await pause();
        assert(desktop.prefs.favorites.Lux.runes,'favorito');
        byId('applyRunesBtn').click();await pause();
        assert(byId('toastContainer').textContent.includes('Error parcial'),'estado parcial');
        document.querySelector('[data-role="aram"].build-role-btn').click();await pause();
        assert(byId('buildCountersCard').hidden && byId('applyMultiBuildsBtn').hidden,'ARAM');
        goTab('progress');await pause();
        assert(byId('progressContent').querySelectorAll('.plot').length===4,'curvas');
        byId('coach').click();await pause();
        assert(byId('coachInfo').textContent.includes('Ejercicio'),'entrenador');
        goTab('settings');await pause();
        assert(byId('rateModel').value==='ejemplo','tarifas');
        assert(byId('usage').innerText.includes('75 por consulta'),'promedio por función');
        goTab('demo');document.querySelector('[data-pick="Lux"]').click();
        byId('demoNext').click();assert(byId('demoContent').innerText.includes('Lux vs.'),'carga');
        byId('compactBtn').click();await pause();assert(desktop.compact,'compacto');
        byId('compactBtn').click();await pause();
        byId('demoNext').click();byId('demoMinute').value=3;byId('demoMinute').onchange({target:byId('demoMinute')});
        assert(byId('demoContent').innerText.includes('34'),'minuto');
        byId('demoNext').click();assert(byId('demoContent').innerText.includes('Victoria'),'resultado');
        for (const tab of ['home','settings','demo','progress','build','tierlist','matchup']) {
            goTab(tab);await pause();
            const main=document.querySelector('.main-content');
            assert(main.scrollWidth <= main.clientWidth + 1,tab+' desborde '+main.scrollWidth+' / '+main.clientWidth);
        }
        const plan = {status:'ok', model:'Simulado', phase:'in_game', headline:'Objetivo',filtered:true,
            combo:'E → Q → W → Q',memory:'4 partidas en el rol',
            priorities:[{kind:'lane',label:'Rival de línea',champion:'Pyke',text:'Esperá a que falle Q.'}],
            summary:{do:'Controlá la línea',avoid:'Evitá el gancho',goal:'Objetivo'},
            timeline:['0-3','3-14','14-25','25+'].map(phase=>({phase,edge:'even',text:phase==='0-3'?'Tomá visión, reservando tu R. Controlá el río.':'Jugada '+phase})),
            plan:[{kind:'lane',title:'LÍNEA',text:'Acompañá a tu aliado'}],
            items:{core:[{id:5,name:'Test',quest:true},{id:7,name:'Objeto',stats:['armadura'],targets:['Pyke'],timing:'Si usan ataques básicos.'}],boots:{id:8,name:'Botas'},boots_after:1,
                situational:[{id:9,name:'Cambio',replaces:'Test'}],skills:{order:'Q > E > W'}}};
        plan.matchups={top:{ally:'Camille',enemy:'Garen',note:'Atenta al duelo.'},
            jungle:{ally:"Kha'Zix",enemy:'Viego'},middle:{ally:'Zoe',enemy:'Twisted Fate'},
            bottom:{ally:'Nilah',enemy:"Kai'Sa"},support:{ally:'Zilean',enemy:'Pyke',inferred:true}};
        for (const step of plan.timeline) {
            step.team='Si Mid empuja, la jungla puede controlar el río.';
            step.lanes=Object.fromEntries(Object.keys(plan.matchups).map((k,i)=>[k,{
                edge:['ally','even','enemy'][i%3],text:'Si gana prioridad, podrá rotar antes.'}]));
        }
        let scene={status:'last_game',game_id:77,saved_at:1700000000,game_plan:plan,
            allies:[{name:'Yo',champion_name:'Zilean',is_me:true,assigned_position:'support'}],
            enemies:[{name:'Rival',champion_name:'Pyke'}],
            draft:{picks:{status:'ok',role_name:'Soporte',ai_previous:{best:{champion:'Zilean',reason:'Protección'}}},
                verdict:{status:'ok',label:'Favorable',score:2,lanes:[
                    {lane_name:'Top',ally:'Camille',enemy:'Garen'},{lane_name:'Soporte',ally:'Zilean',enemy:'Pyke',is_me:true}]}}};
        const calls=[];
        fake.get_lobby_scout=async()=>scene;
        fake.get_postgame_autopsy=async()=>({game_id:77,comparison:{goal:'Objetivo',facts:['Victoria'],question:'¿Qué cambió?'}});
        fake.get_game_plan=async force=>{calls.push('plan');return plan;};
        fake.get_pick_advice=async()=>{calls.push('picks');return {status:'idle'};};
        fake.get_draft_verdict=async()=>{calls.push('draft');return {status:'idle'};};
        goTab('scout');await pause();
        const card=byId('gamePlanCard');
        const view=v=>card.querySelector(`.gp-view-switch [data-view="${v}"]`).click();
        assert(byId('scoutPhaseTitle').innerText==='Análisis guardado' && byId('scoutPhaseAlert').innerText.includes('Zilean') && !byId('gamePlanBtn'),'archivo de solo lectura');
        assert(card.querySelectorAll('.gp-sum').length===3 && card.querySelector('.gp-route').innerText.includes('Traducido'),'resumen');
        assert(card.querySelector('.gp-early') && !card.innerText.includes('reservando tu R') && card.innerText.includes('Controlá el río.'),'definitiva temprana');
        assert(card.querySelectorAll('.gp-quick-item')[1].innerText.includes('Botas'),'orden de compra');
        assert(card.querySelector('.gp-priority').innerText.includes('Pyke') && card.innerText.includes('4 partidas en el rol') && card.innerText.includes('E → Q → W → Q'),'táctica');
        byId('reviewGameBtn').click();await pause();
        assert(byId('gameComparison').innerText.includes('Victoria'),'comparación local');
        byId('reviewGameBtn').click();
        assert(!byId('gameComparison').innerText,'cerrar comparación');
        for(const section of ['phases','build','classic','new']) {
            view(section);
            const main=document.querySelector('.main-content');
            assert(main.scrollWidth<=main.clientWidth+1,'desborde en partida '+section);
            if(section==='phases'){
                assert(card.querySelectorAll('.gp-phase').length===4 && card.querySelectorAll('.gp-team-read').length===4,'fases');
                assert(card.querySelectorAll('.gp-forecasts tbody tr').length===5 && card.querySelectorAll('.gp-projection').length===20,'los cinco duelos en las cuatro fases');
                assert(card.innerText.includes('Soporte · probable') && card.innerText.includes('Twisted Fate'),'parejas del draft');
                assert(card.querySelector('.gp-projection .enemy') && card.querySelector('.gp-projection .ally') && card.querySelector('.gp-projection .even'),'colores');
                const legacy=gamePlanMatchups({...plan,timeline:[{phase:'0-3',text:'Inicio'}]});
                assert(legacy.includes('Atenta al duelo.') && !legacy.includes('gp-projection'),'archivo sin previsiones');
            }
            if(section==='build')assert(!byId('injectAiBuildBtn') && card.innerText.includes('Mejora de misión') && !card.querySelector('.swap'),'misión');
            if(section==='build')assert(card.querySelector('.gp-stats').innerText.includes('Pyke') && card.innerText.includes('Si usan ataques básicos.'),'detalle por objeto');
            if(section==='classic')assert(card.innerText.includes('LÍNEA'),'clásica');
        }
        byId('verdictCollapseBtn').click();
        assert(byId('draftVerdictCard').querySelector('.dv-lane').classList.contains('me'),'línea propia primero');
        byId('pickCollapseBtn').click();
        assert(byId('pickAdvisorCard').innerText.includes('antes de los últimos cambios'),'pick anterior');
        assert(!byId('pickAiBtn') && !byId('verdictAiBtn') && !document.querySelector('[data-action="hover-pick"]'),'draft guardado');
        loadGamePlan(true);loadDraftVerdict(true);loadPickAdvice(true);
        assert(calls.length===0,'archivo con consultas');
        scene={...scene,status:'in_game',phase_name:'En partida'};
        refreshLobby();await pause();
        assert(byId('gamePlanBtn') && calls.join(',')==='plan,picks,draft','nueva partida');
        renderLiveBuild({status:'ok',champion:'Zilean',game_time:840,guidance:['Revisá tu R'],changes:[{old:7,new:9,name:'Cambio'}],next:{progress:[]},alerts:[]});
        assert(liveBuildCard().innerText.includes('Revisá tu R') && liveBuildCard().innerText.includes('Alternativa comprada'),'avisos en vivo');
        updatePlanPhase(840);
        assert(card.querySelector('.gp-cue').innerText.includes('Jugada 14-25'),'fase actual');
        view('phases');
        assert(card.querySelector('[aria-current="step"]').innerText.includes('14-25'),'marcador de fase');
        assert(card.querySelectorAll('.gp-forecasts td.current').length===5 && card.querySelector('.gp-forecasts thead .current').innerText.includes('14–25'),'columna activa');
        view('build');assert(byId('injectAiBuildBtn'),'tienda en vivo');
        scene={...scene,status:'last_game',game_plan:null};
        refreshLobby();await pause();
        assert(!byId('gamePlanBtn') && card.innerText.includes('sin un plan') && calls.length===3,'sin estrategia guardada');
        output.textContent=errors.length ? errors.join(' / ') : 'OK';
    } catch(e) { output.textContent=e.stack+' '+errors.join(' / '); }
});
