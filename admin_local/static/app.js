const $ = s => document.querySelector(s)
const labels = {guild_id:'Servidor',edition:'Edición',status:'Estado',id:'Usuario',name:'Nombre',description:'Descripción',karma:'Karma',points:'Puntos',
  updated_at:'Actualización',author:'Autor',user:'Usuario',effect:'Efecto',finished_at:'Fecha',
  'winner.name':'Ganador','loser.name':'Perdedor',class:'Clase',cv:'CV',moves:'Firmas',turns:'Turnos',
  user_id:'Campeón',crowned_at:'Coronación',streak:'Racha',enabled:'Activo',value:'Valor',_id:'Clave'}
const title = k => labels[k] || k[0].toUpperCase()+k.slice(1)
const dialog = $('dialog'), raw = $('#raw')
let key, page, sort, asc, term, template, current, sequence=0, fields, profiles
function element(parent, tag, text=''){
  const node=document.createElement(tag)
  node.textContent=text
  parent.append(node)
  return node
}
function display(v){
  if(v==null) return '—'
  if(typeof v==='boolean') return v?'Sí':'No'
  if(typeof v!=='object') return String(v)
  if(v.$date) return new Date(Number(v.$date.$numberLong)).toLocaleString('es-CL')
  if(Array.isArray(v)) return v.map(display).join(', ')
  return v.$numberLong ?? v.$numberInt ?? v.$numberDouble ?? v.$oid ?? JSON.stringify(v)
}
function navigate(){
  const link=[...document.links].find(a=>a.hash===location.hash)||$('aside a')
  $('a.active')?.classList.remove('active')
  link.classList.add('active')
  key=link.hash.slice(1)
  const signatures=key==='deathbattle_signatures'
  document.body.classList.toggle('profiles', signatures)
  $('#query').placeholder=signatures?'Buscar jugador, ID, clase o movimiento':'Buscar por nombre, ID o valor'
  $('#add').textContent=key==='secret_santa'?'＋ Abrir sorteo':signatures?'＋ Nuevo perfil':'＋ Nuevo registro'
  $('#key').textContent=key
  $('#title').textContent=link.textContent
  dialog.close()
  page=0
  asc=false
  term=sort=$('#query').value=''
  load()
}
function showParticipants(doc, names){
  const modal=element(document.body,'dialog')
  modal.className='participants'
  modal.setAttribute('aria-labelledby','participants-title')
  const heading=element(modal,'h2','Inscritos')
  heading.id='participants-title'
  const count=element(heading,'span')
  element(modal,'div',doc.edition+' · '+doc.status).className='edition'
  const list=element(modal,'ol')
  function render(){
    count.textContent=names.length
    list.replaceChildren()
    if(!names.length) element(list,'li','Aún no hay inscritos.')
    const sorted=[...names].sort((a,b)=>(a.name||a.id).localeCompare(b.name||b.id,'es'))
    sorted.forEach(({id,name},index)=>{
      const item=element(list,'li')
      element(item,'span',index+1).className='position'
      const initials=element(item,'span',Array.from(name||'?')[0].toUpperCase())
      initials.className='initial'
      if(avatars[id]){
        const img=new Image(36,36)
        img.alt=''
        img.onload=()=>initials.replaceChildren(img)
        img.src=avatars[id]
      }
      const info=element(item,'div',name||'Sin nombre')
      element(info,'span',id).className='participant-id'
    })
  }
  render()
  if(doc.status==='Abierto'){
    const form=document.createElement('form')
    list.before(form)
    const label=element(form,'label','ID de Discord')
    label.htmlFor='discord-id'
    const row=element(form,'div')
    const input=element(row,'input')
    input.id=label.htmlFor
    input.inputMode='numeric'
    input.placeholder='Ej. 123456789012345678'
    input.required=true
    const add=element(row,'button','Agregar')
    add.className='primary'
    const message=element(form,'output')
    message.setAttribute('aria-live','polite')
    form.onsubmit=async event=>{
      event.preventDefault()
      const user_id=input.value.trim()
      message.className='failure'
      if(!/^[1-9][0-9]{0,18}$/.test(user_id)){
        message.textContent='Ingresa un ID numérico de Discord.'
        return
      }
      if(names.some(person=>person.id===user_id)){
        message.textContent='Este usuario ya está inscrito.'
        return
      }
      message.textContent=''
      input.readOnly=add.disabled=true
      add.textContent='Verificando…'
      try{
        const raw=JSON.stringify({guild_id:doc.guild_id,edition:doc.edition,user_id})
        const response=await fetch('/data/secret_santa',{method:'POST',
          headers:{'Content-Type':'application/json','X-Admin':document.body.dataset.token},
          body:JSON.stringify({action:'join',raw})})
        if(!response.ok){
          message.textContent=[400,409,503].includes(response.status)?await response.text():'No se pudo guardar. Recarga la página.'
          return
        }
        const person=await response.json()
        names.push(person)
        render()
        input.value=''
        message.className='success'
        message.textContent='Se agregó a '+person.name+'.'
        if(key==='secret_santa') load()
      }catch{
        message.textContent='No se pudo confirmar la inscripción. Actualiza la lista.'
      }finally{
        input.readOnly=add.disabled=false
        add.textContent='Agregar'
        if(modal.open) input.focus()
      }
    }
  }
  element(element(modal,'footer'),'button','Cerrar').onclick=()=>modal.close()
  modal.onclose=()=>modal.remove()
  modal.showModal()
}
let listingRequest
async function load(message='',refresh=false){
  listingRequest?.abort()
  listingRequest=new AbortController()
  const id=++sequence
  $('thead').replaceChildren()
  $('tbody').replaceChildren()
  $('#status').textContent='Consultando MongoDB…'
  $('#count').textContent=''
  $('#next').disabled=$('#prev').disabled=$('#add').disabled=true
  try{
    const params=new URLSearchParams({page,sort,asc:asc?'1':'',q:term})
    if(refresh) params.set('refresh','1')
    const response=await fetch('/data/'+key+'?'+params,{signal:listingRequest.signal})
    if(!response.ok) throw Error()
    const result=await response.json()
    if(id!==sequence) return
    const {total,rows}=result
    const columns=rows.length && !rows[0].users?result.columns:result.columns.filter(field=>field!=='name'||!['members','uncles'].includes(key))
    if(!rows.length && page){page--;return load(message)}
    template=result.template
    profiles=result.profiles
    avatars=result.avatars
    $('#add').disabled=false
    $('#status').textContent=message || (total?'':term?'Sin coincidencias.':'Aún no hay registros.')
    const head=element($('thead'),'tr')
    for(const field of columns){
      const caption=profiles?({_id:'Jugador',moves:'Movimientos',battle_title:'Título'}[field]||title(field)):title(field)
      if(key==='secret_santa' && !['guild_id','edition'].includes(field)){
        element(head,'th',caption)
        continue
      }
      const th=element(head,'th')
      const orderFields=field==='id' && !columns.includes('name') && result.columns.includes('name')?['name','id']:[field]
      for(const column of orderFields){
        const label=orderFields.length===1?caption:column==='id'?'ID':'Nombre'
        const b=element(th,'button',label+(sort===column?(asc?' ↑':' ↓'):' ↕'))
        b.onclick=()=>{asc=sort===column?!asc:false;sort=column;page=0;load()}
      }
    }
    element(head,'th')
    for(const record of rows){
      const doc=JSON.parse(record.raw)
      const tr=element($('tbody'),'tr')
      for(const field of columns){
        if(profiles){
          profileCell(element(tr,'td'), field, doc)
          continue
        }
        const value=display(field.split('.').reduce((v,k)=>v?.[k],doc))
        const fighter=key==='deathbattle_history' && doc[field.split('.')[0]]
        if(key==='secret_santa' && field==='inscritos'){
          const button=element(element(tr,'td'),'button',value)
          button.title='Ver inscritos en '+doc.edition
          button.setAttribute('aria-haspopup','dialog')
          button.onclick=()=>showParticipants(doc,record.participants)
        }else if(record.users?.[field]){
          userCell(element(tr,'td'),record.users[field],value)
        }else if(field.endsWith('.name') && /^user:[0-9]+$/.test(fighter?.key)){
          userCell(element(tr,'td'),fighter.name||'Sin nombre',fighter.key.slice(5))
        }else element(tr,'td',value).title=value
      }
      const actions=element(tr,'td')
      if(key!=='secret_santa') element(actions,'button','Editar').onclick=()=>openEditor(record)
      else if(doc.status!=='Sorteado'){
        const closing=doc.status==='Abierto'
        element(actions,'button',closing?'Cerrar inscripciones':'Reabrir').onclick=()=>{
          openEditor(record)
          $('h2').textContent=closing?'Cerrar inscripciones':'Reabrir inscripciones'
          $('#hint').textContent=doc.edition+' · Servidor '+doc.guild_id+' · Se conservarán los inscritos.'
          $('#fields').replaceChildren()
          fields=[]
        }
      }
    }
    $('#count').textContent=total?(page*20+1)+'–'+(page*20+rows.length)+' de '+total:'0 registros'
    $('#prev').disabled=!page
    $('#next').disabled=(page+1)*20>=total
  }catch{
    if(id===sequence) $('#status').textContent='No se pudo consultar MongoDB. Revisa la conexión y pulsa Actualizar.'
  }
}
function serverField(container, doc){
  const label=element(container,'label','Servidor')
  const select=element(label,'select')
  select.add(new Option('Consultando Discord…',''))
  select.required=true
  let control=select
  fields.push(()=>doc.guild_id=control.value.trim())
  fetch('/guilds').then(response=>{
    if(!response.ok) throw Error()
    return response.json()
  }).then(guilds=>{
    if(!guilds.length) throw Error()
    select.replaceChildren()
    if(guilds.length>1) select.add(new Option('Selecciona un servidor',''))
    for(const guild of guilds) select.add(new Option(guild.name+' · '+guild.id,guild.id))
  }).catch(()=>{
    label.textContent='No se encontraron servidores. Ingresa el ID manualmente.'
    control=element(label,'input')
    control.required=true
    control.inputMode='numeric'
    control.pattern='[1-9][0-9]{0,19}'
  })
}
function formFields(){
  const doc=JSON.parse(raw.value)
  const container=$('#fields')
  container.replaceChildren()
  fields=[]
  if(profiles) profileForm(container,doc)
  else for(const [k,v] of Object.entries(doc)){
    if(key==='secret_santa' && k==='guild_id' && !current){
      serverField(container,doc)
      continue
    }
    const label=element(container,'label',k==='id'?'ID de usuario':title(k))
    if(current?.users?.[k]) showUser(element(label,'span'),current.users[k],display(v))
    const number=['$numberLong','$numberInt','$numberDouble'].find(n=>v?.[n]!=null)
    const date=v?.$date
    const json=!number&&!date&&typeof v!=='string'
    const input=element(label,json||k==='description'?'textarea':'input')
    input.value=date?new Date(Number(date.$numberLong)).toISOString():json?JSON.stringify(v,null,2):display(v)
    if(json) input.rows=Math.min(9,input.value.split('\n').length)
    input.readOnly=k==='_id'&&!!current
    const initial=input.value
    fields.push(()=>{
      if(initial===input.value) return
      if(number) doc[k]={[number]:input.value.trim()}
      else if(date) doc[k]={$date:{$numberLong:String(new Date(input.value).getTime())}}
      else doc[k]=json?JSON.parse(input.value):input.value
    })
  }
  fields.push(()=>raw.value=JSON.stringify(doc,null,2))
  raw.hidden=true
  container.hidden=false
  $('#toggle').textContent='Editar JSON'
}
function openEditor(row){
  current=row
  $('h2').textContent=profiles?(row?'Editar perfil':'Nuevo perfil'):(row?'Editar registro':'Nuevo registro')
  $('#hint').textContent=key==='settings'?'Modo válido: safe o nsfw. Para ficha usa JSON con {"_id":"ficha_autojoin:ID","enabled":true}.':
    'Fechas en formato ISO. Usa JSON extendido para añadir o quitar campos.'
  $('#error').textContent=''
  if(profiles) $('#hint').textContent='Los cambios de clase desde el panel no consumen CV.'
  const santa=key==='secret_santa'
  $('#toggle').hidden=santa
  $('#remove').hidden=!row||santa
  if(santa){
    $('h2').textContent='Abrir sorteo'
    $('#hint').textContent='Una edición abierta por servidor. Usa un nombre sin espacios, como navidad2026. Los miembros se inscriben con /amigosecreto y el rol admin sortea con /sortear test:false. Por defecto, /sortear solo simula el reparto.'
  }
  raw.value=row?.raw??template
  formFields()
  dialog.showModal()
}
$('#toggle').onclick=()=>{
  try{
    $('#error').textContent=''
    if(!raw.hidden) return formFields()
    fields.forEach(f=>f())
    raw.hidden=false
    $('#fields').hidden=true
    $('#toggle').textContent='Ver formulario'
  }catch(e){$('#error').textContent=e instanceof ProfileError?e.message:'Revisa el formato JSON de los campos.'}
}
async function save(action){
  if(action==='delete'&&!confirm('¿Eliminar definitivamente este registro de '+key+'?')) return
  const buttons=dialog.querySelectorAll('button')
  buttons.forEach(b=>b.disabled=true)
  const section=key
  try{
    if(action!=='delete'&&raw.hidden) fields.forEach(f=>f())
    const response=await fetch('/data/'+section,{method:'POST',
      headers:{'Content-Type':'application/json','X-Admin':document.body.dataset.token},
      body:JSON.stringify({action,version:current?.version,raw:action==='delete'?current.raw:raw.value})})
    if(!response.ok){
      $('#error').textContent=[400,409,503].includes(response.status)?await response.text():'No se pudo guardar. Recarga la página.'
      return
    }
    if(section===key){dialog.close();load(action==='delete'?'Registro eliminado.':'Cambios guardados.')}
  }catch(e){$('#error').textContent=e instanceof ProfileError?e.message:'Comprueba el JSON y la conexión al servidor.'}
  finally{buttons.forEach(b=>b.disabled=false)}
}
$('#editor').onsubmit=e=>{e.preventDefault();save(!current?'create':key!=='secret_santa'?'edit':JSON.parse(current.raw).status==='Abierto'?'close':'open')}
$('#remove').onclick=()=>save('delete')
$('#close').onclick=()=>dialog.close()
$('#add').onclick=()=>openEditor(null)
$('#search').onsubmit=e=>{e.preventDefault();term=$('#query').value;page=0;load()}
$('#prev').onclick=()=>{page--;load()}
$('#next').onclick=()=>{page++;load()}
$('#refresh').onclick=()=>load('',true)
window.onhashchange=navigate

