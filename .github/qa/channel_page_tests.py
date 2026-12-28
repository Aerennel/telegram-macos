#!/usr/bin/env python3
"""Fork-only QA; run after both clean UI and overlay action probes in an arm.
Real source package AppWiring owns PageWiringTests; TelegramHost/build.py --test alone doesn't run it."""
import argparse, importlib.util, json, os, re, subprocess, sys
from pathlib import Path
import xml.etree.ElementTree as ET
METHODS = (
    "testTheSettingsOfAHiddenChannelStayClosed",
    "testThePagesThatCreateAChatSayWhyTheServerRefused",
    "testARefusedSettingOfAGroupIsNotShownAsSaved",
    "testChannelReactionsShowsTheRequiredBoostLevel",
    "testAGroupIsGivenOnlyAPackOfTheKindItsPageIsFor",
)
def evidence(xml, log):
    names=[]
    for case in ET.parse(xml).iter('testcase'):
        name=case.get('name','').split('(')[0]
        if bool(list(case)) and any(x.tag.rsplit('}',1)[-1] in ('failure','error','skipped') for x in case):
            raise ValueError(f"{name} failed/errored/skipped in XML")
        if not case.get('classname','').endswith("PageWiringTests"): raise ValueError("unexpected test class: "+str(case.attrib))
        if not re.search(r"Test Case ['\"](?:[^'\"]*\.)?PageWiringTests\."+re.escape(name)+r"['\"] passed\b",log):
            raise ValueError("missing XCTest runtime passed receipt for "+name)
        names.append(name)
    if sorted(names)!=sorted(METHODS): raise ValueError(f"expected exactly {list(METHODS)}, got {names}")
    return sorted(names)
def main(a):
    root,engine,out,app=map(Path.resolve,(a.root,a.engine,a.out,a.app))
    scratch=a.scratch.resolve() if a.scratch else root/'packages/TelegramHost/.build'
    if not app.is_file(): raise ValueError("compile and run full app first")
    out.mkdir(exist_ok=True,parents=True)
    spec=importlib.util.spec_from_file_location('tg6779_host_build',root/'packages/TelegramHost/build.py')
    build=importlib.util.module_from_spec(spec);spec.loader.exec_module(build)
    assert build.SYSTEM == 'Linux'
    os.environ.pop('CARGO_BUILD_TARGET',None) # Matches native build.py main() for this job.
    # Ask the app's own builders for its exact output dirs, including any target tuple.
    native=build.engine_library(engine,a.jobs)
    window=build.window_library(a.jobs)
    env=os.environ.copy(); env.update(build.variables(engine,window,native))
    bridge=root/'rust/app/build';env["LOOM_RUST_LIBRARY"]=str(bridge)
    # SwiftPM test runner isn't the app executable; use the app's dynamic library locations explicitly.
    ld=[app.parent,window,native,bridge,env['CLIENT_CALLS_LIBRARY'],env['VOICE_OPUS_LIBRARY']]
    env['LD_LIBRARY_PATH']=os.pathsep.join(map(str,ld))+(':'+env['LD_LIBRARY_PATH'] if env.get('LD_LIBRARY_PATH') else '')
    xml=out/'page-wiring.xml'; xml.unlink(missing_ok=True)
    manifest=root/'packages/AppWiring/Tests/AppWiringTests/PageWiringTests.swift'
    if not all('func '+name+'(' in manifest.read_text() for name in METHODS): raise RuntimeError("suite changed")
    source=build.app_information(build.PACKAGE,'Debug')['SOURCE']
    cmd=['swift','test','--package-path',str(root/'packages/AppWiring'),'--scratch-path',str(scratch),
         '--configuration','debug','--jobs',str(a.jobs),'--manifest-cache','none','--filter','PageWiringTests/('+'|'.join(METHODS)+')$',
         '--parallel','--num-workers','1','--verbose','--xunit-output',str(xml),'-Xswiftc','-D'+source,'-Xswiftc','-use-ld=lld','-Xlinker','-z',
         '-Xlinker','nostart-stop-gc','-Xlinker','-lfreetype','-Xlinker','-lfontconfig']
    log=out/'page-wiring.log'; print('Running:',cmd,flush=True)
    with log.open('wb') as dest:
        p = subprocess.run(cmd,cwd=root/'packages/AppWiring',env=env,stdout=dest,stderr=subprocess.STDOUT)
    lines=log.read_text(errors='replace'); print('\n'.join(lines.splitlines()[-65:]))
    if p.returncode: raise SystemExit(p.returncode)
    names=evidence(xml,lines)
    (out/'page-wiring-passed.json').write_text(json.dumps(names,indent=2)+'\n');print(names)
if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--root',type=Path,default=Path.cwd())
    p.add_argument('--scratch',type=Path);p.add_argument('--app',type=Path,required=True)
    p.add_argument('--engine',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--jobs',type=int,default=3)
    main(p.parse_args())
