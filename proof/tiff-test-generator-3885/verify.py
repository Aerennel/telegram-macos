"""Native A/B of upstream's entire official isolated TIFF parser test target."""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from xml.etree import ElementTree

BASE = "67c58bfcf9952aa5b749338b3f17c3be7cc6c2c5"
BASE_TREE = "31fe24577354f889e0abe1aa5e5707e135446ff1"
PINS = json.loads((Path(__file__).with_name("sources.json")).read_text(encoding="utf-8"))
FEATURE = PINS["candidate"]
TREES = {BASE: BASE_TREE, FEATURE: PINS["candidate_tree"]}
UP = "https://github.com/TelegramMessenger/telegram-macos.git"
FORK = "https://github.com/Aerennel/telegram-macos.git"
PK = "packages/ImageDecodeXPC"
T = PK + "/Tests/ImageDecodeTIFFTests/"
SUITE = "ImageDecodeTIFFTests"
LF = "tools/lint-swift-size.baseline.json"
TOOL = "tools/test-linux-parsers"
ROOT = Path.cwd()
OUT = ROOT / "tiff-results"
GIT = ["git","-c","core.longpaths=true","-c","core.autocrlf=false"]
WINDOWS = platform.system() == "Windows"
PLATFORM = "windows" if WINDOWS else "linux"
GHA = os.getenv("GITHUB_ACTIONS") == "true"
ALL_SHA = "9cec49fcf129315405eac101cfaf91998e892ab8d0bd1a57791c6068a0bd0761"
COUNTS = {"CMYKProfileTests":11,"ColorProfileTests":4,"PhotoshopPictureTests":11,"TIFFFloatYCbCrTests":6,"TIFFPictureTests":27,"WindowsBitmapTests":5}
TRACE = {"ColorProfileTests":["testInvalidProfilesAndFuzzAreSafelyRejected","0x51e7_a4d1_9b32_0077","next","state","limit",False],"PhotoshopPictureTests":["testDamagedFilesAreRefusedOrDrawnWithoutHarm","41","next","state","limit",False],"TIFFFloatYCbCrTests":["testInvalidFloatUInt32AndYCbCrAreRefusedAndFuzzingNeverCrashes","42","next","seed","bound",True],"TIFFPictureTests":["testChangedFilesNeverStopTheReader","11","random","seed","count",True],"WindowsBitmapTests":["testInvalidBitmapsTruncationsAndFuzzAreRefusedOrSafe","109","next","state","limit",False]}
def check(ok, msg):
    if not ok:
        raise RuntimeError(msg)

def dump(name, v):
    (OUT / (name+".json")).write_text(json.dumps(v,indent=2,sort_keys=True)+"\n",encoding="utf-8")