class ProfileError extends Error {}

function playerInfo(identity){
  const [type,scope,,user]=identity.split(':')
  const place=type==='dm'?'DM':'Servidor'
  return {type,scope,user,place,name:profiles.names[identity]||'Sin nombre'}
}

let avatars={}
const syncButton=$('#sync'), syncStatus=$('#sync-status')
let trackingSync=false
async function checkSync(start=false){
  syncButton.disabled=true
  if(start) syncStatus.textContent='Iniciando sincronización…'
  try{
    const response=await fetch('/discord/sync',start?{
      method:'POST',headers:{'Content-Type':'application/json','X-Admin':document.body.dataset.token},body:'{}'
    }:{})
    if(response.status===405){
      syncStatus.textContent='Reinicia el servidor del panel para activar la sincronización en segundo plano.'
      return
    }
    if(!response.ok) throw Error(response.status===503?'Revisa DISCORD_TOKEN y MongoDB.':'No se pudo consultar la sincronización.')
    const {running,total,saved,missing,failed,error}=await response.json()
    if(running){
      trackingSync=true
      syncStatus.textContent=total
        ? 'Sincronizando en segundo plano · '+(saved+missing+failed)+' de '+total+' jugadores'
        : 'Buscando jugadores en segundo plano…'
      setTimeout(checkSync,3000)
      return
    }
    const refresh=trackingSync || start
    trackingSync=false
    syncStatus.textContent=error || (total || refresh
      ? 'Actualizados: '+saved+' · No encontrados: '+missing+' · Errores: '+failed : '')
    if(refresh && saved && !dialog.open) load()
  }catch(error){
    syncStatus.textContent=error.message
    if(trackingSync) setTimeout(checkSync,10000)
  }
  syncButton.disabled=trackingSync
}
syncButton.onclick=()=>checkSync(true)
checkSync()

