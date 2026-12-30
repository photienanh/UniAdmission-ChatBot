#version 300 es
precision highp float;
// gaze: hướng nhìn của đầu và mắt, mỗi chiều từ -1 tới 1
uniform vec2 res; uniform vec2 off; uniform int pose; uniform int AA; uniform vec2 gaze; out vec4 o;
float h31(vec3 p){p=fract(p*.1031);p+=dot(p,p.zyx+31.32);return fract((p.x+p.y)*p.z);}
float ns(vec3 p){vec3 i=floor(p),f=fract(p);f=f*f*(3.-2.*f);
 return mix(mix(mix(h31(i),h31(i+vec3(1,0,0)),f.x),mix(h31(i+vec3(0,1,0)),h31(i+vec3(1,1,0)),f.x),f.y),mix(mix(h31(i+vec3(0,0,1)),h31(i+vec3(1,0,1)),f.x),mix(h31(i+vec3(0,1,1)),h31(i+vec3(1,1,1)),f.x),f.y),f.z);}
mat2 R(float a){float c=cos(a),s=sin(a);return mat2(c,-s,s,c);}
float el(vec3 p,vec3 r){float a=length(p/r),b=length(p/(r*r));return a*(a-1.)/b;}
float sm(float a,float b,float k){float h=max(k-abs(a-b),0.)/k;return min(a,b)-h*h*k*.25;}
float cone(vec3 p,vec3 a,vec3 b,float r1,float r2){vec3 q=p-a,d=b-a;float t=clamp(dot(q,d)/dot(d,d),0.,1.);return length(q-d*t)-mix(r1,r2,t);}
float box(vec3 p,vec3 b,float r){vec3 q=abs(p)-b+r;return length(max(q,0.))+min(max(q.x,max(q.y,q.z)),0.)-r;}
float cyl(vec3 p,float r,float h,float k){vec2 d=abs(vec2(length(p.xz),p.y))-vec2(r,h)+k;return min(max(d.x,d.y),0.)+length(max(d,0.))-k;}
// dáng 10, 11: soi kính lúp (trước mắt, hạ xuống), dáng 12, 13, 14: gõ phím (hai cánh nhấc, đập trái, đập phải)
vec2 look(){return pose==11?vec2(-.60,-.62):pose>11?vec2(0,-.42):gaze;}
vec3 lensAt(){return pose==10?vec3(-.27,.40,1.04):vec3(-.60,-.10,1.04);}
const vec3 LN=vec3(-.195,.05,.979);
const vec3 LD=vec3(-.40,-.916,-.033);
vec3 headSpace(vec3 p){float t=pose==1||pose==6?.16:pose==2?-.07:pose==3?.03:-.05;p.y-=.1;p.xy=R(t)*p.xy;vec2 g=look();p.xz=R(-g.x*.52)*p.xz;p.yz=R(-g.y*.30)*p.yz;p.y+=.1;return p;}
// Lông trên đầu quay theo đầu
vec3 furSpace(vec3 p){vec3 h=headSpace(p);return h.y>.02?h:p;}
float wing(vec3 p,float up){ // gốc cánh ở vai, trục -y hướng xuống
 float a=mix(.30,2.45,up);p.xy=R(a)*p.xy;
 float d=el(p-vec3(0,-.30,0),vec3(.17,.36,.15));
 d=sm(d,cone(p,vec3(-.07,-.42,.02),vec3(-.13,-.66,.02),.09,.055),.06);
 d=sm(d,cone(p,vec3(.0,-.45,.02),vec3(.0,-.74,.02),.09,.06),.05);
 d=sm(d,cone(p,vec3(.07,-.42,.02),vec3(.13,-.64,.02),.09,.055),.06);
 return d;}
