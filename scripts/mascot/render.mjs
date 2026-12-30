import {spawn} from 'child_process';import fs from 'fs';
// Render con cú ra PNG nền trong: node render.mjs <kích thước> <khử răng cưa> <tên> <dáng...>, ví dụ: node render.mjs 1280 4 owl 0 1 2 3 4 5 6 7 8 9
// Dáng: 0 vẫy cánh, 1 buồn ngủ, 2 mừng, 3 che mắt, 4 đọc sách, 5 nhìn trộm, 6 ngủ, 7 8 9 tung hứng (cánh trái cao, ngang nhau, cánh phải cao), 10 11 soi kính lúp (trước mắt, hạ xuống), 12 13 14 gõ phím (hai cánh nhấc, đập trái, đập phải)
// Dáng "gaze": một ảnh gồm 9 cột x 5 hàng, cột là đầu và mắt quay từ trái sang phải, hàng là từ ngước lên tới cúi xuống
const [,,S,AA,out,...poses]=process.argv,port=9400+Math.floor(Math.random()*90),frag=fs.readFileSync('owl.frag','utf8');
const c=spawn('google-chrome',['--headless=new','--use-angle=gl-egl','--ignore-gpu-blocklist','--enable-unsafe-swiftshader','--remote-debugging-port='+port,'--user-data-dir='+(process.env.TMPDIR||'/tmp')+'/owl-prof'+port,'about:blank'],{stdio:'ignore'});
const w=ms=>new Promise(r=>setTimeout(r,ms));try{
let t;for(let i=0;i<60&&!t;i++){await w(200);try{t=(await(await fetch(`http://127.0.0.1:${port}/json`)).json()).find(x=>x.type=='page')}catch{}}
const s=new WebSocket(t.webSocketDebuggerUrl);await new Promise(r=>s.onopen=r);let n=0;const p={};s.onmessage=e=>{const m=JSON.parse(e.data);if(m.id)p[m.id](m.result)};
const ev=x=>new Promise(r=>{p[++n]=r;s.send(JSON.stringify({id:n,method:'Runtime.evaluate',params:{expression:x,returnByValue:true,awaitPromise:true}}))});
for(const pose of poses){const t0=Date.now();const [cols,rows]=pose=='gaze'?[9,5]:[1,1];const r=await ev(`(async()=>{const S=${S},T=${S/Math.ceil(S/128)};const c=document.createElement('canvas');c.width=c.height=T;const g=c.getContext('webgl2',{alpha:true,premultipliedAlpha:true,preserveDrawingBuffer:true});
const mk=(k,src)=>{const h=g.createShader(k);g.shaderSource(h,src);g.compileShader(h);if(!g.getShaderParameter(h,g.COMPILE_STATUS))throw g.getShaderInfoLog(h);return h};
const P=g.createProgram();g.attachShader(P,mk(g.VERTEX_SHADER,'#version 300 es\\nvoid main(){vec2 p=vec2(gl_VertexID==1?3:-1,gl_VertexID==2?3:-1);gl_Position=vec4(p,0,1);}'));g.attachShader(P,mk(g.FRAGMENT_SHADER,${JSON.stringify(frag)}));g.linkProgram(P);if(!g.getProgramParameter(P,g.LINK_STATUS))throw g.getProgramInfoLog(P);g.useProgram(P);g.bindVertexArray(g.createVertexArray());
const u=n=>g.getUniformLocation(P,n);g.uniform2f(u('res'),S,S);g.uniform1i(u('pose'),${pose=='gaze'?0:pose});g.uniform1i(u('AA'),${AA});g.viewport(0,0,T,T);
const o=document.createElement('canvas');o.width=S*${cols};o.height=S*${rows};const x=o.getContext('2d');
for(let row=0;row<${rows};row++)for(let col=0;col<${cols};col++){g.uniform2f(u('gaze'),${cols}>1?col/4-1:0,${rows}>1?1-row/2:0);
for(let y=0;y<S;y+=T)for(let i=0;i<S;i+=T){g.uniform2f(u('off'),i,y);g.clearColor(0,0,0,0);g.clear(g.COLOR_BUFFER_BIT);g.drawArrays(g.TRIANGLES,0,3);g.finish();x.drawImage(c,col*S+i,row*S+S-y-T);await new Promise(r=>setTimeout(r))}}
const d=g.getExtension('WEBGL_debug_renderer_info');return [d&&g.getParameter(d.UNMASKED_RENDERER_WEBGL),o.toDataURL('image/png')]})()`);
if(r.exceptionDetails){console.log('ERR',JSON.stringify(r.exceptionDetails.exception).slice(0,900));break}
fs.writeFileSync(`${out}-${pose}.png`,Buffer.from(r.result.value[1].split(',')[1],'base64'));console.log(out,pose,r.result.value[0],Date.now()-t0,'ms')}
}finally{c.kill()}process.exit()
