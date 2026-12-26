// Small SDF path tracer: orthographic, front-on app icon. usage: rt scene(1-4) res spp out.raw [small]
// build: clang++ -std=c++17 -O3 -ffast-math -march=native; output is premultiplied linear float RGBA
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <vector>
#include <thread>
#include <atomic>
#include <algorithm>
using namespace std; typedef float F;
struct V{F x,y,z;}; 
static V operator+(V a,V b){return{a.x+b.x,a.y+b.y,a.z+b.z};} static V operator-(V a,V b){return{a.x-b.x,a.y-b.y,a.z-b.z};}
static V operator*(V a,F s){return{a.x*s,a.y*s,a.z*s};} static V operator*(V a,V b){return{a.x*b.x,a.y*b.y,a.z*b.z};}
static F dot(V a,V b){return a.x*b.x+a.y*b.y+a.z*b.z;} static V norm(V a){return a*(1/sqrtf(dot(a,a)));}
static V cross(V a,V b){return{a.y*b.z-a.z*b.y,a.z*b.x-a.x*b.z,a.x*b.y-a.y*b.x};}
static F clampf(F x,F a,F b){return x<a?a:x>b?b:x;} static F sst(F a,F b,F x){x=clampf((x-a)/(b-a),0,1);return x*x*(3-2*x);}
static F mixf(F a,F b,F t){return a+(b-a)*t;} static V mix(V a,V b,F t){return a*(1-t)+b*t;}
static double AL[16];struct R{uint64_t s;uint32_t rot[16];int i=0,k=0;F operator()(){if(k<16){double x=rot[k]/4294967296.0+i*AL[k];k++;x-=floor(x);return min((F)x,.9999999f);}return raw();}F raw(){s^=s<<13;s^=s>>7;s^=s<<17;return (F)((s>>40)*(1.0/16777216.0));}};
int SC; F K=1; bool SM=false;
// ---- 2D fields
const int N=1200; const F EXT=1.25f;
struct Grid{vector<F>g; F at(F x,F y)const{ // quadratic B-spline, C1
  F u=clampf((x+EXT)/(2*EXT)*(N-1),1,N-3),v=clampf((y+EXT)/(2*EXT)*(N-1),1,N-3);int i=(int)(u+.5f),j=(int)(v+.5f);F a=u-i,b=v-j;
  F wx[3]={.5f*(.5f-a)*(.5f-a),.75f-a*a,.5f*(.5f+a)*(.5f+a)},wy[3]={.5f*(.5f-b)*(.5f-b),.75f-b*b,.5f*(.5f+b)*(.5f+b)};
  F r=0;for(int q=0;q<3;q++)for(int p=0;p<3;p++)r+=wx[p]*wy[q]*g[(j+q-1)*N+i+p-1];return r;}};