def run(label, argv, cwd=None, required=True, stream=False):
    """Log separate, lossless stdout/stderr. Never insert compiler warnings into XCTest stdout."""
    cmd = list(map(str,argv))
    print("RUN", label, cmd,flush=True)
    t0 = time.time()
    paths = [OUT / (label+"."+k+".log") for k in ("stdout","stderr")]
    with paths[0].open("wb") as out, paths[1].open("wb") as err:
        proc = subprocess.Popen(cmd,cwd=cwd,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        def pump(pipe, target, dest):
            with pipe:
                for line in iter(pipe.readline,b""):
                    target.write(line)
                    if stream: print(line.decode("utf-8","replace").rstrip(),file=dest,flush=True)
        ts = [threading.Thread(target=pump,args=v) for v in [(proc.stdout,out,sys.stdout),(proc.stderr,err,sys.stderr)]]
        for j in ts: j.start()
        rc = proc.wait()
        for j in ts: j.join()
    dump(label+".exit",{"argv":cmd,"exit":rc,"seconds":round(time.time()-t0,3)})
    if required and rc:
        sys.stderr.write(paths[1].read_text(encoding="utf-8",errors="replace")[-2400:])
        raise RuntimeError(f"{label} exited {rc}; see raw logs")
    return rc,[x.read_text(encoding="utf-8",errors="replace") for x in paths]

def gittext(cwd,*args):
    return subprocess.check_output([*GIT,*args],cwd=cwd,stdin=subprocess.DEVNULL).decode("utf-8").strip()

FIVE = {T+c+".swift" for c in TRACE}
DELTA = PINS["blobs"]

def roster(src, label):
    files=sorted((src/T).glob("*.swift"))
    ids=[]
    for f in files:
        text=f.read_text(encoding="utf-8")
        cls=re.search(r"^final class (\w+): XCTestCase \{$",text,re.M)
        methods=re.findall(r"^    func (test\w+)\(",text,re.M)
        if methods:
            check(cls and cls[1]==f.stem, f"unclassified tests: {f}")
            ids.extend(f.stem+"."+m for m in methods)
    ids.sort()
    digest=hashlib.sha256(("\n".join(ids)+"\n").encode()).hexdigest()
    check(len(ids)==len(set(ids))==64 and Counter(x.split(".")[0] for x in ids)==COUNTS and digest==ALL_SHA,"test roster mismatch")
    dump(label+"-expected",{"ids":ids,"sha256":digest,"counts":COUNTS})
    return ids

def trace_instrument(copy,label):
    """Instrument only the temporary package copy made by the unmodified upstream driver, after the pristine A/B suite has been checked."""
    dd=copy/"Tests"/SUITE
    trace_changes={}
    for cls,(method,seed,fn,var,arg,counter) in TRACE.items():
        p=dd/(cls+".swift")
        src=p.read_text(encoding="utf-8")
        lines=[
            '        var __ciTrace: [String] = []',
            '        defer {',
            '            let path = ProcessInfo.processInfo.environment["TIFF_TRACE_DIRECTORY"]!',
            f'            let url = URL(fileURLWithPath: path, isDirectory: true).appendingPathComponent("{cls}.tsv")',
            '            try! (__ciTrace.joined(separator: "\\n") + "\\n").write(to: url, atomically: true, encoding: .utf8)',
            '        }'
        ]
        if label=="baseline":
            orig='\n'.join([
                f'        var {var}: UInt64 = {seed}'+(', decoded = 0' if counter else ''),
                f'        func {fn}(_ {arg}: Int) -> Int {{',
                f'            {var} = {var} &* 6_364_136_223_846_793_005 &+ 1_442_695_040_888_963_407',
                f'            return Int({var} >> 33) % {arg}',
                '        }'
            ])
            repl='\n'.join(lines+[
                f'        var {var}: UInt64 = {seed}'+(', decoded = 0' if counter else ''),
                f'        func {fn}(_ {arg}: Int) -> Int {{',
                f'            {var} = {var} &* 6_364_136_223_846_793_005 &+ 1_442_695_040_888_963_407',
                f'            let result = Int({var} >> 33) % {arg}',
                f'            __ciTrace.append("\\({arg})\\t\\(result)")',
                '            return result',
                '        }'
            ])
        else:
            orig=f'        let {fn} = makeDamageTestRandom(seed: {seed})'
            repl='\n'.join(lines+[
                f'        let __ciGenerator = makeDamageTestRandom(seed: {seed})',
                f'        func {fn}(_ {arg}: Int) -> Int {{',
                f'            let result = __ciGenerator({arg})',
                f'            __ciTrace.append("\\({arg})\\t\\(result)")',
                '            return result',
                '        }'
            ])
        check(src.count(orig)==1 and src.find(orig)>src.find('func '+method+'('),"trace injection would not be a single exact test-only change: "+cls)
        changed=src.replace(orig,repl,1)
        p.write_text(changed,encoding="utf-8")
        trace_changes[cls]={"original_sha256":hashlib.sha256(src.encode()).hexdigest(),"instrumented_sha256":hashlib.sha256(changed.encode()).hexdigest(),"test":method}
    return trace_changes

def child_main():
    """Upstream --prefix hook. In primary mode this is a transparent subprocess forwarding layer; the optional diagnostic modifies only its staged copy."""
    args=sys.argv[2:]
    check(args,"missing upstream tool invocation")
    destination=Path(os.environ["TIFF_OUT"])
    label=os.environ["TIFF_LABEL"]
    phase=os.environ["TIFF_PHASE"]
    if args[:2]==["swift","test"]:
        check("--filter" not in args and "--skip" not in args and "--skip-build" not in args,"official suite was narrowed or did not rebuild")
        check(args[args.index("-c")+1]=="release" and args[args.index("--num-workers")+1]=="1" and "--parallel" in args and "--enable-swift-testing" in args and "-enable-testing" in args,"official Release/worker flags changed")
        copy=Path(args[args.index("--package-path")+1])
        check(copy.name==f"ImageDecodeXPC.{PLATFORM}" and copy.parent.name=="packages","not official sibling copy")
        manifest=(copy/"Package.swift").read_text(encoding="utf-8")
        for text in ['let portableTargets: Set<String> = ["ImageDecodeTIFF", "ImageDecodeTIFFTests", "ImageDecodeValidation"]','let portableProducts: Set<String> = ["BoundedInflate", "PictureCompression"]','let portablePackages: Set<String> = ["BoundedInflate"]']:
            check(text in manifest,"unexpected filtered dependency graph: "+text)
        stamp={"argv":args,"manifest_sha256":hashlib.sha256(manifest.encode()).hexdigest(),"phase":phase,"label":label}
        (destination/(f"{label}-{phase}-staged-manifest.swift")).write_text(manifest,encoding="utf-8")
        if phase=="trace":
            stamp["instrumented"]=trace_instrument(copy,label)
        check(phase in ("full","trace"),"unexpected phase")
        (destination/(f"{label}-{phase}-swift-test.json")).write_text(json.dumps(stamp,indent=2,sort_keys=True)+"\n",encoding="utf-8")
    return subprocess.call(args)

def parse_report(label,phase,rc,logs,report,ids):
    prefix=label+"-"+phase
    testcases=[]
    for path in (report,report.with_name(report.stem+"-swift-testing.xml")):
        if path.is_file():
            shutil.copyfile(path,OUT/(prefix+"-"+path.name))
            testcases.extend(ElementTree.parse(path).iter("testcase"))
    states={k:Counter() for k in ("passed","failed","skipped","executed")}
    for case in testcases:
        cls=case.get("classname","").split(".")[-1]
        name=case.get("name","").removesuffix("()")
        identity=cls+"."+name
        states["executed"][identity]+=1
        status="skipped" if case.find("skipped") is not None else "failed" if case.find("failure") is not None or case.find("error") is not None else "passed"
        states[status][identity]+=1
    expected=Counter(ids)
    # SwiftPM's official one-worker parallel runner emits one "[n/64] Testing <module>.<class>/<method>" per case.
    # Retain exact scheduling identities in addition to XCTest xunit completion.
    scheduled=Counter()
    for log in logs:
        for cls,method in re.findall(r"\[\d+/\d+\]\s+Testing\s+(?:\w+\.)?(\w+)[./](test\w+)",log):
            scheduled[cls+"."+method]+=1
    status=rc==0 and states["executed"]==expected and states["passed"]==expected and not states["failed"] and not states["skipped"] and bool(testcases) and scheduled==expected
    result={"exit":rc,"ok":status,"scheduled":dict(scheduled),**{k:dict(v) for k,v in states.items()}}
    dump(prefix+"-outcome",result)
    return result

def one(src,label,sha,tmp):
    run(label+"-checkout",[*GIT,"checkout","--detach","--force",sha],src)
    check(gittext(src,"rev-parse","HEAD")==sha,"wrong HEAD")
    check(gittext(src,"status","--porcelain")=="","dirty checkout")
    for path,blob in PINS["unchanged"].items():
        check(gittext(src,"ls-tree",sha,"--",path).split()[2]==blob,"unexpected canonical source input: "+path)
    ids=roster(src,label)
    # The source-tree upstream driver owns the official scoped graph, optimization, test runner and xunit generation.
    tool=src/TOOL
    prefix=shlex.join([Path(sys.executable).as_posix(),"-B",Path(__file__).resolve().as_posix(),"--prefix-child"])
    sub,logs=run(label+"-submodules",[sys.executable,"-B",tool,SUITE,"--submodules"],src)
    check(not logs[0].strip(),"upstream suite requires submodules")
    build=src/".build"
    outtrace=tmp/(label+"-tracefiles")
    outtrace.mkdir()
    results={}
    for phase in ("full","trace"):
        check(not build.exists(),"expected a fresh upstream SwiftPM scratch")
        os.environ.update(TIFF_OUT=str(OUT),TIFF_LABEL=label,TIFF_PHASE=phase,TIFF_TRACE_DIRECTORY=str(outtrace))
        rc,logs=run(label+"-"+phase,[sys.executable,"-B",tool,SUITE,"--prefix",prefix],src,required=False,stream=True)
        report=build/(PLATFORM+"-parsers")/(SUITE+".xml")
        results[phase]=parse_report(label,phase,rc,logs,report,ids)
        if build.exists():
            build.rename(tmp/(label+"-"+phase+"-build"))
        check(gittext(src,"status","--porcelain")=="","official isolated suite did not clean sibling copy")
        if not results[phase]["ok"]:
            return {"ok":False,"phases":results}
    traces={}
    for cls,(method,seed,fn,var,arg,counter) in TRACE.items():
        trace=outtrace/(cls+".tsv")
        # Independent arithmetic oracle confirms every actual traced argument and returned value matches the original seed + LCG.
        raw=trace.read_bytes()
        rows=raw.decode("utf-8").splitlines()
        check(len(rows)>500,"too few observed calls: "+cls)
        state=int(seed,0)
        for i,row in enumerate(rows):
            check(re.fullmatch(r"[1-9]\d*\t\d+",row) is not None,"invalid trace row: "+cls)
            bound,value=map(int,row.split("\t"))
            state=(state*6364136223846793005+1442695040888963407)%(1<<64)
            check(value==(state>>33)%bound,"mismatch at "+cls+"["+str(i)+"]")
        shutil.copyfile(trace,OUT/(label+"-"+cls+".tsv"))
        traces[cls]={"test":method,"seed":seed,"calls":len(rows),"sha256":hashlib.sha256(raw).hexdigest(),"oracle_match":True,"last_state":state}
    check(set(p.name for p in outtrace.iterdir())=={c+".tsv" for c in TRACE},"unexpected trace file")
    dump(label+"-trace-summary",traces)
    return {"ok":True,"phases":results,"traces":traces}

def main():
    OUT.mkdir(exist_ok=True)
    os.environ.update(LOOM_PORTABLE="1",GIT_TERMINAL_PROMPT="0",PAGER="cat",GIT_PAGER="cat",NO_COLOR="1")
    for key in ("LOOM_PORTABLE_WEBP","TELEGRAM_ENGINE","TELEGRAM_IOS"):
        os.environ.pop(key,None)
    (OUT/"limitations.txt").write_text("Official upstream tools/test-linux-parsers ImageDecodeTIFFTests native Release, isolated target only, stock platform branches and exact XCTest roster; diagnostic additionally traces actual five mutation-test RNG return values and arguments on CI-only generated package copies; not full-app, native macOS ImageIO comparison, XPC service/WebP/HEIF or UI checks.\n",encoding="utf-8")
    _,v=run("swift-version",["swift","--version"]); _,i=run("swift-target",["swiftc","-print-target-info"])
    triple=json.loads(i[0])["target"]["triple"]
    check(re.search(r"Swift version 6\.4\.4\s",v[0]+v[1]) and re.match(r"^x86_64-.*"+("windows-msvc" if WINDOWS else "linux-gnu"),triple),
          f"wrong compiler or host target: {v}, {triple}")
    dump("machine",{"swift":v,"triple":triple,"platform":platform.platform(),"github_actions":GHA,
                    "ci_sha":os.getenv("GITHUB_SHA"),"run_id":os.getenv("GITHUB_RUN_ID"),"run_attempt":os.getenv("GITHUB_RUN_ATTEMPT"), "config":"release"})
    tmp=Path(tempfile.mkdtemp(prefix="tiff-",dir=os.environ.get("RUNNER_TEMP")))
    check(PINS["base"]==BASE and PINS["base_tree"]==BASE_TREE and FEATURE!=BASE and all(re.fullmatch(r"[a-f0-9]{40}",v) for v in (FEATURE,*TREES.values())),"incorrect immutable refs")
    helper=T+"DamageTestRandom.swift"
    check(set(DELTA)==FIVE|{helper,LF} and DELTA[helper][0] is None and DELTA[LF][0] is not None,"unexpected file scope")
    src=tmp/"s"
    src.mkdir()
    run("git-init",[*GIT,"init","-q"],src)
    run("git-upstream",[*GIT,"remote","add","upstream",UP],src)
    run("git-fork",[*GIT,"remote","add","fork",FORK],src)
    run("sparse-init",[*GIT,"sparse-checkout","init","--cone"],src)
    run("sparse-set",[*GIT,"sparse-checkout","set",PK,"packages/BoundedInflate","packages/PlatformServices","tools"],src)
    run("fetch-base",[*GIT,"fetch","--no-tags","--depth=1","--filter=blob:none","upstream",BASE],src)
    run("fetch-feature",[*GIT,"fetch","--no-tags","--depth=2","--filter=blob:none","fork",FEATURE],src)
    check([BASE] == gittext(src,"rev-list","--parents","-n","1",FEATURE).split()[1:],"exact pinned upstream must be a candidate parent")
    check(all(gittext(src,"rev-parse",rev+"^{tree}")==tree for rev,tree in TREES.items()),"source tree mismatch")
    check(set(gittext(src,"diff","--name-only",BASE,FEATURE).splitlines())==set(DELTA),"not approved scope")
    for path,pair in DELTA.items():
        for rev,pin in zip((BASE,FEATURE),pair):
            row=gittext(src,"ls-tree",rev,"--",path)
            check((row.split()[2] if row else None)==pin,"source object mismatch: "+path)
    dump("revisions",{"base":BASE,"candidate":FEATURE,"trees":TREES,"blobs":DELTA,"unchanged":PINS["unchanged"],"expected_sha256":ALL_SHA})
    run("diff-check",[*GIT,"diff","--check",BASE,FEATURE],src)
    # Always retain both sides, even if a baseline/candidate test fails.
    outcomes={}
    for label,sha in (("baseline",BASE),("candidate",FEATURE)):
        try: outcomes[label]=one(src,label,sha,tmp)
        except Exception as e:
            outcomes[label]={"ok":False,"error":str(e)}
            print(f"{label}: {e}",file=sys.stderr,flush=True)
            leftovers=src/".build"
            if leftovers.exists():
                leftovers.rename(tmp/(label+"-leftover-build"))
    exact=False
    if all(x["ok"] for x in outcomes.values()):
        exact=all((OUT/("baseline-"+c+".tsv")).read_bytes()==(OUT/("candidate-"+c+".tsv")).read_bytes() for c in TRACE)
    passed=all(x["ok"] for x in outcomes.values()) and exact
    dump("comparison",{"ok":passed,"baseline":BASE,"candidate":FEATURE,"trace_exact_match":exact,"suites":outcomes})
    check(passed,"paired verification failed; see stage exit files, raw logs, xunit and trace artifacts")
    print(f"{triple}: 64/64 primary and 64/64 diagnostic on both pinned revisions; identical traced calls per method; all actual values match independent oracle",flush=True)

if __name__=="__main__":
    if len(sys.argv)>1 and sys.argv[1]=="--prefix-child":
        sys.exit(child_main())
    try:
        main()
    finally:
        if OUT.is_dir():
            dump("file-digests",{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(OUT.iterdir()) if p.is_file() and p.name!="file-digests.json"})
