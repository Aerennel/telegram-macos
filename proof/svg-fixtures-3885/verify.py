"""Paired, unfiltered, native Release Svg XCTest on fixed source trees; Python stdlib only."""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
import threading
import time

BASE = "4ba7e7f015b7503876685db6105d2f0acc0b3462"
BASE_TREE = "ffb54a41d03f45718b1ce389b07543daaded57d7"
PINS = json.loads((Path(__file__).with_name("sources.json")).read_text(encoding="utf-8"))
FEATURE = PINS["candidate"]
TREES = {BASE: BASE_TREE, FEATURE: PINS["candidate_tree"]}
UP = "https://github.com/TelegramMessenger/telegram-macos.git"
FORK = "https://github.com/Aerennel/telegram-macos.git"
PK = "packages/Svg"
T = PK + "/Tests/SvgTests/"
LF = "tools/lint-swift-size.baseline.json"
FOUR = {T+c+".swift" for c in ("SvgColorPictureTests", "SvgEffectTests", "SvgLettersTests", "SvgMarkersTests")}
DELTA = PINS["blobs"]
ROSTER_SHA = "6dd989d0ea7270099ded1739e3ce8b1df5d9b677cfffea2fd443de7cbeb55b85"
COUNTS = {"SvgColorPictureTests":12,"SvgEffectTests":21,"SvgLettersTests":10,"SvgMarkersTests":4,
          "SvgPlaybackTests":4,"SvgDamagedFileTests":3,"SvgPreflightTests":3,"SvgTests":17}
ROOT = Path.cwd()
OUT = ROOT / "svg-results"
GIT = ["git","-c","core.longpaths=true","-c","core.autocrlf=false"]
WINDOWS = platform.system() == "Windows"
GHA = os.getenv("GITHUB_ACTIONS") == "true"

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

def roster(src, label):
    testdir = src/PK/"Tests"
    files = sorted(testdir.rglob("*.swift"))
    names = []
    for f in files:
        cls = None
        for line in f.read_text(encoding="utf-8").splitlines():
            c = re.fullmatch(r"final class (\w+): (?:XCTestCase|SvgPixelTestCase) \{",line)
            if c: cls=c[1]
            m = re.match(r"    func (test\w+)\(",line)
            if m:
                check(cls is not None, f"unclassified test in {f}")
                names.append(cls+"."+m[1])
    ids = sorted(names)
    digest = hashlib.sha256(("\n".join(ids)+"\n").encode()).hexdigest()
    check(len(ids)==len(set(ids)) and digest==ROSTER_SHA and Counter(n.split(".")[0] for n in ids)==COUNTS,
          f"{label}: source test roster mismatch: {len(ids)}, {digest}")
    dump(label+"-expected",{"ids":ids,"sha256":digest,"counts":COUNTS})
    return ids

def parse(label, rc, logs, ids):
    states = {"started":Counter(),"passed":Counter(),"failed":Counter(),"skipped":Counter()}
    for line in (line for log in logs for line in log.splitlines()):
        if not line.startswith("Test Case '"): continue
        m=re.fullmatch(r"Test Case '(?:\w+\.)?(\w+\.test\w+)' (started|passed|failed|skipped)(?:\s.*)?",line)
        check(m is not None, f"{label}: unrecognized XCTest case record {line!r}")
        states[m[2]][m[1]]+=1
    totals=[(int(n),int(f)) for log in logs for n,f in re.findall(r"^\s*Executed (\d+) tests?, with (\d+) failures?",log,re.M)]
    expected=Counter(ids)
    ok = rc==0 and states["started"]==expected and states["passed"]==expected and not states["failed"] and not states["skipped"] and (len(ids),0) in totals
    result={"exit":rc,"ok":bool(ok),"totals":totals,**{k:dict(v) for k,v in states.items()}}
    for k in ("started","passed"):
        result["missing_"+k]=dict(expected-states[k]); result["extra_"+k]=dict(states[k]-expected)
    dump(label+"-outcome",result)
    return result

def one(src, label, sha, scratch):
    run(label+"-checkout",[*GIT,"checkout","--detach","--force",sha],src)
    check(gittext(src,"rev-parse","HEAD")==sha,"wrong HEAD")
    check(gittext(src,"diff","--name-only",sha,"--")=="" and gittext(src,"ls-files","--others","--exclude-standard")=="","dirty checkout")
    ids=roster(src,label)
    pkg=src/PK
    _, outputs=run(label+"-manifest",["swift","package","--manifest-cache","none","--package-path",pkg,"dump-package"])
    man=json.loads(outputs[0])
    check({d["fileSystem"][0]["identity"] for d in man["dependencies"]}=={"platformservices"},"wrong portable dependencies")
    check({p["name"] for p in man["products"]}=={"Svg","SvgPlayback"},"wrong portable products")
    targets={t["name"]:t for t in man["targets"]}
    check(set(targets)=={"Svg","SvgTests","SvgPlayback","SvgPlaybackTests"},"wrong portable targets")
    check(not any(targets[t].get("exclude",[]) for t in ("SvgTests","SvgPlaybackTests")),"unexpected test excludes")
    # Same host and checkout path, but distinct fresh scratch directories to force both Release builds.
    flags=["--package-path",pkg,"--scratch-path",scratch,"--manifest-cache","none","--build-system","native","-c","release","-j","3"]
    rc,log=run(label+"-tests",["swift","test",*flags],required=False,stream=True)
    return parse(label,rc,log,ids)

