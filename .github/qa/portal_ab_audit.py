#!/usr/bin/env python3
"""Independent QA for this pinned portal fixture A/B. Arg per arm: path-to-XML path-to-full-swift-output exit-code (0 on pass). Stdlib only, reports unequal/known failures, never waives a nonzero exit."""
from collections import Counter
from pathlib import Path
import hashlib, re, sys, xml.etree.ElementTree as ET
AFFECTED = {"DesktopLinkHandlerTests", "LinuxSettingsTests", "LinuxFileIconsTests", "LinuxFileThumbnailsTests"}
EXPECTED = {"all": (818,"16b80e7521c3128c22e26b53a6f8998089932ecb5ab879552ddb9eb7f0f8cfa5"),"affected": (57,"aa38e6da3b35c8daea69360910dc5d02ccb452eabd57b3418d3b51b0bdae3e75")}
def digest(strings): return hashlib.sha256('\n'.join(sorted(strings)).encode('utf-8')).hexdigest()
def canon(name):
    n=name.strip().removeprefix("-[").removesuffix("]").replace(" ",".").replace("/",".").removesuffix("()")
    m=re.fullmatch(r"(?:.*\.)?([\w]+)\.(test[\w]+)",n); return (m[1]+"/"+m[2]) if m else None
def arm(xml, log):
    outcomes={}; text_skips={}; form=Path(xml); paths=[form,form.with_name(form.stem+'-swift-testing.xml')];
    for i,p in enumerate(paths):
        if i and not p.exists():continue
        for tc in ET.parse(p).iter('testcase'):
            id=canon(tc.get('classname','')+'.'+tc.get('name','')); assert id is not None,ET.tostring(tc);assert id not in outcomes,('duplicate',id)
            outcomes[id]=next((status for status in ('failure','error','skipped') if tc.find(status) is not None),'passed')
    for row in Path(log).read_text(errors='replace').splitlines():
        m=re.search(r"Test Case '([^']+)' skipped \(",row)
        if m:
            id=canon(m[1]);assert id in outcomes,('unknown text skip',m[1]);assert outcomes[id] not in ('failure','error'),id;outcomes[id]='skipped'
    for label,subset in [('all',outcomes.keys()),('affected',[k for k in outcomes if k.split('/')[0] in AFFECTED])]:
        n,sha=EXPECTED[label];received=digest(subset);print(f'{label}: attempts={len(subset)} status={dict(Counter(outcomes[k] for k in subset))} sorted_ids_sha256={received}')
        assert len(subset)==n and received==sha,('wrong identity set',label)
    for status in ['skipped','failure','error']:
        print(status,*sorted(k for k,v in outcomes.items() if v==status),sep='\n  ')
    return outcomes
if __name__=='__main__':
    xa,la,ca,xb,lb,cb=sys.argv[1:];a=arm(xa,la);b=arm(xb,lb);delta=[(k,v,b.get(k)) for k,v in a.items() if b.get(k)!=v];print('outcome changes:',delta); assert not delta,delta
    assert not any(v in ('failure','error') for v in b.values()),'native failures present; same A/B is not a pass'
    assert ca==cb=='0',f'nonzero official suite exit(s) A/B {ca}/{cb}'