vec3 capSpace(vec3 h){h-=vec3(.03,1.0,.02);h.xy=R(-.10)*h.xy;h.yz=R(-.20)*h.yz;return h;}
vec2 U(vec2 a,vec2 b){return a.x<b.x?a:b;}
// dáng 3: hai cánh che mắt, dáng 4: hai cánh ôm sách, dáng 5: hạ một cánh để nhìn trộm
float arms(vec3 p){vec3 q=vec3(abs(p.x),p.yz),a=vec3(.50,-.08,.10);
 vec3 b=vec3(.64,.10,.50),c=vec3(.23,.38,.80);
 if(pose==4){b=vec3(.64,-.34,.42);c=vec3(.44,-.30,.74);}
 if(pose>6&&pose<10){float y=pose==8?-.04:(pose==7)==(p.x<0.)?.14:-.20;b=vec3(.68,-.26,.38);c=vec3(.52,y,.64);} // dáng 7, 8, 9: tung hứng
 if(pose==10||pose==11){c=(lensAt()+LD*.55)*vec3(-1,1,1)+vec3(0,0,-.05);b=vec3(.72,-.30,.50);}
 if(pose>11){float y=(pose==13&&p.x<0.)||(pose==14&&p.x>0.)?-.27:-.06;b=vec3(.68,-.28,.42);c=vec3(.33,y,.86);}
 if(pose==5&&p.x>0.){b=vec3(.66,-.16,.46);c=vec3(.38,-.10,.76);}
 float d=sm(cone(q,a,b,.17,.15),cone(q,b,c,.15,.15),.10);
 if(pose!=4)for(int i=0;i<3;i++)d=sm(d,cone(q,c,c+(pose>11?vec3(-.11+.10*float(i),-.07,.15):vec3(-.12+.115*float(i),.22-.03*abs(float(i)-1.),-.03)),.12,.065),.05);
 return d;}
float wings(vec3 p){if((pose==10||pose==11)&&p.x>0.)return wing(vec3(p.x-.50,p.y+.02,p.z-.10),0.);if(pose>2&&pose!=6)return arms(p);
 float upR=pose==1||pose==6?0.:1.,upL=pose==2?1.:0.;
 return min(wing(vec3(p.x-.50,p.y+.02,p.z-.10),upR),wing(vec3(-p.x-.50,p.y+.02,p.z-.10),upL));}
// lớp có lông: 1 = lông xanh, 2 = mặt kem
vec2 fur(vec3 p){
 vec3 h=headSpace(p);
 float head=el(h-vec3(0,.42,0),vec3(.70,.56,.56));
 vec3 s=vec3(abs(h.x),h.yz);
 head=sm(head,cone(s,vec3(.42,.66,.0),vec3(.68,.98,-.02),.22,.05),.18);
 float body=el(p-vec3(0,-.34,-.01),vec3(.58,.62,.50));
 float d=sm(head,body,.16);
 d=sm(d,wings(p),.05);
 float disc=el(s-vec3(.235,.40,.33),vec3(.325,.33,.26));
 return U(vec2(d,1),vec2(disc,2));}
