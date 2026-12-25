#!/usr/bin/env python3
"""Independent real GPUI avatar constructor probe. No source patches, skipped checks or real accounts.
Run against a complete Telegram checkout to resolve the real sibling host profile and families.
Stored coordinates are local document coordinates. A mocked native media slot isn't a native picker."""
import os,sys,subprocess,json,hashlib,copy,math
from pathlib import Path
from PIL import Image,ImageChops
from collections import Counter
os.environ['LANG']='C.UTF-8'
BIN=Path(os.environ['LOOM_BIN']).resolve(); TG=Path(os.environ['TG_ROOT']).resolve()
PRE=TG/'packages/LoomTelegram/Sources/LoomTelegram/Resources/prelude.loom'
STR=Path(os.environ.get('TG_STRINGS',str(TG/'Telegram-Mac/en.lproj/Localizable.strings'))).resolve()
THEMES=Path(os.environ.get('TG_THEMES',str(TG/'tools/loom/theme/themes.json'))).resolve(); assert THEMES.is_file(),THEMES
doc=Path(sys.argv[1]).resolve(); out=Path(sys.argv[2]).resolve(); out.mkdir(parents=True,exist_ok=True)
baseline=len(sys.argv)>3 and sys.argv[3]=='baseline'
full=len(sys.argv)>4 and sys.argv[4]=='full'
fixtures=out/'mocks'; fixtures.mkdir(exist_ok=True)
orig=json.loads(doc.with_name('avatar.constructor.mock.json').read_text())
raw=[]; checks=[]; outputs={}
def check(label,result,detail=None):
    checks.append(dict(check=label,ok=bool(result),detail=detail))
def obj(x):return {r['id']:r for r in x if r.get('id')}
def box(r):return r['frame']
def center(r):
    x,y,w,h=box(r); return f'{x+w/2:g},{y+h/2:g}'
def click(r):return ['--click',center(r),'--wait','0.35']
def inside(r,w,h):
    if not r:return False
    x,y,a,b=box(r);return r.get('visible') and x>=-.01 and y>=-.01 and a>0 and b>0 and x+a<=w+.02 and y+b<=h+.02
def changed(a,b,k):
    return k in a and k in b and (a[k]['frame']!=b[k]['frame'] or a[k].get('visible')!=b[k].get('visible'))
def cnt(log,txt):return sum(txt==line.strip() or line.strip().endswith(txt) for line in log.splitlines())
def run(tag,w,h,mode='sticker',steps=(),theme='Day',calls=()):
    m=copy.deepcopy(orig);m.pop('scenarios',None)
    m['width'],m['height']=w,h
    if mode=='mono':m['state'].update(item='m',seeded=True,monogram='AB')
    if mode=='file':m['state'].update(item='s',stickerFile={'key':'fixture-wide','width':512,'height':256})
    if mode=='premium':m['state'].update(item='s',premium={'key':'fixture-p','width':512,'height':512},premiumCard={'width':540,'dark':False,'sticker':'fixture-premium','stickerDimensions':{'width':512,'height':512},'effectDimensions':{'width':256,'height':256},'effect':'fixture-effect'})
    if mode=='background':
        m['state'].update(item='s',optionS='b',gradients=[{'id':f'g{i}','colors':[0xffbc20+i*15,0x684012]} for i in range(16)],patternRows=[[f'p{3*y+i}-fixture-d' for i in range(3)] for y in range(18)])
    if not baseline and 'on windowSize(' in doc.read_text():
        m['actions']=[{'handle':{'name':'windowSize','args':[w,h]}}]
    m.setdefault('actions',[]).extend(calls)
    s=fixtures/(tag+'.json');s.write_text(json.dumps(m,separators=(',',':')))
    stem=out/tag
    args=[str(BIN),str(doc),'--fixture','--scale','1','--theme',str(THEMES)+':'+theme,'--prelude',str(PRE),'--strings',str(STR),'--mock',str(s),'--size',f'{w},{h}','--verbose',*steps,'--shot',str(stem)+'.png','--tree',str(stem)+'.json']
    cp=subprocess.run(args,capture_output=True,text=True,timeout=35)
    log=cp.stdout+cp.stderr
    (out/(tag+'.log')).write_text(log)
    if cp.returncode:raise RuntimeError((tag,cp.returncode,log))
    img=Image.open(str(stem)+'.png').convert('RGB'); assert img.size==(w,h)
    tree=json.loads(Path(str(stem)+'.json').read_text()); ids=obj(tree)
    if 'set' not in ids or 'close' not in ids: raise RuntimeError((tag,log,str(tree[:2])))
    outputs[tag]=(tree,ids,img,log)
    raw.append(dict(tag=tag,size=[w,h],steps=list(steps),state=mode,theme=theme, ids={k:{'frame':r['frame'],'visible':r.get('visible'),'tappable':r.get('tappable'),'label':r.get('label'),'role':r.get('role')} for k,r in ids.items() if k not in ('ring',) and not k.startswith(('color.','pattern.'))},log=[l for l in log.splitlines() if 'mock call:' in l]))
    return tree,ids,img,log
