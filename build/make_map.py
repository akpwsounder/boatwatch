"""Makes phone-tablet/src/phone/web/pws-map.js, the Forecasts tab shoreline, from GSHHG full resolution.

    pip download --no-deps basemap-data-hires    (then unzip the .whl)
    python build/make_map.py path/to/mpl_toolkits/basemap_data/

Needs numpy and shapely. Only needed again to change the area."""
import sys
import numpy as np, json, math
from shapely.geometry import Polygon, box
from shapely.ops import unary_union
D=sys.argv[1].rstrip("/")+"/"
S,N,W,E = 58.8, 61.4, -151.4, -144.2
dat=open(D+"gshhs_f.dat","rb").read()
polys=[]
for line in open(D+"gshhsmeta_f.dat"):
    p=line.split()
    lvl=int(p[0]); npts=int(p[2]); s=float(p[3]); n=float(p[4]); off=int(p[5]); nb=int(p[6])
    if lvl not in (1,2) or n<S or s>N: continue
    a=np.frombuffer(dat[off:off+nb],dtype='<f4').astype(float).reshape(npts,2)
    lon=a[:,0].copy(); lon[lon>180]-=360
    if lon.max()<W or lon.min()>E: continue
    if len(a)<4: continue
    polys.append((lvl,Polygon(np.c_[lon,a[:,1]]).buffer(0)))
clip=box(W,S,E,N)
land=unary_union([p for l,p in polys if l==1]).intersection(clip)
lakes=unary_union([p for l,p in polys if l==2] or [Polygon()]).intersection(clip)
land=land.difference(lakes)
lat0=60.2; kx=math.cos(math.radians(lat0))
def proj(lon,lat): return ((lon-W)*kx*60, (N-lat)*60)   # nautical miles, y down
land=land.simplify(0.0015).buffer(0)
geoms=getattr(land,'geoms',[land])
paths=[];pts=0
for g in geoms:
    if g.area<2e-6: continue
    for ring in [g.exterior]+list(g.interiors):
        c=[proj(x,y) for x,y in ring.coords]
        pts+=len(c)
        d="M"+"L".join("%.2f %.2f"%q for q in c[:-1])+"Z"
        paths.append(d)
w,h=proj(E,S)
out={"S":S,"N":N,"W":W,"E":E,"lat0":lat0,"w":round(w,2),"h":round(h,2),"d":"".join(paths)}
js="// Prince William Sound and north Gulf of Alaska shoreline, from GSHHG (full resolution), simplified to about 150 m.\n// Coordinates are nautical miles from the top left corner. Made by build/make_map.py.\nwindow.PWS_MAP = "+json.dumps(out,separators=(',',':'))+";\n"
open("phone-tablet/src/phone/web/pws-map.js","w").write(js)
print(len(paths),"rings",pts,"pts",len(js)//1024,"KB", w,h)
