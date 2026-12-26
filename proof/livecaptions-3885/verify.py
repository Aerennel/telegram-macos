"""Reproduce the two unfiltered native LiveCaptions portable test runs; Python stdlib only."""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

BASE = "781c15562d4551176f1ca27372a832a67ce98e99"
FEATURE = "13218e3e1ff8838034a254c239a02afea7a4f2ab"
TREES = {BASE: "93da3551958a88700b1eec78f5a9392fa4e44f62", FEATURE: "da600b1e99b017092248951af52c64717388adfc"}
UP = "https://github.com/TelegramMessenger/telegram-macos.git"
FORK = "https://github.com/Aerennel/telegram-macos.git"
PK = "packages/LiveCaptions"
T = PK + "/Tests/LiveCaptionsStreamsTests/"
CORE = PK + "/Tests/LiveCaptionsCoreTests/"
LF = "tools/lint-swift-size.baseline.json"
DELTA = {
    T+"CaptionHelperSessionTests.swift": ("b693f23ef6c11fd3be2b760ea2939c16f85adbc7", "20c8c07c5ffdffeb5bafc3d6b5293ab7493cdec2"),
    T+"CaptionStreamsTests.swift": ("cbb9b10d45a9006ee12e030426b2e7cb55eef3b0", "0de170addde28bd2a01579b5c8c11e47de4de63a"),
    T+"CaptionStreamFixtures.swift": (None, "2a08a554a0c97dcdfdd40fefa7aa29bd1e7007c7"),
    LF: ("688af8a1792b6e3c8c74c014e2eb68430850eeae", "fd5ed3d59df62fa5c3add48290246bd70af64666"),
}
ROSTER_SHA = "67bb603bd11fda0acd56967045b896e734a6af05780ef08bd166c457b705a87c"
COUNTS = {"CaptionHelperSessionTests":8,"CaptionStreamsTests":8,"CaptionMessagesTests":13,
          "LiveCaptionsClientTests":14,"CallCaptionsEngineTests":11,"CaptionResamplerTests":6,
          "CaptionResamplerReferenceTests":2}
CORE_EXCLUDE = {"CaptionProcessTests.swift","CaptionRecognizerTests.swift","LiveCaptionsKnownAnswerTests.swift","LiveCaptionsCorpusTests.swift"}
ROOT = Path.cwd()
OUT = ROOT / "captions-results"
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
    files = sorted((testdir/"LiveCaptionsStreamsTests").glob("*.swift"))
    files += sorted(f for f in (testdir/"LiveCaptionsCoreTests").glob("*.swift") if f.name not in CORE_EXCLUDE)
    names = []
    for f in files:
        cls = None
        for line in f.read_text(encoding="utf-8").splitlines():
            c = re.fullmatch(r"final class (\w+): XCTestCase \{",line)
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
    check({p["name"] for p in man["products"]}=={"LiveCaptions"},"wrong portable products")
    targets={t["name"]:t for t in man["targets"]}
    check(set(targets)=={"LiveCaptions","LiveCaptionsContract","LiveCaptionsStreams","LiveCaptionsStreamsTests","CallCaptionsEngineTests"},"wrong portable targets")
    check(set(targets["CallCaptionsEngineTests"]["exclude"])==CORE_EXCLUDE,"wrong portable test excludes")
    # Distinct scratch roots guarantee a real build for both revisions; no filtered tests.
    flags=["--package-path",pkg,"--scratch-path",scratch,"--manifest-cache","none","--build-system","native","-j","3"]
    rc,log=run(label+"-tests",["swift","test",*flags],required=False,stream=True)
    return parse(label,rc,log,ids)

def main():
    OUT.mkdir(exist_ok=True)
    os.environ.update(LOOM_PORTABLE="1",GIT_TERMINAL_PROMPT="0",PAGER="cat",GIT_PAGER="cat",NO_COLOR="1")
    os.environ.pop("TELEGRAM_ENGINE",None)
    os.environ.pop("TELEGRAM_IOS",None)
    (OUT/"limitations.txt").write_text("Official LOOM_PORTABLE=1 graph on this host only. No TinyASR recognition/model, helper process, native macOS, GUI, or full application run.\n",encoding="utf-8")
    _,v=run("swift-version",["swift","--version"]); _,i=run("swift-target",["swiftc","-print-target-info"])
    triple=json.loads(i[0])["target"]["triple"]
    check(re.search(r"Swift version 6\.4\.4\s",v[0]+v[1]) and re.match(r"^x86_64-.*"+("windows-msvc" if WINDOWS else "linux-gnu"),triple),
          f"wrong compiler or host target: {v}, {triple}")
    dump("machine",{"swift":v,"triple":triple,"platform":platform.platform(),"github_actions":GHA})
    tmp=Path(tempfile.mkdtemp(prefix="cc-",dir=os.environ.get("RUNNER_TEMP")))
    src=tmp/"s"
    src.mkdir()
    run("git-init",[*GIT,"init","-q"],src)
    run("git-upstream",[*GIT,"remote","add","upstream",UP],src)
    run("git-fork",[*GIT,"remote","add","fork",FORK],src)
    run("sparse-init",[*GIT,"sparse-checkout","init","--cone"],src)
    run("sparse-set",[*GIT,"sparse-checkout","set",PK,"packages/PlatformServices","packages/BoundedInflate"],src)
    run("fetch-base",[*GIT,"fetch","--no-tags","--depth=1","--filter=blob:none","upstream",BASE],src)
    run("fetch-feature",[*GIT,"fetch","--no-tags","--depth=2","--filter=blob:none","fork",FEATURE],src)
    check(gittext(src,"rev-parse",FEATURE+"^")==BASE,"candidate does not directly descend from pinned upstream")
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
    dump("comparison",{"ok":passed,"baseline":BASE,"candidate":FEATURE,"suites":outcomes})
    check(passed,"paired verification failed; see stage exit files, raw logs, and per-revision outcomes")
    print(f"{triple}: 62/62 passed, 0 skipped/failed at each pinned revision",flush=True)

if __name__=="__main__":
    main()
