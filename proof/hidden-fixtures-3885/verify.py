"""Paired, unfiltered, native Release HiddenSpaceTests XCTest on fixed source trees; Python stdlib only."""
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

BASE = "add7deccb0ef17d3c969a98f98c650dfcec565b4"
BASE_TREE = "30f279c82085c762c8a79a5e8eebaf1a2c1938ac"
PINS = json.loads((Path(__file__).with_name("sources.json")).read_text(encoding="utf-8"))
FEATURE = PINS["candidate"]
TREES = {BASE: BASE_TREE, FEATURE: PINS["candidate_tree"]}
UP = "https://github.com/TelegramMessenger/telegram-macos.git"
FORK = "https://github.com/Aerennel/telegram-macos.git"
PK = "packages/HiddenChats"
T = PK + "/Tests/HiddenSpaceTests/"
LF = "tools/lint-swift-size.baseline.json"
SCOPED = {"HiddenSpace"+c+"Tests" for c in ("Gate", "KnownAnswer", "Sealed", "Store", "UniformSlots")}
FIVE = {T+c+".swift" for c in SCOPED}
DELTA = PINS["blobs"]
ALL_SHA = "072f155a51e3f79b53cd277e3453bf841204a4d243d61d08d9d1516ed7265783"
LINUX_SHA = "6f521b67696565ad03ff53fcd577026ccf4994aff9a2ff7f07764a9669b8ac9e"
COUNTS = {"HiddenSpaceStoreTests":24,"CryptoVectorTests":10,"HiddenSpaceKnownAnswerTests":10,
          "HiddenSpaceGateTests":9,"HiddenSpaceUniformSlotsTests":8,"HiddenSpaceSealedTests":2}
WINDOWS_ONLY = {"HiddenSpaceStoreTests."+k for k in (
    "testWritingWaitsForAnotherReaderOfTheHeader", "testATemporaryFileHeldForAMomentIsRemoved",
    "testRemoveWaitsForAnotherReaderOfAFile", "testRemoveLeavesOnlyTheFileThatStaysLocked",
    "testAFileThatStaysLockedIsLeftAsItWas")}
# An extra fresh XCTest process after the mandatory full run covers all five
# fixture lifecycles again, including the direct directory creation and reopen.
LIFECYCLE = [
    "HiddenSpaceGateTests.testASpaceCreatedByAnotherStoreIsNotRememberedAsRejected",
    "HiddenSpaceKnownAnswerTests.testPaddedFilesKeepTheBigEndianLengthPrefix",
    "HiddenSpaceSealedTests.testSealedFilesSurviveReopeningAndChangingThePhrase",
    "HiddenSpaceStoreTests.testPrepareCreatesTheSameLayoutForEveryInstall",
    "HiddenSpaceUniformSlotsTests.testEverySlotLooksTheSameWhetherUsedOrNot",
]
ROOT = Path.cwd()
OUT = ROOT / "hidden-results"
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
    # Gate/Store/UniformSlots/Sealed/KnownAnswer file fixture code may change, but
    # every original method must remain. Compile-time Windows-only methods are
    # not skips: both revisions must execute all cases supported by this host.
    files = sorted((src/T).rglob("*.swift"))
    names = []
    for f in files:
        cls = None
        for line in f.read_text(encoding="utf-8").splitlines():
            c = re.match(r"final class (\w+): \w+ \{",line)
            if c: cls=c[1]
            m = re.match(r"    func (test\w+)\(",line)
            if m:
                check(cls == f.stem and cls in COUNTS, f"unclassified test in {f}")
                names.append(cls+"."+m[1])
    ids = sorted(names)
    digest = lambda ids: hashlib.sha256(("\n".join(ids)+"\n").encode()).hexdigest()
    check(len(ids)==len(set(ids)) and digest(ids)==ALL_SHA and Counter(n.split(".")[0] for n in ids)==COUNTS,
          f"{label}: source test roster mismatch: {len(ids)}, {digest(ids)}")
    if not WINDOWS: ids = [n for n in ids if n not in WINDOWS_ONLY]
    check(digest(ids)==(ALL_SHA if WINDOWS else LINUX_SHA),"unexpected native roster")
    dump(label+"-expected",{"ids":ids,"sha256":digest(ids),"counts":Counter(n.split(".")[0] for n in ids)})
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
    check({d["fileSystem"][0]["identity"] for d in man["dependencies"]}=={"platformservices","boundedinflate"},"wrong portable dependencies")
    check({p["name"] for p in man["products"]}=={"HiddenSpace"},"wrong portable products")
    targets={t["name"]:t for t in man["targets"]}
    check(set(targets)=={"HiddenSpace","HiddenSpaceArgon2","HiddenSpaceTests"},"wrong portable targets")
    check(not targets["HiddenSpaceTests"].get("exclude",[]),"unexpected test excludes")
    # Same host and checkout path, but distinct fresh scratch directories to force both Release builds.
    flags=["--package-path",pkg,"--scratch-path",scratch,"--manifest-cache","none","--build-system","native","-c","release","-j","3"]
    rc,log=run(label+"-tests",["swift","test",*flags],required=False,stream=True)
    full=parse(label,rc,log,ids)
    if full["ok"]:
        pattern="|".join(name.split(".")[1]+"$" for name in LIFECYCLE)
        rc,log=run(label+"-repeat-tests",["swift","test",*flags,"--skip-build","--filter",pattern],required=False,stream=True)
        repeat=parse(label+"-repeat",rc,log,LIFECYCLE)
        if not repeat["ok"]:
            full={**full,"ok":False,"supplemental_failure":True}
        # A separate extra test file in the CI workspace, identical on both
        # sides, exercises the actual concrete fixtures. No original source
        # is patched, and the original full run above cannot include it.
        probe=src/T/"FixtureProbe.swift"
        check(not probe.exists(),"unexpected tracked or pre-existing probe file")
        probe.write_bytes(Path(__file__).with_name("FixtureProbe.swift").read_bytes())
        try:
            rc,log=run(label+"-probe-tests",["swift","test",*flags,"--filter","HiddenSpaceFixtureProbe.testFreshRootsPreparationAndTeardown"],required=False,stream=True)
            evidence=parse(label+"-probe",rc,log,["HiddenSpaceFixtureProbe.testFreshRootsPreparationAndTeardown"])
            if not evidence["ok"]:
                full={**full,"ok":False,"supplemental_failure":True}
        finally:
            probe.unlink()
        check(gittext(src,"status","--porcelain")=="","supplemental probe dirtied original source")
    return full