def main():
    OUT.mkdir(exist_ok=True)
    os.environ.update(LOOM_PORTABLE="1",GIT_TERMINAL_PROMPT="0",PAGER="cat",GIT_PAGER="cat",NO_COLOR="1")
    os.environ.pop("TELEGRAM_ENGINE",None)
    os.environ.pop("TELEGRAM_IOS",None)
    (OUT/"limitations.txt").write_text("Unfiltered native Release Svg + SvgPlayback tests on this host only, standard portable graph with PathRaster. Per upstream, only Linux checks prepared-byte hashes for angle-dependent documents; both platforms still check the byte counts. No test cases excluded. No macOS PlatformRasterMac, GPU/visual inspection or full Telegram application run.\n",encoding="utf-8")
    _,v=run("swift-version",["swift","--version"]); _,i=run("swift-target",["swiftc","-print-target-info"])
    triple=json.loads(i[0])["target"]["triple"]
    check(re.search(r"Swift version 6\.4\.4\s",v[0]+v[1]) and re.match(r"^x86_64-.*"+("windows-msvc" if WINDOWS else "linux-gnu"),triple),
          f"wrong compiler or host target: {v}, {triple}")
    dump("machine",{"swift":v,"triple":triple,"platform":platform.platform(),"github_actions":GHA,
                    "ci_sha":os.getenv("GITHUB_SHA"),"run_id":os.getenv("GITHUB_RUN_ID"),"run_attempt":os.getenv("GITHUB_RUN_ATTEMPT"), "config":"release"})
    tmp=Path(tempfile.mkdtemp(prefix="sv-",dir=os.environ.get("RUNNER_TEMP")))
    check(re.fullmatch(r"[a-f0-9]{40}",FEATURE) and FEATURE!=BASE and all(re.fullmatch(r"[a-f0-9]{40}",x) for x in TREES.values()),"invalid immutable refs")
    check(PINS["base"]==BASE and PINS["base_tree"]==BASE_TREE,"baseline pin mismatch")
    others=set(DELTA)-FOUR-{LF}
    check(FOUR <= set(DELTA) and len(others)==1 and all(p.startswith(T) and p.endswith(".swift") and "/" not in p[len(T):] and DELTA[p][0] is None for p in others),"unexpected file scope")
    check(all(len(v)==2 and re.fullmatch(r"[0-9a-f]{40}",v[1]) and (v[0] is None or re.fullmatch(r"[0-9a-f]{40}",v[0])) for v in DELTA.values()),"bad immutable blob pins")
    check(all(DELTA[p][0] is not None for p in FOUR),"not existing suites")
    src=tmp/"s"
    src.mkdir()
    run("git-init",[*GIT,"init","-q"],src)
    run("git-upstream",[*GIT,"remote","add","upstream",UP],src)
    run("git-fork",[*GIT,"remote","add","fork",FORK],src)
    run("sparse-init",[*GIT,"sparse-checkout","init","--cone"],src)
    run("sparse-set",[*GIT,"sparse-checkout","set",PK,"packages/PlatformServices","packages/BoundedInflate"],src)
    run("fetch-base",[*GIT,"fetch","--no-tags","--depth=1","--filter=blob:none","upstream",BASE],src)
    run("fetch-feature",[*GIT,"fetch","--no-tags","--depth=2","--filter=blob:none","fork",FEATURE],src)
    check([BASE] == gittext(src,"rev-list","--parents","-n","1",FEATURE).split()[1:],"exact pinned upstream must be a candidate parent")
    check(all(gittext(src,"rev-parse",rev+"^{tree}")==tree for rev,tree in TREES.items()),"source tree mismatch")
    check(set(gittext(src,"diff","--name-only",BASE,FEATURE).splitlines())==set(DELTA),"not the approved scope")
    for path, pair in DELTA.items():
        for rev, pin in zip((BASE,FEATURE),pair):
            row=gittext(src,"ls-tree",rev,"--",path)
            check((row.split()[2] if row else None)==pin,"source object mismatch: "+path)
    dump("revisions",{"base":BASE,"candidate":FEATURE,"trees":TREES,"blobs":DELTA,"expected_sha256":ROSTER_SHA})
    run("diff-check",[*GIT,"diff","--check",BASE,FEATURE],src)
    outcomes={}
    for label,sha in (("baseline",BASE),("candidate",FEATURE)):
        try: outcomes[label]=one(src,label,sha,tmp/("b-"+label))
        except Exception as e:
            outcomes[label]={"ok":False,"error":str(e)}
            print(f"{label}: {e}",file=sys.stderr,flush=True)
    passed=all(x["ok"] for x in outcomes.values())
    first,second=(outcomes[k] for k in ("baseline","candidate"))
    failure_pair=None
    if all("failed" in v and "skipped" in v for v in (first,second)):
        bf,sf=map(set,(first["failed"],second["failed"]))
        failure_pair={"same_failure_ids":sorted(bf&sf),"candidate_only_failure_ids":sorted(sf-bf),"baseline_only_failure_ids":sorted(bf-sf),
                      "baseline_skipped":sorted(first["skipped"]),"candidate_skipped":sorted(second["skipped"])}
    dump("comparison",{"ok":passed,"baseline":BASE,"candidate":FEATURE,"failure_id_comparison":failure_pair,"suites":outcomes})
    check(passed,"paired verification failed; see stage exit files, raw logs, and per-revision outcomes")
    print(f"{triple}: 74/74 passed (47/47 scoped), 0 skipped/failed at each pinned revision",flush=True)

if __name__=="__main__":
    try:
        main()
    finally:
        if OUT.is_dir():
            dump("file-digests",{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(OUT.iterdir()) if p.is_file() and p.name!="file-digests.json"})