vec2 solid(vec3 p){
 vec3 h=headSpace(p),s=vec3(abs(h.x),h.yz);vec2 r=vec2(9,0);
 if(pose==4){vec3 k=vec3(abs(p.x),p.y+.33,p.z-.80);k.yz=R(.22)*k.yz;k.xz=R(.38)*k.xz;
  r=U(r,vec2(box(k-vec3(.21,0,.03),vec3(.215,.215,.016),.012),6));r=U(r,vec2(box(k-vec3(.20,.012,-.012),vec3(.195,.212,.030),.012),7));}
 if(pose==10||pose==11){vec3 q=p-lensAt();float k=dot(q,LN);
  r=U(r,vec2(length(vec2(length(q-LN*k)-.285,k))-.036,6));
  r=U(r,vec2(cone(q,LD*.31,LD*.38,.030,.030),6));r=U(r,vec2(cone(q,LD*.40,LD*.80,.045,.058),5));}
 if(pose>11){vec3 k=p-vec3(0,-.45,.88);k.yz=R(.6)*k.yz;r=U(r,vec2(box(k,vec3(.50,.045,.235),.035),5));
  vec2 g=vec2(clamp(floor(k.x/.128+.5),-3.,3.),clamp(floor(k.z/.128+.5),-1.,1.));
  vec3 q=k-vec3(g.x*.128,.055,g.y*.128);float hot=mod(g.x*2.+g.y*3.+20.,7.);
  r=U(r,vec2(box(q,vec3(.050,.032,.050),.016),hot<1.5?6:7));}
 if(pose==2||pose==6){if(pose==6)s.y=.90-s.y;vec3 e=s-vec3(.235,.35,.655);float a=atan(e.x,e.y);a=clamp(a,-1.15,1.15);r=U(r,vec2(length(e-vec3(sin(a)*.125,cos(a)*.125,-.035*abs(a)))-.028,3));}
 else r=U(r,vec2(el(s-vec3(.235,.415,.565),vec3(.200,.208,.092)),3));
 vec3 b=h-vec3(0,.29,.65);b.yz=R(.25)*b.yz;
 float bk=sm(el(b,vec3(.085,.075,.085)),cone(b,vec3(0,-.02,.03),vec3(0,-.12,.03),.055,.015),.05);
 r=U(r,vec2(bk,4));
 vec3 t=vec3(abs(p.x)-.23,p.y+.93,p.z-.20);
 float ft=cone(t,vec3(0,.02,-.05),vec3(0,-.02,.17),.075,.065);
 ft=sm(ft,cone(t,vec3(0,.02,-.05),vec3(.12,-.02,.12),.07,.06),.03);
 ft=sm(ft,cone(t,vec3(0,.02,-.05),vec3(-.12,-.02,.12),.07,.06),.03);
 r=U(r,vec2(ft,4));
 vec3 c=capSpace(h);
 float cap=cyl(c-vec3(0,.02,0),.36,.11,.03);
 vec3 q=c-vec3(0,.16,0);q.xz=R(.785)*q.xz;
 cap=min(cap,box(q,vec3(.44,.026,.44),.02));
 if(cap<.03)cap-=.004*ns(p*70.);
 r=U(r,vec2(cap,5));
 float ts=min(length((c-vec3(0,.195,0))*vec3(1,1.6,1))-.045,cone(c,vec3(0,.195,0),vec3(.33,.195,.36),.014,.014));
 ts=min(ts,cone(c,vec3(.33,.195,.36),vec3(.37,-.03,.42),.014,.014));
 ts=min(ts,cone(c,vec3(.37,-.03,.42),vec3(.38,-.19,.44),.030,.052));
 return U(r,vec2(ts,6));}