def main():
    OUT.mkdir(exist_ok=True)
    os.environ.update(LOOM_PORTABLE="1",GIT_TERMINAL_PROMPT="0",PAGER="cat",GIT_PAGER="cat",NO_COLOR="1")
    os.environ.pop("TELEGRAM_ENGINE",None)
    os.environ.pop("TELEGRAM_IOS",None)
    (OUT/"limitations.txt").write_text("Unfiltered native Release HiddenSpaceTests, standard portable graph with no staged Telegram engine. Five file-sharing tests are compiled only on Windows in both revisions. Only native POSIX builds check UNIX file permissions; only Darwin checks excluded-from-backup. No harness skips, missing permissions simulated, or changes to test settings. Not an engine-backed HiddenChatsTests, macOS, full-app, physical UI or VoiceOver run.\n",encoding="utf-8")
    _,v=run("swift-version",["swift","--version"]); _,i=run("swift-target",["swiftc","-print-target-info"])
    triple=json.loads(i[0])["target"]["triple"]
    check(re.search(r"Swift version 6\.4\.4\s",v[0]+v[1]) and re.match(r"^x86_64-.*"+("windows-msvc" if WINDOWS else "linux-gnu"),triple),
          f"wrong compiler or host target: {v}, {triple}")
    dump("machine",{"swift":v,"triple":triple,"platform":platform.platform(),"github_actions":GHA,
                    "ci_sha":os.getenv("GITHUB_SHA"),"run_id":os.getenv("GITHUB_RUN_ID"),"run_attempt":os.getenv("GITHUB_RUN_ATTEMPT"), "config":"release"})
    tmp=Path(tempfile.mkdtemp(prefix="hs-",dir=os.environ.get("RUNNER_TEMP")))
    check(re.fullmatch(r"[a-f0-9]{40}",FEATURE) and FEATURE!=BASE and all(re.fullmatch(r"[a-f0-9]{40}",x) for x in TREES.values()),"invalid immutable refs")
    check(PINS["base"]==BASE and PINS["base_tree"]==BASE_TREE,"baseline pin mismatch")
    helper=T+"HiddenSpaceTestCase.swift"
    check(set(DELTA)==FIVE|{helper,LF} and DELTA[helper][0] is None and DELTA[LF][0] is not None,"unexpected file scope")
    check(all(len(v)==2 and re.fullmatch(r"[0-9a-f]{40}",v[1]) and (v[0] is None or re.fullmatch(r"[0-9a-f]{40}",v[0])) for v in DELTA.values()),"bad immutable blob pins")
    check(all(DELTA[p][0] is not None for p in FIVE),"not existing suites")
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
    dump("revisions",{"base":BASE,"candidate":FEATURE,"trees":TREES,"blobs":DELTA,"expected_sha256":ALL_SHA if WINDOWS else LINUX_SHA})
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
    n=63 if WINDOWS else 58
    print(f"{triple}: {n}/{n} passed ({n-10}/{n-10} scoped), 0 skipped/failed at each pinned revision",flush=True)

if __name__=="__main__":
    try:
        main()
    finally:
        if OUT.is_dir():
            dump("file-digests",{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(OUT.iterdir()) if p.is_file() and p.name!="file-digests.json"})