Grid W,S; // wave distance; signed distance to extended curve (neg = below)
struct P2{F x,y;};
static P2 px(F x,F y){return{(x-128)/128,(128-y)/128};}
static void bez(vector<P2>&o,const F*c){for(int i=0;i<=60;i++){F t=i/60.f,u=1-t;F a=u*u*u,b=3*u*u*t,d=3*u*t*t,e=t*t*t;o.push_back(px(a*c[0]+b*c[2]+d*c[4]+e*c[6],a*c[1]+b*c[3]+d*c[5]+e*c[7]));}}
static F segd(P2 p,P2 a,P2 b){F dx=b.x-a.x,dy=b.y-a.y,l=dx*dx+dy*dy;F t=l>0?clampf(((p.x-a.x)*dx+(p.y-a.y)*dy)/l,0,1):0;return hypotf(p.x-a.x-t*dx,p.y-a.y-t*dy);}
template<class Fn>static void par(int n,Fn f){atomic<int>k{0};vector<thread>t;for(unsigned c=0;c<thread::hardware_concurrency();c++)t.emplace_back([&]{int i;while((i=k++)<n)f(i);});for(auto&x:t)x.join();}
P2 DOT;
static void build(){
  const F B[4][8]={{40,139,57,128,66,77,91,77},{91,77,119,77,115,164,143,164},{143,164,169,164,164,97,190,97},{190,97,209,97,212,120,217,139}};
  vector<P2>w,e;for(auto&b:B)bez(w,b);
  const F L[8]={-60,160,-20,160,14,156,40,139},Rr[8]={217,139,223,162,250,176,330,176};bez(e,L);for(auto&b:B)bez(e,b);bez(e,Rr);
  DOT=px(143,164);W.g.resize(N*N);S.g.resize(N*N);
  par(N,[&](int j){for(int i=0;i<N;i++){P2 p{-EXT+2*EXT*i/(N-1),-EXT+2*EXT*j/(N-1)};F d=9,s=9;for(size_t k=1;k<w.size();k++)d=min(d,segd(p,w[k-1],w[k]));
    F fy=0;for(size_t k=1;k<e.size();k++){s=min(s,segd(p,e[k-1],e[k]));if(e[k-1].x<=p.x&&p.x<e[k].x)fy=mixf(e[k-1].y,e[k].y,(p.x-e[k-1].x)/(e[k].x-e[k-1].x));}
    W.g[j*N+i]=d;S.g[j*N+i]=p.y>fy?s:-s;}});
}
// ---- materials
struct M{V c;F metal,rough,coat,coatR;};
static V hex(int h){auto f=[](int c){F x=c/255.f;return x<=.04045f?x/12.92f:powf((x+.055f)/1.055f,2.4f);};return{f(h>>16&255),f(h>>8&255),f(h&255)};}
M MT[12];
// ---- scene
static F foot(F x,F y){const F r=.50f,p=2.45f;F qx=fabsf(x)-(1-r),qy=fabsf(y)-(1-r);F ax=max(qx,0.f),ay=max(qy,0.f);F l=(ax>0&&ay>0)?powf(powf(ax,p)+powf(ay,p),1/p):ax+ay;return l+min(max(qx,qy),0.f)-r;}
static F slab(F d2,F z,F top,F h,F r){F a=d2+r,b=fabsf(z-top+h)-h+r;F ax=max(a,0.f),bx=max(b,0.f);return sqrtf(ax*ax+bx*bx)+min(max(a,b),0.f)-r;}
static F smax(F a,F b,F k){F h=max(k-fabsf(a-b),0.f)/k;return max(a,b)+h*h*k*.25f;}
static F map(V p,int*id){
  F f=foot(p.x,p.y); F zz=p.z+.018f*(p.x*p.x+p.y*p.y); F d; int m=0;
  auto U=[&](F v,int k){if(v<d){d=v;m=k;}};
  F ex=p.x-DOT.x,ey=p.y-DOT.y,ed=hypotf(ex,ey);
  if(SC==1){ d=slab(f,zz,0,.15f,.05f); F w=W.at(p.x,p.y);
    F s=slab(w-.084f*K,p.z,.060f,.1f,.034f); U(smax(s,-(ed-.134f*K),.012f),1); U(sqrtf(ed*ed+(p.z-.045f)*(p.z-.045f))-.126f*K,2);
  } else if(SC==2){ F t=slab(f,zz,0,.15f,.05f); F w=min(W.at(p.x,p.y)-.086f*K,ed-.146f*K);
    F g=slab(w,zz,.5f,.31f,.035f); // floor at -.12
    F a=max(t,-g),c=(t-g+.026f)*.7071f; d=max(a,c); m=c>a?3:(-g>t?(zz<-.075f?1:4):0);
    U(sqrtf(ed*ed+(p.z-.0f)*(p.z-.0f))-.116f*K,2);
  } else if(SC==3){ d=9; const F off[5]={0,SM?.36f:.20f,SM?.8f:.42f,.67f,.95f};int nn=SM?3:5; 
    for(int i=0;i<nn;i++){ F top=-.072f*i; F t=slab(f,zz,top,.2f,.03f); F s=i==nn-1?-1:S.at(p.x,p.y-off[i]); 
      F v; if(i<nn-1){F a=t,b=s;F q=.016f;F ax=max(a+q,0.f),bx=max(b+q,0.f);v=sqrtf(ax*ax+bx*bx)+min(max(a+q,b+q),0.f)-q;}else v=t;
      int k=i; if(i==0&&s>-(SM?.105f:.062f))k=6; U(v,k);}
    U(sqrtf(ed*ed+(p.z-.03f)*(p.z-.03f))-.118f*K,7);
  } else { F t=slab(f,zz,0,.15f,.05f); F w=W.at(p.x,p.y); F dw=ed-.138f*K; const F hw=.076f*K,gap=.012f;
    F cut=min(w-hw-gap,dw-gap); F g=slab(cut,zz,.5f,.32f,.01f); d=smax(t,-g,.012f); if(-g>t)m=5;
    F in=smax(w-hw,-(dw+gap*0.f)+0.f,.004f); in=max(w-hw,-(dw-gap));
    U(slab(in,zz,.006f,.1f,.014f),1); U(slab(dw,zz,.006f-.35f*ed*ed*.0f,.1f,.014f),2);
  }
  if(id)*id=m; return d;}