def write():
    (out/'results.json').write_text(json.dumps({'source_sha256':hashlib.sha256(doc.read_bytes()).hexdigest(),'baseline':baseline,'captures':raw,'checks':checks},indent=2))
try:
 for w,h in [(540,540),(640,360),(380,540),(380,360)]+([(320,568),(380,300),(539,539),(541,541),(800,600)] if full else []):
    key=f'{w}x{h}'; t,ids,im,_=run(key,w,h)
    if not baseline:
        for i in ('set','close','zoom','preview','item.e','item.s','item.m','stickers'):check(key+" fully contained: "+i,inside(ids.get(i),w,h),ids.get(i,{}).get('frame'))
        group=[r for r in t if r.get('role')=='tabGroup'];check(key+' visible tab group', len(group)==1 and inside(group[0],w,h))
        ac=[r for r in t if r.get('label')=='Background' and r.get('tappable')];check(key+' Background target separated from Close',any(r['frame'][0]+r['frame'][2]<=ids['close']['frame'][0]+.1 for r in ac))
    if (w,h) in ((540,540),(640,360),(380,360)):
        _,wi,wm,_=run(key+'-wheel',w,h,steps=['--scroll','90,160,0,-580','--wait','0.6'])
        if baseline:check(key+' baseline wheel is inert',ids['set']['frame']==wi['set']['frame'] and ImageChops.difference(im,wm).getbbox() is None)
        else:check(key+' Set and Close remain within viewport after wheel',all(inside(wi.get(n),w,h) for n in ('set','close')))
    if (w,h)==(380,360) and not baseline:
        # Physical frontend pointer coordinates, not tap(id) or emit/handle. Read mocked host output.
        _,ei,_,_=run('narrow-emoji-click',w,h,steps=click(ids['item.e']));check('pointer selects Emoji; sticker slot replaced', 'emojis' in ei and 'stickers' not in ei)
        tb=next((r for r in t if r.get('label')=='Background' and r.get('tappable')),None)
        if tb:
            _,bi,_,_=run('narrow-background-click',w,h,steps=click(tb));check('pointer selects Background', 'color.g1' in bi and 'stickers' not in bi)
        _,mi,_,ml=run('narrow-set-click',w,h,'mono',steps=click(ids['set'])+click(ids['set']));check('physical Set dispatches one set request and one close',cnt(ml,'mock call: ui.request')==1 and cnt(ml,'mock call: ui.done')==1,[l for l in ml.splitlines() if 'mock call:' in l])
        _,_,_,cl=run('narrow-close-click',w,h,steps=click(ids['close']));check('physical Close dispatches done and no request',cnt(cl,'mock call: ui.done')==1 and cnt(cl,'mock call: ui.request')==0,[l for l in cl.splitlines() if 'mock call:' in l])
        pt,pi,_,_=run('narrow-premium',w,h,'premium')
        for n in ('dismissPremium','unlockPremium'):check('premium '+n+' contained',inside(pi.get(n),w,h),pi.get(n,{}).get('frame'))
        _,pc,_,_=run('narrow-premium-dismiss',w,h,'premium',steps=click(pi['dismissPremium']));check('premium physical close restores editor', 'premium' not in pc and 'stickers' in pc)
        _,pk,_,_=run('narrow-premium-escape',w,h,'premium',steps=['--key','escape','--wait','.35']);check('premium Escape restores editor','premium' not in pk)
        _,pu,_,ul=run('narrow-premium-unlock',w,h,'premium',steps=click(pi['unlockPremium']));check('premium physical unlock dispatches boarding not Set','premium' not in pu and cnt(ul,'mock call: navigate.premium')==1 and cnt(ul,'mock call: ui.request')==0,[l for l in ul.splitlines() if 'mock call:' in l])
        _,bg,_,_=run('narrow-long-background',w,h,'background'); patt='pattern.p15-fixture-d';v=bg.get(patt)
        _,bs,_,_=run('narrow-background-vwheel',w,h,'background',steps=['--scroll','270,225,0,-420','--wait','.6'])
        first='pattern.p0-fixture-d';check('nested background scroll moves real first tile but Set/Close stay pinned',changed(bg,bs,first) and all(bg[k]['frame']==bs[k]['frame'] for k in ('set','close')),[bg.get(first,{}).get('frame'),bs.get(first,{}).get('frame')])
        cy=bg['color.g1']['frame'][1]+10
        _,bh,_,_=run('narrow-background-hwheel',w,h,'background',steps=['--scroll',f'260,{cy:g},-260,0','--wait','.6'])
        check('horizontal color strip moves while vertical background tile stays put',changed(bg,bh,'color.g1') and bg.get(first,{}).get('frame')==bh.get(first,{}).get('frame'),[bg['color.g1']['frame'],bh.get('color.g1',{}).get('frame')])
        _,fi,_,_=run('narrow-preview',w,h,'file'); p=fi['preview']; x,y,ww,hh=p['frame']; x+=ww/2; y+=hh/2
        drag=['--mouse-down',f'{x:g},{y:g}','--mouse-drag',f'{x+12:g},{y+8:g}','--mouse-up',f'{x+12:g},{y+8:g}','--wait','.3']
        _,fd,_,_=run('narrow-drag',w,h,'file',steps=drag);marker='preview.sticker.fixture-wide';check('real mouse drag moves fitted foreground relative to unchanged preview disc',changed(fi,fd,marker) and fi['preview']['frame']==fd['preview']['frame'],[fi.get(marker,{}).get('frame'),fd.get(marker,{}).get('frame')])
        _,fr,_,_=run('narrow-drag-reset',w,h,'file',steps=drag+['--select',f'{x:g},{y:g},{x:g},{y:g},2','--wait','.4']);check('real double click resets dragged foreground',fr.get(marker,{}).get('frame')==fi.get(marker,{}).get('frame'),[fr.get(marker,{}).get('frame'),fi.get(marker,{}).get('frame')])
        for r,l in [('close','Close'),('zoom','Zoom'),('item.e','Emoji'),('item.s','Sticker'),('item.m','Monogram')]:check('accessibility label '+r,ids[r].get('label')==l,ids[r].get('label'))
        check('Set visible text and tappable control',ids['set'].get('tappable')==True and any(r.get('text')=='Set' or r.get('label')=='Set' for r in t if r['path'].startswith(ids['set']['path'])))
 if full:
    for mode in ('mono','file','premium','background'):
        for theme in ('Day','Night'):run('normal-'+mode+'-'+theme,540,540,mode,theme=theme)
finally:
 write()
for c in checks:
 if not c['ok']: print('FAIL',c['check'],c['detail'])
print(f'{len(raw)} captures; {sum(c["ok"] for c in checks)}/{len(checks)} checks passed')
sys.exit(1 if any(not c['ok'] for c in checks) else 0)
