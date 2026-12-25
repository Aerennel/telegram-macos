#!/usr/bin/env python3
"""Fork-only Linux reproduction: real avatar & child documents, synthetic account data.
Requires pinned LoomDesktop, repository Telegram prelude (including adjacent modules and families).
This tests child contract + hit-area geometry and mocked library calls, NOT native OS pointer routing.
"""
import argparse, copy, json, os, re, shutil, subprocess
from pathlib import Path
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--repo', required=True, type=Path)
parser.add_argument('--binary', required=True, type=Path)
parser.add_argument('--output', required=True, type=Path)
parser.add_argument('--avatar', type=Path, help='optional candidate or parent document')
parser.add_argument('--child-source', type=Path, help='optional pinned EntertainmentUI Loom source directory, for sparse checkouts')
a = parser.parse_args(); repo=a.repo.resolve(); binary=a.binary.resolve(); out=a.output.resolve(); out.mkdir(parents=True,exist_ok=True)
avatar_folder=repo/'packages/AvatarEditorUI/Sources/AvatarEditorUI/Loom'; avatar=a.avatar or avatar_folder/'avatar.constructor.loom'
children=a.child_source or repo/'packages/EntertainmentUI/Sources/EntertainmentUI/Loom'; pre=repo/'packages/LoomTelegram/Sources/LoomTelegram/Resources/prelude.loom'
sizes=[(540,540),(640,360),(380,550),(380,360),(530,360),(520,420)]; summary=[]

def run(cmd, log):
    p=subprocess.run(cmd,capture_output=True,text=True,env={**os.environ,'MESA_SHADER_CACHE_DISABLE':'true'}); text=p.stdout+p.stderr; log.write_text(text)
    if p.returncode: raise RuntimeError(f'{log}: {text[-1200:]}')
    return text

def inspect(doc,w,log): return run([str(binary),str(doc),'--inspect','--prelude',str(pre),'--width',str(w),'--tokens','40000'],log)
def save(path,obj): path.write_text(json.dumps(obj,ensure_ascii=False)+'\n')
def impath(dir_,name,seen=None):
    if seen is None: seen=set()
    if name in seen: return
    seen.add(name); src=children/name; shutil.copyfile(src,dir_/name)
    for child in re.findall(r'^import (?:[A-Za-z0-9_]+ from )?"\./([^"/]+\.loom)"',src.read_text(),re.M): impath(dir_,child,seen)

def geom(id_,tree):
    m=re.search(r'#'+re.escape(id_)+r' \(([-.\d]+), ([-.\d]+), ([-.\d]+)×([-.\d]+)\)',tree)
    if m is None: raise RuntimeError(f'ID {id_!r} missing in rendered tree')
    return tuple(map(float,m.groups()))

def mock_child(kind,w,h):
    if kind=='sticker':
        data={'mode':'selectAvatar','width':w,'packs':{'installed':[],'saved':[{'id':str(i),'premium':False,'w':60,'h':60,'label':f'Sticker {i}'} for i in range(1,37)]}}
    else:
        data=copy.deepcopy(json.loads((children/'entertainment.emojies.mock.json').read_text())['scenarios']['packs']['state']); data['width']=w; data['data']['mode']='selectAvatar'; data['data']['userIsPremium']=True; p=data['data']['packs'][0];p['count']=36;p['items']=[{'id':f'0_{i}','media':f'emoji:{i}'} for i in range(1,37)]
    return {'width':w,'height':h,'state':data}

for w,h in sizes:
    screen=out/f'{w}x{h}';screen.mkdir(exist_ok=True)
    doc=screen/'avatar.constructor.loom';shutil.copyfile(avatar,doc)
    original=json.loads((avatar_folder/'avatar.constructor.mock.json').read_text());original.update(width=w,height=h)
    children_info={}
    for kind in ['sticker','emoji']:
        elem='stickers' if kind=='sticker' else 'emojis'; scenario=copy.deepcopy(original);scenario['state']['item']='s' if kind=='sticker' else 'e';save(screen/'avatar.constructor.mock.json',scenario)
        slot=geom(elem,inspect(doc,w,screen/f'outer-{kind}.txt'));x,y,cw,ch=slot
        if not (x>=0 and y>=0 and x+cw<=w and y+ch<=h and cw>0 and ch>=126): raise RuntimeError(f'{kind}: slot {slot} outside expected picker area in {w}x{h}')
        cw,ch=int(cw),int(ch); child=screen/kind;child.mkdir(exist_ok=True);name='entertainment.'+('stickers' if kind=='sticker' else 'emojies');impath(child,name+'.loom');cdoc=child/(name+'.loom');save(child/(name+'.mock.json'),mock_child(kind,cw,ch)); tree=inspect(cdoc,cw,child/'initial-tree.txt')
        pattern=r'#cell\.saved\.(\d+)' if kind=='sticker' else r'#a\.set_42\.0_(\d+)';found=[]
        for idn in re.findall(pattern,tree):
            id_=('cell.saved.' if kind=='sticker' else 'a.set_42.0_')+idn;found.append((int(idn),id_,geom(id_,tree)))
        if not found: raise RuntimeError('No materialized child items')
        firstY=min(b[2][1] for b in found); row=sorted(b for b in found if b[2][1]==firstY); right= max(row,key=lambda b:b[2][0]+b[2][2]);rx,_,rw,_=right[2]
        if rx+rw>cw: raise RuntimeError(f'first row rightmost target clips at {rx+rw} > {cw} in {child}')
        scroll='grid' if kind=='sticker' else 'pickerScroll';header='tabs' if kind=='sticker' else 'packTabs'; fn='stickerPanel.sendSticker' if kind=='sticker' else 'emojiPanel.insertCustomEmoji'; ident=('cell.saved.' if kind=='sticker' else 'a.set_42.0_')+'36'
        # Align the last emoji row with the middle of unoccluded content; unlike stickers, the pack may be followed by extra sections, so scrolling to its extreme is not the same as scrolling to our item.
        if kind=='emoji':
            ch0=row[0][2][3]; offset=max(0,round(firstY+(35//len(row))*ch0+ch0/2-(ch+78)/2))
        else: offset=9999
        test=f'''test "Last saved item can be reached by scrolling its own picker" {{
    scroll(to: {offset}, id: "{scroll}")
    expect(element("{ident}").visible)
    expect(element("{ident}").frame.x >= 0)
    expect(element("{ident}").frame.x + element("{ident}").frame.width <= {cw})
    expect(element("{ident}").frame.y + element("{ident}").frame.height / 2 >= element("{header}").frame.y + element("{header}").frame.height)
    expect(element("{ident}").frame.y + element("{ident}").frame.height / 2 < {ch})
    tap("{ident}")
    expectCall("{fn}", count: 1)
}}
''';(child/(name+'.test.loom')).write_text(test)
        log=run([str(binary),'--test',str(cdoc),'--prelude',str(pre)],child/'test.log');
        if '1 passed, 0 failed' not in log: raise RuntimeError(f'no successful child test: {child}')
        children_info[kind]={'slot':[x,y,cw,ch],'first_row_right_edge':rx+rw,'last_activated':ident,'host_call':fn,'basis':'synthetic selectAvatar data in unchanged child document'}
    result={'size':[w,h],'children':children_info};summary.append(result);print(f'{w}×{h}: sticker and emoji OK',flush=True)
save(out/'result.json',summary)
