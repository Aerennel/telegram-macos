#!/usr/bin/env python3
"""Compare pristine/candidate GPUI captures; returns nonzero on any failed gate."""
from pathlib import Path
import hashlib,json,sys
from PIL import Image,ImageChops
base,after=map(Path,sys.argv[1:3])
report=[]
for side in (base,after):
 r=json.loads((side/'results.json').read_text())
 assert len(r['checks'])>0 and all(c['ok'] for c in r['checks']),[c for c in r['checks'] if not c['ok']]
def rows(d,t):return {r['id']:r for r in json.loads((d/(t+'.json')).read_text()) if 'id' in r}
def fits(r,w,h):
 x,y,a,b=r['frame'];return a>0 and b>0 and x>=0 and y>=0 and x+a<=w+.02 and y+b<=h+.02
def same(a,b):
 x,y=[Image.open(p).convert('RGB') for p in (a,b)];assert x.size==y.size;z=ImageChops.difference(x,y);return z.getbbox() is None
b=rows(base,'640x360'); n=rows(base,'380x540')
assert not fits(b['set'],640,360) and not fits(b['zoom'],640,360) and not fits(n['close'],380,540)
assert b['set']['frame']==rows(base,'640x360-wheel')['set']['frame'] and same(base/'640x360.png',base/'640x360-wheel.png')
report.append({'baseline':{'Set at 640x360':b['set']['frame'],'Close at 380x540':n['close']['frame'],'short wheel changed pixels':False}})
for tag in ['540x540','800x600']+['normal-'+mode+'-'+theme for mode in ('mono','file','premium','background') for theme in ('Day','Night')]:
 a,b=(d/(tag+'.png') for d in (base,after)); assert same(a,b),tag
 ca,cb=(rows(d,tag) for d in (base,after))
 for q in set(ca)&set(cb):assert ca[q]['frame']==cb[q]['frame'],(tag,q,ca[q]['frame'],cb[q]['frame'])
 report.append({'same-pixels-and-shared-id-frames':tag,'frame_count':len(set(ca)&set(cb))})
for tag,min_width in [('380x360',380),('380x540',380),('640x360',350)]:
 a=rows(after,tag); nested=a['stickers']['frame'];assert nested[2]>=min_width and nested[3]>0,(tag,nested)
 report.append({'hosted-picker-slot':tag,'frame':nested})
out=after.parent/'parity-and-negative.json';out.write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2))
