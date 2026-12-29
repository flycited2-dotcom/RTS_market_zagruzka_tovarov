'use strict';
const $=id=>document.getElementById(id);
const fmt=n=>n.toLocaleString('ru-RU');
const money=n=>n==null?'—':fmt(n/100)+' ₽';
const text=(id,v)=>$(id).textContent=v;
const esc=v=>String(v??'').replace(/[&<>"']/g,ch=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
const date=s=>new Date(s).toLocaleString('ru-RU',{timeZone:'Europe/Moscow',dateStyle:'short',timeStyle:'short'})+' МСК';
const opt=(k,v)=>'<option value="'+esc(k)+'">'+esc(v)+'</option>';
const presets={'':'Все группы',ups:'ИБП',stabilizer:'Стабилизаторы',inverter:'Инверторные ИБП',pc:'Компьютеры',monitor:'Мониторы',aio:'Моноблоки',printer:'Принтеры и МФУ',ink:'Картриджи'};
const names={all:'Каталог товаров',picked:'Подборка для РТС-маркета',history:'Прайсы поставщиков',files:'Выгрузки для РТС-маркета'};
const kinds={compact:'Компактный',medium:'Средний',large:'Крупный'};
const remote=()=>$('zone').value==='south';
const exportCount=()=>remote()?info.south:info.eligible;
let sid, info, sources=[], tab='picked', page=1, preset='', items=[], serial=0, busy=false, timer, toast, pending;
const show=(id,b)=>$(id).hidden=!b;
function warn(msg){text('alert',msg);show('alert',!!msg);if(msg)window.scrollTo(0,0)}
function notify(msg,keep=false){clearTimeout(toast);text('notice',msg);show('notice',true);if(!keep)toast=setTimeout(()=>show('notice',false),3000)}
async function api(url,data){
 const options={};
 if(data!==undefined){
   options.method='POST';options.headers={'X-Catalog':document.querySelector('meta[name=csrf]').content};
   if(data instanceof FormData) options.body=data;
   else {options.headers['Content-Type']='application/json';options.body=JSON.stringify(data)}
 }
 const res=await fetch('/api/'+url,options);
 if(res.status===403) throw Error('Обновите страницу после перезапуска программы.');
 const obj=await res.json().catch(()=>({error:'Не удалось обработать запрос. Проверьте файл и перезапустите каталог.'}));
 if(!res.ok||obj.error) throw Error(obj.error);
 return obj;
}
async function run(fn){
 if(busy)return;
 busy=true;warn('');
 try{await fn()}catch(e){show('notice',false);warn(e.message)}
 finally{busy=false}
}
function selectOptions(id,html){
 const prev=$(id).value;$(id).innerHTML=html;$(id).value=prev;
 if($(id).selectedIndex<0)$(id).selectedIndex=0;
}
async function start(id){
 sources=await api('sources');
 sid=id||sources[0]?.id;
 $('sources').innerHTML=sources.map(s=>opt(s.id,s.name)).join('');
 show('empty',!sid);show('edit',!!sid);show('generate',!!sid);
 if(!sid)return;
 $('sources').value=sid;await refresh(true);
}
async function refresh(first=false){
 info=await api(sid+'/info');
 const s=info.src, current=info.history.find(h=>h.id===s.current);
 if(first&&!info.picked)tab='all';
 text('stamp',current?current.filename+'  ·  '+date(current.stamp):'Импорт № '+s.current);
 text('navcount',fmt(info.picked));
 const total=Object.values(info.issues).reduce((a,b)=>a+b,0);
 for(const [id,n] of Object.entries({total,chosen:info.picked,eligible:info.eligible,issues:total-(info.issues['']||0)}))
  $(id).querySelector('strong').textContent=fmt(n);
 selectOptions('section',opt('','Все разделы')+Object.entries(info.groups).sort((a,b)=>b[1]-a[1]).map(([k,v])=>opt(k,k+' · '+fmt(v))).join(''));
 selectOptions('status',opt('','Все статусы')+opt('ready','С ценой и наличием')+opt('hold','На проверке')+Object.entries(info.issues).filter(([k])=>k).map(([k,v])=>opt(k,k+' · '+fmt(v))).join(''));
 text('rule',(s.markup==null?'Настройте наценку':'Наценка '+fmt(s.markup/100)+'%')+(Object.keys(info.margins).length?' · есть исключения':'')+' · округление до рубля');
 await draw();
}
function reset(){
 for(const id of ['q','section','stars','status','size'])$(id).value='';
 $('sort').value='line';page=1;preset='';
}
function go(name,status=''){
 if(!sid||busy)return;
 tab=name;reset();$('status').value=status;warn('');draw().catch(e=>warn(e.message));
}
async function draw(){
 ++serial;
 const listing=tab==='all'||tab==='picked';
 document.querySelectorAll('nav button').forEach(b=>b.classList.toggle('active',b.dataset.tab===tab));
 text('title',names[tab]);
 text('subtitle',{all:'Выберите товары для продажи. Поиск учитывает артикул, название, бренд и категорию.',
   picked:'В YML попадут все доступные товары подборки, независимо от фильтров.',
   history:'У каждого источника свой ассортимент, правила расчёта и подборка.',
   files:'Локальные версии каталога. Ни один файл не отправляется автоматически.'}[tab]);
 show('dashboard',listing);show('archive',!listing);
 show('reconcile',tab==='picked'&&info.picked>0);
 const ownShop=info.src.url.replace(/\/$/,'')==='https://climat-simf.ru';
 show('compare',ownShop);show('checked',ownShop);
 const report=info.checks.map(c=>esc(c.state)+' '+c.n).join(' · ');
 const fresh=info.checks.map(c=>c.updated).sort().pop();
 const photos=info.checks.reduce((n,c)=>n+c.photos,0);
 $('checked').innerHTML='<b>climat-simf.ru</b> · '+(report||'Ещё нет сверки для этого прайса')+
    '<small>Наличие для YML берётся из прайса.'+(fresh?' Карточки сайта обновлены не позднее '+esc(fresh)+'. Фото по ссылке у '+photos+' поз.':'')+'</small>';
 show('generate',tab!=='history');show('zone',tab!=='history');$('generate').disabled=!exportCount();
 $('eligible').querySelector('strong').textContent=fmt(exportCount());
 $('eligible').querySelector('small').textContent=remote()?'С доставкой по габариту':'Крым и Севастополь';
 $('baseCol').classList.toggle('highlight',!remote());$('southCol').classList.toggle('highlight',remote());
 text('generate','Сформировать YML · '+fmt(exportCount()));
 if(listing){await load();return}
 const price=tab==='history';
 let html='';
 if(price){
  html=info.history.map(h=>'<div class="bar record"><div><b>'+esc(h.filename)+'</b><p>'+date(h.stamp)+' · '+fmt(h.total)+' строк · новых '+fmt(h.added)+' · цена или остаток изменились у '+fmt(h.changed)+' · исчезло '+fmt(h.removed)+'</p></div>'+
   (h.id===info.src.current?'<span class="pill">Активный</span>':'<button data-restore="'+h.id+'">Вернуться к версии</button>')+'</div>').join('');
 }else{
  html=info.files.map(f=>'<div class="bar record"><div><b>'+esc(f.zone)+'</b><p>'+esc(f.filename)+' · '+date(f.stamp)+' · '+fmt(f.count)+' поз. · прайс № '+f.batch+' · '+(f.rev===info.src.rev?'текущая версия':'предыдущая версия')+'</p></div><a href="/files/'+f.id+'" download>Скачать YML ↓</a></div>').join('');
 }
 $('archive').innerHTML='<div class="panel">'+(html||'Здесь появятся сформированные файлы.')+'</div>';
}
async function load(){
 const seq=++serial;
 if(!info||!['all','picked'].includes(tab))return;
 const query=new URLSearchParams({page,preset,rev:info.src.rev});
 for(const id of ['q','section','stars','status','sort','size'])query.set(id,$(id).value);
 if(remote()&&$('status').value==='ready')query.set('sized','1');
 if(tab==='picked')query.set('picked','1');
 $('bulk').disabled=true;$('batchSize').disabled=true;
 const data=await api(sid+'/items?'+query);
 if(seq!==serial)return;
 const pages=Math.max(1,Math.ceil(data.total/50));
 if(page>pages){page=pages;return load()}
 items=data.rows;
 $('batchSize').disabled=!items.length;
 $('presets').innerHTML=Object.entries(presets).map(([k,v])=>'<button class="'+(k===preset?'active':'')+'" data-filter="'+k+'">'+v+'</button>').join('');
 for(const k of ['total','chosen','eligible','issues'])$(k).classList.toggle('active',k===($('status').value==='hold'?'issues':tab==='picked'?($('status').value==='ready'?'eligible':'chosen'):'total'));
 text('found','Найдено '+fmt(data.total));
 text('pages','Страница '+fmt(page)+' из '+fmt(pages));
 $('back').disabled=page===1;$('next').disabled=page>=pages;
 const bulk=bulkKeys();text('bulk',(tab==='all'?'Добавить со страницы':'Убрать со страницы')+' · '+bulk.length);$('bulk').disabled=!bulk.length;
 show('missing',data.gone.length>0);
 $('missing').innerHTML='В этой версии отсутствуют '+data.gone.length+' артикулов. Они пропущены. '+data.gone.slice(0,8).map(esc).join(', ');
 $('list').innerHTML=items.map((r,i)=>{
  const updated=r.previous!=null&&r.cost!=null&&r.previous!==r.cost;
  const stock={'*':'до 10','**':'10–20','***':'более 20'}[r.stock];
  const signal=r.title.toLowerCase().includes('чистая синусоида')?' · чистая синусоида':'';
  return '<tr><td class="name"><b tabindex="0" role="button" title="Показать полностью">'+esc(r.title||'Нет названия')+'</b>'+
   '<small>'+esc(r.sku)+' · '+esc(r.brand)+' · '+esc(r.part||'без кода производителя')+signal+(r.link?' · <a target="_blank" rel="noopener noreferrer" href="'+esc(r.link)+'">Карточка ↗</a>':'')+'</small>'+(r.issue?'<span class="pill warn">'+esc(r.issue)+'</span>':'')+'</td>'+
   '<td>'+esc(stock||r.stock||'—')+(stock?'<small>'+esc(r.stock)+'</small>':'')+(r.site?'<small class="'+(r.site==='В наличии'?'':'conflict')+'">Сайт · '+esc(r.site)+'</small>':'')+'</td>'+
   '<td class="num" title="'+esc(r.raw_cost)+'">'+money(r.cost)+(updated?'<small>было '+money(r.previous)+'</small>':'')+'</td>'+
   '<td class="num"><span class="sale '+(!remote()?'highlight':'')+'">'+money(r.price)+'</span><small>'+(r.rate==null?'':fmt(r.rate/100)+'%')+'</small></td>'+
   '<td><select aria-label="Габарит '+esc(r.sku)+'" data-size="'+i+'">'+opt('','Выбрать')+Object.entries(kinds).map(([k,v])=>'<option value="'+k+'" '+(r.kind===k?'selected':'')+'>'+v+'</option>').join('')+'</select><small>'+(r.fee==null?'Не задан':'+ '+money(r.fee))+'</small></td>'+
   '<td class="num"><span class="sale '+(remote()?'highlight':'')+'">'+money(r.price==null||r.fee==null?null:r.price+r.fee)+'</span></td>'+
   '<td class="end"><button data-i="'+i+'" class="pick '+(r.picked?'selected':'')+'" '+(!r.sku?'disabled':'')+'>'+(r.picked?'✓ Убрать':'+ Добавить')+'</button></td></tr>';
 }).join('')||'<tr><td colspan="7">Нет позиций. Измените фильтры или добавьте товары из каталога.</td></tr>';
}
function bulkKeys(){return items.filter(r=>r.sku&&(tab==='all'?!r.picked&&!r.issue:r.picked)).map(r=>r.sku)}
function applyFilter(){page=1;load().catch(e=>warn(e.message))}
async function change(action,data){
 const result=await api(sid+'/'+action,{...data,rev:info.src.rev});
 await refresh();return result;
}
function confirmAction(title,message,button,fn){
 text('confirmTitle',title);$('message').innerHTML=message;text('proceed',button);pending=fn;$('confirm').showModal()
}
$('confirmForm').onsubmit=e=>{e.preventDefault();$('confirm').close();run(pending)};
document.querySelectorAll('.cancel').forEach(b=>b.onclick=()=>b.closest('dialog').close());
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>go(b.dataset.tab));
$('total').onclick=()=>go('all');$('issues').onclick=()=>go('all','hold');$('chosen').onclick=()=>go('picked');$('eligible').onclick=()=>go('picked','ready');
$('q').oninput=()=>{clearTimeout(timer);timer=setTimeout(applyFilter,230)};
for(const id of ['section','stars','status','sort','size'])$(id).onchange=applyFilter;
$('zone').onchange=()=>{if(info)draw().catch(e=>warn(e.message))};
$('list').onchange=e=>{
 const r=items[e.target.dataset.size];
 if(r)run(()=>change('size',{skus:[r.sku],kind:e.target.value}));
};
$('batchSize').onchange=e=>{
 const kind=e.target.value,skus=items.map(r=>r.sku).filter(Boolean);e.target.value='';
 if(kind)confirmAction('Назначить габарит?','<p>'+kinds[kind]+' · '+money(info.freight[kind])+' за единицу. Изменятся все '+skus.length+' поз. на текущей странице.</p>','Применить',()=>change('size',{kind,skus}));
};
$('sources').onchange=()=>run(async()=>{reset();tab='picked';await start(Number($('sources').value))});
$('presets').onclick=e=>{if(e.target.dataset.filter!=null){preset=e.target.dataset.filter;applyFilter()}};
$('reset').onclick=()=>{reset();applyFilter()};
for(const [id,delta] of [['back',-1],['next',1]])$(id).onclick=()=>{page+=delta;load().catch(e=>warn(e.message));$('listing').scrollIntoView()};
$('list').onclick=e=>{
 if(e.target.matches('.name b'))e.target.classList.toggle('open');
 const r=items[e.target.dataset.i];if(!r)return;
 run(()=>change('pick',{skus:[r.sku],add:!r.picked}));
};
$('list').onkeydown=e=>{if(e.key==='Enter'&&e.target.matches('.name b'))e.target.click()};
$('bulk').onclick=()=>{
 const skus=bulkKeys(),add=tab==='all';
 confirmAction('Изменить подборку?','<p>'+(add?'Добавить доступные':'Убрать выбранные')+' позиции с текущей страницы · '+skus.length+'</p>','Применить',()=>change('pick',{skus,add}));
};
$('edit').onclick=()=>{
 const s=info.src;text('settingsName',s.name);
 for(const key of Object.keys(kinds))$(key).value=info.freight[key]/100;
 for(const key of ['shop','company','region','url'])$(key).value=s[key];
 $('markup').value=s.markup==null?'':s.markup/100;$('overhead').value=s.overhead/100;$('starRule').value=s.stars;
 $('margins').innerHTML=Object.keys({...info.groups,...info.margins}).map(k=>'<label>'+esc(k)+'<input type="number" step="0.01" min="0" max="1000" data-group="'+esc(k)+'" value="'+(info.margins[k]==null?'':info.margins[k]/100)+'"></label>').join('');
 $('settings').showModal();
};
$('settingsForm').onsubmit=e=>{
 e.preventDefault();const data={stars:$('starRule').value,margins:Object.create(null)};
 data.freight=Object.fromEntries(Object.keys(kinds).map(k=>[k,$(k).value]));
 for(const key of ['shop','company','region','url','markup','overhead'])data[key]=$(key).value;
 document.querySelectorAll('[data-group]').forEach(n=>data.margins[n.dataset.group]=n.value);
 $('settings').close();run(async()=>{await change('settings',data);notify('Правила применены. Готовые файлы не изменились.')});
};
$('upload').onclick=()=>{
 $('uploadSource').innerHTML=sources.map(s=>opt(s.name,s.name)).join('')+opt('','Новый источник…');
 $('uploadSource').value=info?.src.name||'';$('uploadSource').onchange();$('file').value='';$('uploader').showModal();
};
$('uploadSource').onchange=()=>{show('newName',!$('uploadSource').value);$('sourceName').required=!$('uploadSource').value};
$('uploadForm').onsubmit=e=>{
 e.preventDefault();const data=new FormData();
 const source=$('uploadSource').value||$('sourceName').value.trim().replace(/\s+/g,' ');
 if(!$('uploadSource').value&&sources.some(s=>s.name===source))return $('sourceName').focus();
 data.append('source',source);data.append('file',$('file').files[0]);$('uploader').close();
 run(async()=>{notify('Читаю прайс и проверяю артикулы…',true);const r=await api('import',data);reset();tab='picked';await start(r.id);notify(r.changed?'Прайс загружен':'Этот прайс уже загружен')});
};
$('compare').onclick=()=>confirmAction('Сверить с БытТехОпт?','<p>На climat-simf.ru будут переданы только цифровые артикулы подборки. Проверим коды производителя, наличие и ссылки на фото. Цены и ассортимент на сайте не изменятся.</p>','Сверить',async()=>{
 notify('Сверяю артикулы и ссылки на фото…',true);const r=await change('compare',{});notify('Проверено '+r.total+' поз.');
});
$('review').onclick=()=>run(async()=>{
 const r=await fetch('/api/'+sid+'/review',{method:'POST',headers:{'X-Catalog':document.querySelector('meta[name=csrf]').content,'Content-Type':'application/json'},body:JSON.stringify({rev:info.src.rev})});
 if(!r.ok)throw Error('Не удалось создать отчёт. Обновите каталог.');
 const a=document.createElement('a');a.href=URL.createObjectURL(await r.blob());a.download='Сверка цен '+sid+'-'+info.src.rev+'.html';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000);
});
$('generate').onclick=()=>{
 const s=info.src;
 if(!s.shop||!s.company){$('edit').click();return}
 const zone=$('zone').value,count=exportCount();
 confirmAction('Файл для РТС-маркета','<p>'+esc(s.shop)+' · '+esc(s.company)+'<br>'+esc(s.url)+'</p><p><b>'+$('zone').selectedOptions[0].textContent+' · '+fmt(count)+' поз.</b> Пропущено '+fmt(info.picked-count)+'. Фильтры экрана не влияют на выгрузку.</p><p>Регион нужно выбрать отдельно в кабинете РТС. Проверьте стоимость доставки, налоги и расхождения с сайтом.</p><p class="attention">Будет создан локальный файл. Загрузка на площадку может сразу активировать предложения.</p>','Создать файл',async()=>{
   notify('Готовлю файл…',true);const r=await change('export',{count,zone});tab='files';await draw();notify('Создан '+r.filename);
 });
};
$('archive').onclick=e=>{
 const batch=e.target.dataset.restore;if(!batch)return;
 confirmAction('Сменить активный прайс?','<p>Цены и наличие вернутся к выбранной версии. Подборка и правила наценки сохранятся.</p>','Восстановить',()=>change('rollback',{batch}));
};
run(()=>start());
