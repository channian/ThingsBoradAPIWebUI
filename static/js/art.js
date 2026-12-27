// 只提供內建圖示，不將 API 回傳的文字插入 SVG。
window.KisArt = (() => {
const lines={
 logout:'M10 3H4v18h6M9 12h12m-5-5 5 5-5 5',key:'M13 12a5.5 5.5 0 1 0-2-2l-9 9v3h4v-3h3v-3Z M17 6h.1',
 search:'M17 17l5 5 M3 10.5a7.5 7.5 0 1 0 15 0 7.5 7.5 0 1 0-15 0',
 moon:'M20.8 14A9 9 0 0 1 10 3.2 9 9 0 1 0 20.8 14Z',
 sun:'M17 12a5 5 0 1 1-10 0 5 5 0 0 1 10 0 M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M5 19l1.5-1.5m11-11L19 5',
 down:'m6 9 6 6 6-6',right:'m9 6 6 6-6 6',arrow:'M3 12h17m-6-6 6 6-6 6',
 upload:'M12 16V3m-5 5 5-5 5 5M4 14v6h16v-6',trash:'M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15m-8 4v7m4-7v7',
 close:'M6 6l12 12M6 18 18 6',plus:'M12 4v16M4 12h16',
 sync:'M3 11a9 9 0 0 1 15-6l3 3m0-6v6h-6M21 13a9 9 0 0 1-15 6l-3-3m0 6v-6h6',
 clock:'M21 12a9 9 0 1 0-18 0 9 9 0 0 0 18 0 M12 7v5l3 2',
 blank:'M3 5h18v14H3ZM3 10h18M9 10v9',check:'m4 12 5 5L20 6',
 tree:'M8 3h8v5H8zM2 16h7v5H2zM15 16h7v5h-7zM12 8v4m-7 4v-4h14v4',
 list:'M9 6h12M9 12h12M9 18h12M3 5l1 1 2-2M3 11l1 1 2-2M3 17l1 1 2-2',
 history:'M3 10A9 9 0 1 1 4.5 17M3 4v6h6M12 7v5l3 2',
 user:'M16 8a4 4 0 1 0-8 0 4 4 0 0 0 8 0M4 21v-2a8 6 0 0 1 16 0v2',
 tune:'M4 7h7m4 0h5M4 17h3m4 0h9M11 5h4v4h-4zM7 15h4v4H7z',
 filter:'M3 4h18l-7 9v6l-4 2v-8Z',file:'M5 3h9l5 5v13H5ZM14 3v6h5m-10 4h6m-6 4h4',
 expand:'M8 3H3v5M16 3h5v5M3 16v5h5m8 0h5v-5'
}
const icon=(k,n=18)=>`<svg width="${n}" height="${n}" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="${lines[k]}"/></svg>`
// 四層等角圖，設備類型與信號分色
const face=(d,f='var(--porcelain)',w=1.15)=>`<path d="${d}" fill="${f}" stroke-width="${w}"/>`
const cut=(d,a=.22)=>`<path d="${d}" fill="currentColor" fill-opacity="${a}" stroke="none"/>`
const wire=(d,w=1.05)=>face(d,'none',w)
const lamp=(x,y,r=1.45)=>`<circle class="svg-signal" cx="${x}" cy="${y}" r="${r}" stroke="var(--porcelain)" stroke-width=".45"/>`
function block(x,y,a,b,h){
 const top=`M${x} ${y}l${a} ${a/2} ${b} ${-b/2} ${-a} ${-a/2}Z`
 return face(`M${x} ${y}v${h}l${a} ${a/2} ${b} ${-b/2}v-${h}l-${a} -${a/2}Z`)+cut(`M${x} ${y}v${h}l${a} ${a/2}v-${h}Z`,.15)+cut(`M${x+a} ${y+a/2}v${h}l${b} ${-b/2}v-${h}Z`,.4)+wire(top)+wire(`M${x+a} ${y+a/2}v${h}`)
}
const tile=block(2,31,22,22,3)
const rack=(y)=>block(6,y,20,16,7)+wire(`M9 ${y+3.5}l8 4m-8-2 6 3m14 -1 10-5`,.85)+lamp(22,y+11.4,1.2)
function chimney(x,y,h){
 return face(`M${x} ${y}l1 -${h}q2-1 4 0l1 ${h}q-3 2-6 0Z`)+cut(`M${x+3} ${y+1}v-${h+1}h2l1 ${h}Z`,.3)+`<path stroke="var(--signal)" stroke-width="1.8" d="M${x+1.1} ${y-h+3}h3.8m-4.1 3h4.4"/>`
}
function art(k){
 let g=tile
 if(k==='plant'||k==='yard'){
  g+=chimney(17,22,18)+chimney(25,19,k==='yard'?12:17)+block(21,17,12,9,13)
  g+=wire('M35 19l5-2.5M35 22l5-2.5M35 25l5-2.5',1.6)
  g+=block(5,23,18,13,10)
  for(let i=0;i<3;i++){
   let x=5+i*6,y=23+i*3
   g+=face(`M${x} ${y}v-5l6 8Z`)+face(`M${x} ${y-5}l13-6.5 6 8-13 6.5Z`,'var(--tint)')
   g+=wire(`M${x+2} ${y+3.5}l2 1m-2 2 2 1`,1.5)
  }
  g+=face('M26 40.5v-7l7-3.5v7Z','currentColor')+wire('M28 34l3-1.5m-3 4 3-1.5',.75).replace('none','none" stroke="var(--porcelain)')+lamp(38,29)
 }else if(k==='rack'){
  g+=rack(24)+rack(15)+rack(6)+cut('M11 6l11-5.5 14 7-11 5.5Z',.12)+wire('M16 6l7-3.5m-4 5 7-3.5m-4 5 7-3.5',.85)
 }else if(k==='job'){
  g+=block(8,15,15,16,18)+block(9,10,15,15,4)+wire('M12 20l7 3.5m-7 0 7 3.5m-7 0 7 3.5',1.45)+lamp(17,33)
  g+=`<g transform="translate(33 27) skewY(-24)">`+face('M-3-12h6l.8 3 2.7 1.3 3-1 3 5-2.6 2v3.4l2.6 2-3 5-3-1L3.8 9 3 12h-6l-.8-3-2.7-1.3-3 1-3-5 2.6-2v-3.4l-2.6-2 3-5 3 1L-3.8-9Z','var(--tint)')+'<circle r="6" fill="var(--porcelain)"/>'+lamp(0,0,3.4)+'</g>'
 }else{
  for (let y of [26,17,8]) g+=face(`M9 ${y}v8a15 6 0 0 0 30 0v-8Z`)+cut(`M9 ${y}v8a15 6 0 0 0 30 0v-8Z`,.25)+cut(`M29 ${y}v13l7-2v-11Z`,.2)+`<ellipse cx="24" cy="${y}" rx="15" ry="6" fill="var(--porcelain)" />`+lamp(15,y+8,1.25)
  g+='<ellipse cx="24" cy="8" rx="10.5" ry="3.3" fill="var(--tint)" stroke-width=".8"/>'
 }
 return `<svg class="emblem ${k}" aria-hidden="true" viewBox="0 0 48 48" fill="none" stroke="currentColor" stroke-linejoin="round" stroke-linecap="round">${g}</svg>`
}

return {icon,art,tile,block,face,cut,wire,lamp}
})()