static V grad(V p){const F e=.0012f;F a=map({p.x+e,p.y-e,p.z-e},0),b=map({p.x-e,p.y-e,p.z+e},0),c=map({p.x-e,p.y+e,p.z-e},0),d=map({p.x+e,p.y+e,p.z+e},0);return norm(V{a-b-c+d,-a-b+c+d,-a+b-c+d});}
// ---- studio: overhead card with falloff, slim strip, low fill
static F card(F x,F y,F cx,F cy,F hx,F hy,F s){return sst(hx+s,hx-s,fabsf(x-cx))*sst(hy+s,hy-s,fabsf(y-cy));}
static V env(V o,V d){
  V amb=V{.105f,.108f,.115f}*(.6f+.4f*d.y);
  if(d.z<.03f){F s=sst(.2f,1.f,d.y);return amb+V{1,1,1.02f}*(.5f*s);}
  const F H=2.4f;F t=(H-o.z)/d.z;F x=o.x+d.x*t,y=o.y+d.y*t;
  F key=card(x,y,-.25f,2.35f,2.3f,1.35f,.75f)*3.6f; F kick=card(x,y,3.6f,-.6f,.35f,2.2f,.3f)*2.2f; F low=card(x,y,-.6f,-3.8f,2.4f,.35f,.3f)*1.3f;
  F over=.34f*sst(-2.6f,1.8f,y);
  return amb+V{1,.985f,.96f}*key+V{.86f,.93f,1}*kick+V{.88f,.94f,1}*low+V{1,1,1}*over;}
static bool march(V o,V d,F tmax,F&t){for(int i=0;i<260&&t<tmax;i++){V p=o+d*t;if(d.z>0&&p.z>.2f)return false;if(p.z<-.5f)return false;F h=map(p,0);if(h<2.5e-4f)return true;t+=max(h*.72f,1.5e-4f);}return false;}
static void basis(V n,V&a,V&b){a=fabsf(n.x)>.7f?norm(cross(n,{0,1,0})):norm(cross(n,{1,0,0}));b=cross(n,a);}
static V vndf(V v,F al,R&r){V h=norm(V{al*v.x,al*v.y,v.z});F l=h.x*h.x+h.y*h.y;V T1=l>0?V{-h.y,h.x,0}*(1/sqrtf(l)):V{1,0,0},T2=cross(h,T1);F q=sqrtf(r()),ph=6.2831853f*r();F t1=q*cosf(ph),t2=q*sinf(ph),s=.5f*(1+h.z);t2=(1-s)*sqrtf(max(0.f,1-t1*t1))+s*t2;V n=T1*t1+T2*t2+h*sqrtf(max(0.f,1-t1*t1-t2*t2));return norm(V{al*n.x,al*n.y,max(1e-5f,n.z)});}
static F G1(F c,F al){F t=(1-c*c)/(c*c);return 2/(1+sqrtf(1+al*al*t));}
static V trace(V o,V d,R&r,F&alpha){V T{1,1,1},L{0,0,0};alpha=1;
  for(int b=0;b<6;b++){F t=b?0:0;if(!march(o,d,6,t)){if(!b){alpha=0;return L;}return L+T*env(o,d);}
    V p=o+d*t;int id;map(p,&id);V n=grad(p);if(dot(n,d)>0)n=norm(n-d*(dot(n,d)*1.02f));M m=MT[id];if(SC==1&&id==1)m.c=mix(hex(0x22a9c0),hex(0x0f6478),sst(.1f,.72f,fabsf(p.x-.03f)));
    V a,c;basis(n,a,c);V v{-dot(d,a),-dot(d,c),max(1e-3f,-dot(d,n))};V l;bool spec=false;
    if(m.coat>0){F al=m.coatR*m.coatR;V h=vndf(v,al,r);F f=.045f+.955f*powf(1-max(0.f,dot(v,h)),5);f*=m.coat;F pr=clampf(f,.15f,.9f);
      if(r()<pr){l=h*(2*dot(v,h))-v;if(l.z<=0)return L;T=T*(f/pr*G1(l.z,al));spec=true;}else T=T*((1-f)/(1-pr));}
    if(!spec){if(m.metal>.5f){F al=m.rough*m.rough;V h=vndf(v,al,r);F k=powf(1-max(0.f,dot(v,h)),5);l=h*(2*dot(v,h))-v;if(l.z<=0)return L;T=T*(m.c*(1-k)+V{k,k,k})*G1(l.z,al);}
      else{F q=sqrtf(r()),ph=6.2831853f*r();F u=q*q;l={q*cosf(ph),q*sinf(ph),sqrtf(max(0.f,1-u))};T=T*m.c;}}
    d=norm(a*l.x+c*l.y+n*l.z);o=p+n*.0016f;
    if(b>2){F q=max(T.x,max(T.y,T.z));if(q<.02f)return L;if(q<1){if(r()>q)return L;T=T*(1/q);}}
  }return L;}