function showUser(node,name,id){
  const unknown=!name||name==='Sin nombre'
  node.classList.add('discord-user')
  element(node,'span',unknown?'Usuario '+id:name)
  if(avatars[id]){
    const image=new Image(32,32)
    image.alt=''
    image.onerror=()=>image.remove()
    image.src=avatars[id]
    node.prepend(image)
  }
}

function userCell(cell,name,id){
  cell.className='user'
  showUser(element(cell,'strong'),name,id)
  element(cell,'span',id).className='detail'
}

function profileCell(cell,field,doc){
  if(field==='_id'){
    const player=playerInfo(doc._id)
    userCell(cell,player.name,player.user)
    element(cell,'span',player.place+' · '+player.scope).className='detail'
  }else if(field==='moves'){
    if(!doc.moves?.length) cell.textContent='—'
    else for(const name of doc.moves) element(cell,'div',name)
  }else if(field==='class'&&doc.class){
    element(cell,'span',doc.class).className='badge'
  }else{
    cell.textContent=display(doc[field]??(field==='cv'?0:null))
  }
}

function profileForm(container,doc){
  function control(parent,caption,tag='input'){
    const label=element(parent,'label',caption)
    const input=element(label,tag)
    input.setAttribute('aria-label',caption)
    return input
  }
  const identity=doc._id||''
  const player=playerInfo(identity)
  const row=()=>{const el=element(container,'div');el.className='pair';return el}
  let user,scope,type
  if(current){
    const summary=element(container,'div')
    summary.className='player'
    showUser(element(summary,'strong'),player.name,player.user)
    element(summary,'span','Usuario · '+player.user).className='detail'
    element(summary,'span',player.place+' · '+player.scope).className='detail'
  }else{
    const known=control(container,'Jugador del historial','select')
    known.add(new Option('Ingresar IDs manualmente',''))
    const options=Object.entries(profiles.names).sort((a,b)=>a[1].localeCompare(b[1],'es'))
    for(const [id,name] of options){
      const p=playerInfo(id)
      known.add(new Option(name+' · '+p.user+' · '+p.place+' '+p.scope,id))
    }
    const location=row()
    type=control(location,'Ámbito','select')
    type.add(new Option('Servidor','guild'))
    type.add(new Option('Mensaje directo','dm'))
    scope=control(location,'ID de servidor o canal')
    user=control(container,'ID de usuario')
    for(const input of [user,scope]){
      input.inputMode='numeric'
      input.required=true
      input.pattern='[1-9][0-9]*'
    }
    const scopes=new Set(options.map(([id])=>playerInfo(id).scope))
    type.value=player.type||'guild'
    scope.value=player.scope||(scopes.size===1?[...scopes][0]:'')
    user.value=player.user||''
    known.onchange=()=>{
      const p=playerInfo(known.value)
      type.value=p.type||'guild'
      scope.value=p.scope||''
      user.value=p.user||''
      refreshClass()
    }
    for(const input of [type,scope,user]) input.oninput=()=>{
      known.value=''
      refreshClass()
    }
  }
  const stats=row()
  const choice=control(stats,'Clase','select')
  const credits=control(stats,'CV disponibles')
  credits.type='number'
  credits.min='0'
  credits.step='1'
  credits.required=true
  credits.value=display(doc.cv??0)
  const preview=element(container,'p')
  preview.className='preview'
  choice.onchange=()=>preview.textContent=profiles.classes[choice.value]?.join('  ·  ')||''
  function refreshClass(selected=choice.value){
    choice.replaceChildren(new Option('Sin clase',''))
    for(const name of Object.keys(profiles.classes).sort((a,b)=>a.localeCompare(b,'es'))){
      if(name!==profiles.exclusive||(user?.value??player.user)===profiles.owner)
        choice.add(new Option(name,name))
    }
    choice.value=selected||''
    if(choice.selectedIndex<0) choice.selectedIndex=0
    choice.onchange()
  }
  refreshClass(doc.class==='Ninja Akatsuki'?profiles.exclusive:doc.class)
  const honor=control(container,'Título equipado','select')
  honor.add(new Option('Sin título',''))
  for(const name of Object.keys(profiles.titles)) honor.add(new Option(name,name))
  honor.value=doc.battle_title||''
  const achievement=element(container,'p')
  achievement.className='preview'
  honor.onchange=()=>achievement.textContent=honor.value?'Logro · '+profiles.titles[honor.value]:''
  honor.onchange()
  const moves=[0,1].map(i=>{
    const input=control(container,i?'Segundo movimiento':'Movimiento principal')
    input.placeholder=i?'Opcional':'Ej. Golpe de suerte'
    input.value=doc.moves?.[i]||''
    const count=element(input.parentElement,'span')
    count.className='meter'
    input.oninput=()=>{
      const len=Array.from(input.value.trim()).length
      count.textContent=len+' / 60'
      input.setCustomValidity(len>60?'Máximo 60 caracteres.':'')
    }
    input.oninput()
    return input
  })
  element(container,'p','Deja ambos vacíos para quitar la firma. Como administrador puedes asignar títulos sin el logro y un segundo movimiento antes del nivel 50.')
  fields.push(()=>{
    if(!current){
      if(![user,scope].every(input=>/^[1-9][0-9]*$/.test(input.value)))
        throw new ProfileError('Completa ambos IDs o selecciona un jugador del historial.')
      doc._id=type.value+':'+scope.value+':user:'+user.value
    }
    if(!/^[0-9]+$/.test(credits.value)) throw new ProfileError('Los CV deben ser un número entero positivo o cero.')
    const names=moves.map(input=>input.value.trim())
    if(!names[0]&&names[1]) throw new ProfileError('Completa primero el movimiento principal.')
    if(names.some(name=>Array.from(name).length>60)) throw new ProfileError('Usa hasta 60 caracteres por movimiento.')
    doc.moves=names.filter(Boolean)
    if(display(doc.cv)!==credits.value) doc.cv={$numberLong:credits.value}
    if(choice.value) doc.class=choice.value
    else delete doc.class
    if(honor.value) doc.battle_title=honor.value
    else delete doc.battle_title
  })
}
navigate()
