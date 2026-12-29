// Independent D3D11 cloth test, straight alpha in a four-sample target.
// Diffuse view is sRGB. The five other views are linear.
Texture2D Albedo : register(t0);
Texture2D NormalMap : register(t1);
Texture2D LightMap : register(t2);
Texture2D MaterialMap : register(t3);
Texture2D Weave : register(t4);
Texture2D Occlusion : register(t5);
SamplerState Tile : register(s0);
cbuffer Frame : register(b0) {
    float4 sun;      // xyz surface-to-light, w direct intensity
    float4 settings; // axis offset in radians, anisotropy multiplier, pile, normal scale
    float4 pose;     // geometry, UV extent, explicit mip (-1 automatic), render mode
    float4 backdrop; // linear rgb, draw the card behind the cloth
};
static const float PI=3.14159265;
struct Varying { float4 p:SV_Position; float2 uv:TEXCOORD0; float3 T:TEXCOORD1; float3 B:TEXCOORD2; };

float3 surface(float2 u) {
    float x=u.x*2-1, y=1-u.y*2;
    if(pose.x!=1 || backdrop.a>0) return float3(x,y,0);
    float a=8.6*x+.37*y+1.05*sin(2.55*x+.83*y)+.33*cos(3*y+4*x);
    float z=(.124+.032*y)*sin(a)+.045*sin(2*a+.8*y)+.035*cos(3.7*y-4*x);
    return float3(x+.021*sin(2*a)+.035*sin(y*2.7),y+.044*cos(4*x+1.7*y),z);
}
Varying vs(uint id:SV_VertexID) {
    uint g=pose.x==1 && backdrop.a==0 ? 160 : 1;
    uint index=id/6, corner=id%6;
    float2 d=float2(corner==1||corner==4||corner==5,corner==2||corner==3||corner==5);
    float2 u=(float2(index%g,index/g)+d)/g;
    float3 p=surface(u);
    Varying i;
    i.p=float4(p.xy,backdrop.a>0?.94:.5-p.z,1);
    i.uv=u;
    i.T=normalize(surface(u+float2(.0003,0))-surface(u-float2(.0003,0)));
    i.B=normalize(surface(u-float2(0,.0003))-surface(u+float2(0,.0003)));
    return i;
}

float4 fetch(Texture2D t,float2 uv,float2 dx,float2 dy) {
    float4 value=t.SampleGrad(Tile,uv,dx,dy);
    if(pose.z>=0)value=t.SampleLevel(Tile,uv,pose.z);
    return value;
}

// Analytic anisotropic GGX with height-correlated Smith masking.
float projected(float3 v,float3 T,float3 B,float2 width,float n) {
    float2 p=width*float2(dot(T,v),dot(B,v));
    return sqrt(dot(p,p)+n*n);
}
float3 cloth(float3 N,float3 T,float3 V,float3 L,float3 color,float rough,
             float mask,float2 flow,float ao,float metal,out float reflection) {
    T=normalize(T-N*dot(N,T));
    float3 B=cross(N,T);
    float magnitude=length(flow);
    float angle=0;
    if(settings.y>0 && magnitude>.001)
        angle=.5*atan2(flow.y,flow.x)+fmod(settings.x,PI);
    float3 X=T*cos(angle)+B*sin(angle),Y=cross(N,X);
    float3 H=normalize(L+V);
    float nv=max(.002,dot(N,V)),nl=saturate(dot(N,L)),nh=saturate(dot(N,H));
    float lh=saturate(dot(L,H));
    float anis=saturate(magnitude*settings.y);
    float aspect=sqrt(1-.91*anis);
    float2 w=clamp(rough*rough*float2(1/aspect,aspect),.035,1);
    float2 h=float2(dot(H,X),dot(H,Y))/w;
    float q=max(dot(h,h)+nh*nh,1e-5);
    float D=1/(PI*w.x*w.y*q*q);
    float G=.5/max(nl*projected(V,X,Y,w,nv)+nv*projected(L,X,Y,w,nl),1e-5);
    float F=lerp(.08*mask,1,pow(1-lh,5));
    reflection=D*G*F*nl;
    // Charlie sheen for the velvet pile. Strength is an artistic input.
    float invR=1/max(.15,rough);
    float sheen=(2+invR)*pow(max(1-nh*nh,0),.5*invR)/(2*PI);
    float3 fibre=lerp(1,sqrt(color),.72)*settings.z*sheen*nl/max(.01,4*(nl+nv-nl*nv));
    float3 spec=lerp(reflection,D*G*nl*lerp(color,1,pow(1-lh,5)),metal);
    return sun.w*(color*(1-metal)*(1-F)*nl/PI+spec+fibre)+color*(.13+.095*N.y)*ao;
}

struct Fragment { float4 rgba:SV_Target0; uint coverage:SV_Coverage; };
Fragment ps(Varying i) {
    Fragment outp;
    outp.coverage=15;
    if(backdrop.a>0) {
        outp.rgba=float4(backdrop.rgb,0);
        return outp;
    }
    float2 uv=(i.uv-.5)*pose.y+.5;
    float2 dx=ddx(uv),dy=ddy(uv);
    float4 base=fetch(Albedo,uv,dx,dy);
    float4 nrm=fetch(NormalMap,uv,dx,dy);
    float4 flow=fetch(Weave,uv,dx,dy);
    float ao=fetch(Occlusion,uv,dx,dy).r;
    float4 lm=fetch(LightMap,uv,dx,dy);
    float rough=1-fetch(MaterialMap,uv,dx,dy).g;
    // Stable stochastic rounding preserves subpixel threads after minification.
    float noise=frac(52.982*frac(dot(floor(i.p.xy),float2(.06711056,.00583715))));
    uint count=min(4u,(uint)floor(4*base.a+noise));
    if(count==0)discard;
    uint bits=(1u<<count)-1;
    uint shift=(uint(i.p.x)+3*uint(i.p.y))&3;
    outp.coverage=((bits<<shift)|(bits>>(4-shift)))&15u;
    float3 T=normalize(i.T),N=normalize(cross(T,i.B));
    if(pose.x==2) {
        float2 p=(i.uv-.5)*float2(2.12,-2.12);
        if(dot(p,p)>=1)discard;
        N=float3(p,sqrt(saturate(1-dot(p,p))));
        T=normalize(float3(N.z,0,-N.x));
    }
    float2 nxy=(nrm.rg*2-1)*float2(1,-1)*settings.w;
    N=normalize(T*nxy.x+cross(N,T)*nxy.y+N*sqrt(max(.001,1-dot(nxy,nxy))));
    float reflection;
    float3 rgb=cloth(N,T,float3(0,0,1),normalize(sun.xyz),base.rgb,rough,
                     lm.b,flow.rg*2-1,ao,lm.g,reflection);
    if(pose.w==1)rgb=reflection;
    if(pose.w==2)rgb=base.rgb;
    outp.rgba=float4(rgb,1);
    return outp;
}