vec2 map(vec3 p){vec2 f=fur(p);f.x-=.028;return U(f,solid(p));}
vec3 lin(vec3 c){return pow(c,vec3(2.2));}
vec3 albedo(vec3 p,float id){
 vec3 h=headSpace(p);vec3 s=vec3(abs(h.x),h.yz);
 vec3 blue=lin(vec3(.20,.50,.93)),deep=lin(vec3(.09,.29,.70)),cream=lin(vec3(1.,.945,.85)),yel=lin(vec3(.99,.72,.16));
 if(id<1.5){
  vec3 c=mix(blue,deep,smoothstep(.70,1.0,h.y)*.7);
  c=mix(c,deep,smoothstep(.06,-.02,wings(p))*.95);
  c*=.90+.2*ns(p*9.);
  float e=length(vec2(p.x/.40,(p.y+.42)/.44));
  float m=(1.-smoothstep(.93,1.0,e+(.05*ns(p*30.)-.025)))*step(0.,p.z);if(pose>9)m*=smoothstep(.02,.07,wings(p));
  vec2 g=vec2(p.x/.20,(p.y+.42)/.155);g.x+=mod(floor(g.y),2.)*.5;vec2 f=vec2(fract(g.x)-.5,fract(g.y));
  float mark=(1.-smoothstep(.10,.20,abs(f.y-.35-abs(f.x))))*step(abs(f.x),.30)*step(e,.84);
  return mix(c,mix(cream,lin(vec3(.52,.72,.97)),mark),m);}
 if(id<2.5){float bl=1.-smoothstep(.04,.13,length((s.xy-vec2(.40,.235))*vec2(1,1.35)));
  float rim=smoothstep(.24,.34,length(s.xy-vec2(.235,.40)));
  return mix(mix(cream,lin(vec3(.86,.90,.97)),rim*.5),lin(vec3(1.,.62,.52)),bl*.65);}
 if(id<3.5){vec2 e=s.xy-vec2(.235,.415);vec2 e2=h.xy-vec2(sign(h.x)*.235,.415);
  if(pose==2||pose==6){return lin(vec3(.05,.10,.2));}
  if(pose==1&&e.y>.075-e.x*.45)return mix(blue,deep,.35);
  if(pose==4)e2.y+=.045;if(pose==5)e2.x-=.045;if(pose>6&&pose<10)e2.y-=.045;e2-=look()*vec2(.062,.058);float r=length(e2-vec2(0,pose==1?-.03:0.));vec3 c=mix(lin(vec3(.03,.07,.15)),yel,smoothstep(.140,.147,r)*(1.-smoothstep(.174,.181,r)));
  c=mix(c,vec3(1),1.-smoothstep(.044,.050,length(e2-vec2(-.05,pose==1?-.01:.058))));
  return mix(c,vec3(1),1.-smoothstep(.019,.024,length(e2-vec2(.055,pose==1?-.10:-.062))));}
 if(id<4.5)return lin(vec3(.98,.62,.16));
 if(id<5.5)return lin(vec3(.075,.17,.36));
 if(id>6.5)return cream;
 return yel;}
vec3 nrm(vec3 p,float e){vec2 k=vec2(1,-1);return normalize(k.xyy*map(p+k.xyy*e).x+k.yyx*map(p+k.yyx*e).x+k.yxy*map(p+k.yxy*e).x+k.xxx*map(p+k.xxx*e).x);}
float shadow(vec3 p,vec3 l){float r=1.,t=.04;for(int i=0;i<26;i++){float d=map(p+l*t).x;r=min(r,9.*d/t);t+=clamp(d,.03,.14);if(r<.01||t>2.4)break;}r=clamp(r,0.,1.);return r*r*(3.-2.*r);}
float ao(vec3 p,vec3 n){float a=0.,w=1.;for(int i=1;i<6;i++){float t=.055*float(i);a+=(t-map(p+n*t).x)*w;w*=.72;}return clamp(1.-1.5*a,0.,1.);}
vec3 lightUp(vec3 al,vec3 p,vec3 n,vec3 rd,float a,float sh,float oc,float id){
 vec3 L=normalize(vec3(-.55,.85,.80));L.xz=R(a)*L.xz;bool soft=id<2.5||id==5.;
 float nl=dot(n,L),df=soft?smoothstep(-.45,1.,nl):max(nl,0.),fr=pow(clamp(1.+dot(n,rd),0.,1.),3.);
 vec3 c=al*(vec3(1.,.96,.90)*1.55*df*mix(.40,1.,sh)+oc*mix(vec3(.46,.40,.40),vec3(.62,.70,.86),n.y*.5+.5)*.72);
 vec3 L2=normalize(vec3(.9,.35,-.6));L2.xz=R(a)*L2.xz;c+=al*vec3(.75,.88,1.)*max(dot(n,L2),0.)*.9;
 if(soft)c+=(al*.8+.02)*fr*.7;
 vec3 H=normalize(L-rd);if(id==3.)c+=pow(max(dot(n,H),0.),120.)*.5;if(id==4.)c+=pow(max(dot(n,H),0.),14.)*.06;
 return c;}
