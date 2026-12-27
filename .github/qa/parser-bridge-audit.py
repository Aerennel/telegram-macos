#!/usr/bin/env python3
"""Independent QA only: show active SwiftPM product-to-target paths into TelegramRust. Run from repo root; do not ship with feature."""
import argparse, concurrent.futures, functools, importlib.machinery, json, os, subprocess, sys, tempfile
from pathlib import Path
parser = argparse.ArgumentParser()
parser.add_argument('--root', type=Path, default=Path.cwd())
parser.add_argument('--swift', default='swift')
parser.add_argument('--dump-cache', type=Path)
parser.add_argument('--platform', default='windows' if sys.platform=='win32' else 'linux')
parser.add_argument('--output', type=Path)
parser.add_argument('--cached-only', action='store_true')
args = parser.parse_args()
root = args.root.resolve(); cache=(args.dump_cache or Path(tempfile.mkdtemp())).resolve(); cache.mkdir(exist_ok=True,parents=True)
runner = importlib.machinery.SourceFileLoader('parser_runner',str(root/'tools/test-linux-parsers')).load_module()
platform=args.platform
@functools.lru_cache(None)
def manifest(folder, webp=False):
    folder=Path(folder)
    if not (folder/'Package.swift').is_file(): raise ValueError(f'no manifest: {folder}')
    out=cache/('_'.join(folder.relative_to(root).parts) + ('.webp' if webp else '') + '.json')
    if not out.is_file():
        if args.cached_only: raise ValueError('no dump: '+str(folder))
        env=dict(os.environ); env.pop('LOOM_PORTABLE_WEBP',None)
        if webp: env['LOOM_PORTABLE_WEBP']='1'
        command=[args.swift,'package','--manifest-cache','none','--package-path',str(folder),'--scratch-path',str(cache/'scratch'/out.stem),'dump-package']
        run=subprocess.run(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=env)
        if run.returncode: raise ValueError(f'dump failed: {folder}: {run.stderr.decode(errors="replace").strip().replace(chr(10), ' | ')}')
        out.write_bytes(run.stdout)
    return json.loads(out.read_bytes())
def evidence(entry):
    suite=entry['suite']; rootfolder=root/'packages'/entry['package']; errors=set(); seen=set(); queue=[(rootfolder,suite,[])]; hit=[]; own=bool(entry.get('app_data')); webp=bool(entry.get('webp'))
    while queue:
        folder,name,before=queue.pop(0)
        if (folder,name) in seen: continue
        seen.add((folder,name)); here=before+[f'{folder.name}:{name}']
        try: m=manifest(folder,webp and folder.name=='ImageDecodeXPC'); targets={t['name']:t for t in m['targets']}; target=targets[name]
        except (ValueError, KeyError) as e: errors.add(f'{here[-1]}: {e}'); continue
        if folder in (root/'packages/TelegramRust', root/'packages/Loom'):
            if any(s.get('kind',{}).get('linkedLibrary',{}).get('_0')=='loom_bridge' for s in target.get('settings',[])): hit=here; break
        files={}
        for d in m.get('dependencies',[]):
            for fs in d.get('fileSystem',[]):
                path=Path(fs['path']); aliases=[path.name,fs['identity'],fs.get('nameForTargetDependencyResolutionOnly')]
                files.update({a.casefold():path for a in aliases if a})
        refs=list(target.get('dependencies',[]))
        if not (own and folder==root/'packages/LoomTelegramAPI'):
            for use in target.get('pluginUsages',[]):
                plug,pkg=use['plugin']; refs.append({'product':[plug,pkg,None,None]} if pkg else {'byName':[plug,None]})
        for d in refs:
            (kind,val),=d.items(); dep=val[0]; cond=val[-1] or {}
            if not runner.applies(cond,platform): continue
            if kind in ('target','byName') and dep in targets: queue.append((folder,dep,here)); continue
            alias=(val[1] or dep) if kind=='product' else dep
            dest=files.get(alias.casefold())
            if dest is None: errors.add(f'{here[-1]}: external {alias}/{dep} unresolved'); continue
            try:
                ext=manifest(dest,webp and dest.name=='ImageDecodeXPC'); prods={p['name']:p['targets'] for p in ext['products']}
                for ext_name in prods[dep]: queue.append((dest,ext_name,here))
            except (ValueError,KeyError) as e: errors.add(f'{dest.name}:{dep}: {e}')
    return {'suite':suite,'links':bool(hit) if hit or not errors else None,'path':hit,'errors':sorted(errors)}
entries=[e for e in runner.SUITES if e.get('platform',platform)==platform]
# Pre-warm independent root manifests once per package, in parallel.
initial={(root/'packages'/e['package'],bool(e.get('webp'))) for e in entries}|{(root/'packages/TelegramRust',False)}
def warm(pair):
    try: manifest(*pair)
    except (ValueError,KeyError): pass
with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool: list(pool.map(warm,sorted(initial)))
results=[evidence(e) for e in entries]
if args.output: args.output.write_text(json.dumps(results,indent=2)+'\n')
for r in results: print(('YES' if r['links'] else 'UNKNOWN' if r['links'] is None else 'NO'),r['suite'],' -> '.join(r['path']) if r['links'] else ' / '.join(r['errors']))
print('TOTAL:',len(results),'YES:',sum(r['links'] is True for r in results),'NO:',sum(r['links'] is False for r in results),'UNKNOWN:',sum(r['links'] is None for r in results))