int main(int c,char**v){SC=atoi(v[1]);SM=c>5;K=SM?1.24f:1;int n=atoi(v[2]),spp=atoi(v[3]);{int pr[16]={2,3,5,7,11,13,17,19,23,29,31,37,41,43,47,53};for(int k=0;k<16;k++)AL[k]=sqrt((double)pr[k]);}
  DOT=px(143,164);if(FILE*g=fopen("grid.bin","rb")){W.g.resize(N*N);S.g.resize(N*N);size_t a=fread(W.g.data(),4,N*N,g)+fread(S.g.data(),4,N*N,g);fclose(g);if(a!=2u*N*N)return 1;}
  else{build();FILE*h=fopen("grid.bin","wb");fwrite(W.g.data(),4,N*N,h);fwrite(S.g.data(),4,N*N,h);fclose(h);}
if(SC==1){MT[0]={hex(0x35363a),0,1,1,.36f};MT[1]={hex(0x15788a),0,1,1,.11f};MT[2]={hex(0x0b5162),0,1,1,.09f};}
if(SC==2){MT[0]={hex(0x5a5c61),1,.46f,0,0};MT[1]={hex(0x1a8294),0,1,1,.22f};MT[4]={hex(0x3c3e42),1,.4f,0,0};MT[3]={hex(0xe4e6ea),1,.22f,0,0};MT[2]={hex(0xd9dbde),1,.10f,0,0};}
if(SC==3){int h[5]={0x4b4d52,0x393b3f,0x2b2d30,0x1f2022,0x141517};for(int i=0;i<5;i++)MT[i]={hex(h[i]),0,1,1,.42f};MT[6]={hex(0x2b9bb0),0,1,1,.25f};MT[7]={hex(0xdfe1e4),1,.12f,0,0};}
if(SC==4){MT[0]={hex(0x151618),0,1,1,.15f};MT[5]={hex(0x060607),0,1,0,0};MT[1]={hex(0xe3ddd0),0,1,1,.30f};MT[2]={hex(0x1f8b9d),0,1,1,.18f};}
  vector<F>im(n*n*4);par(n,[&](int j){for(int i=0;i<n;i++){R r{(uint64_t)(j*7919+i+1)*0x9E3779B97F4A7C15ull};for(int k=0;k<8;k++)r.raw();for(auto&q:r.rot)q=(uint32_t)(r.raw()*16777216.0)<<8;F A=0;V C{0,0,0};for(int s=0;s<spp;s++){r.i=s;r.k=0;F x=(i+r())/n*2-1,y=1-(j+r())/n*2,a;V q=trace({x,y,.5f},{0,0,-1},r,a);F mx=max(q.x,max(q.y,q.z));if(mx>12)q=q*(12/mx);C=C+q;A+=a;}F*o=&im[(j*n+i)*4];o[0]=C.x/spp;o[1]=C.y/spp;o[2]=C.z/spp;o[3]=A/spp;}});
  FILE*f=fopen(v[4],"wb");fwrite(im.data(),4,im.size(),f);fclose(f);}