vec3 nf(vec3 p){vec2 k=vec2(1,-1)*.004;return normalize(k.xyy*fur(p+k.xyy).x+k.yyx*fur(p+k.yyx).x+k.yxy*fur(p+k.yxy).x+k.xxx*fur(p+k.xxx).x);}
vec4 shot(vec2 uv){
 float a=-.20;vec3 ro=vec3(0,.42,6.2),rd=normalize(vec3(uv*1.44+vec2(0,.05),-6.2));rd.yz=R(.055)*rd.yz;
 ro.xz=R(a)*ro.xz;rd.xz=R(a)*rd.xz;
 vec3 L=normalize(vec3(-.55,.85,.80));L.xz=R(a)*L.xz;
 float t=4.6;vec4 acc=vec4(0);float sh=1.,oc=1.;bool in_=false;
 // Kính lúp: tia đi qua mặt kính thì bẻ vào tâm, vật phía sau to lên
 float tl=1e3;vec3 lc=lensAt();if(pose==10||pose==11){float k=dot(lc-ro,LN)/dot(rd,LN);if(length(ro+rd*k-lc)<.285)tl=k;}
 for(int i=0;i<210;i++){
  vec3 p=ro+rd*t;vec2 f=fur(p),s=solid(p);float len=f.y<1.5?.085:.045;
  if(s.x<.0012){vec3 n=nrm(p,.0015);acc+=(1.-acc.a)*vec4(lightUp(albedo(p,s.y),p,n,rd,a,shadow(p+n*.012,L),ao(p,n),s.y),1);break;}
  if(f.x<len){
   vec3 n=nf(p);
   if(!in_){in_=true;sh=shadow(p+n*.05,L);oc=ao(p,n);}
   float h=clamp(f.x/len,0.,1.);
   vec3 dir=normalize(n+vec3(0,-.95,.0)+.35*(vec3(ns(p*7.),ns(p*7.+9.),ns(p*7.+19.))-.5));
   vec3 q=p-dir*f.x*1.15;
   vec3 fq=furSpace(q);float st=ns(fq*62.)*.62+ns(fq*130.)*.38;
   float dn=smoothstep(h*.62+.16,h*.62+.34,st)*(1.-smoothstep(.8,1.,h));
   if(f.x<.004)dn=1.;
   float al=f.x<.004?1.:dn*.42;
   if(al>.004){vec3 c=lightUp(albedo(q,f.y)*mix(.50,1.16,smoothstep(0.,.75,h))*(.86+.28*st),p,n,rd,a,sh,oc,f.y);acc+=(1.-acc.a)*vec4(c,1)*al;}
   if(acc.a>.985)break;
   t+=min(len/16.,max(s.x*.8,.001));
  }else{in_=false;t+=min((f.x-len*.92)*.85,s.x*.85);}
  if(t>=tl){t=tl;tl=1e3;vec3 P=ro+rd*t,q=P-lc;rd=normalize(rd-q*.62);ro=P-rd*t;
   vec2 e=vec2(q.x,q.y);float shine=smoothstep(.022,.010,abs(length(e)-.215))*smoothstep(.55,.75,dot(normalize(e),normalize(vec2(-.7,.75))));
   shine=max(shine,smoothstep(.030,.020,length(e-vec2(.13,-.15))));
   acc+=(1.-acc.a)*vec4(vec3(.80,.92,1.05),1)*(.05+.80*shine);}
  if(t>7.8)break;}
 if(acc.a<.004)return vec4(0);
 vec3 c=acc.rgb/acc.a*.92;c=(c*(1.+c*.12))/(1.+c*.62)*1.22;
 return vec4(pow(clamp(c,0.,1.),vec3(1./2.2)),1)*acc.a;}
void main(){vec4 s=vec4(0);for(int i=0;i<AA;i++)for(int j=0;j<AA;j++){vec2 f=gl_FragCoord.xy+off+(vec2(i,j)+.5)/float(AA)-.5;s+=shot((2.*f-res)/res.y);}s/=float(AA*AA);o=s;}
