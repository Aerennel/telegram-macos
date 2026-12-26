#!/usr/bin/env python3
"""Fork-only Linux QA for #4163. Run from the workflow's checkout parent; requires Docker.
All compiler inputs are public pinned sources; instrumentation below exists only in disposable
worktrees. Empty-CAS and seeded-CAS arms use identical flags, binary, mount paths and CPU quota.
No CAS, .build, executables, modules, credentials or user home are uploaded or reused."""
import gzip
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shlex
import shutil
import signal
import statistics
import subprocess as sp
import sys
import tempfile
import time
import uuid

APP = "99dc5cf6743a3f6d08cb2a173b167b655b853b4d"
LOOM = "fb400507b4e70264100d06f407308a78361f4046"
# Identical to Telegram's own .github/workflows/isolated-parsers-linux.yml at APP.
IMAGE = "swift:6.4.4-noble@sha256:bebbd782deedca01bba833c13bc9c59fdedfe021d6ef297d257e2ea316998a64"
PACKAGE = "packages/LoomTelegram"
ROOT = PACKAGE + "/Sources/LoomTelegram/"
LIB = ROOT + "LoomTelegramResources.swift"
MAIN = PACKAGE + "/Sources/loom-screens/main.swift"
DESIGN = ROOT + "Resources/design.md"
PRELUDE = ROOT + "Resources/prelude.loom"
SOURCE = "/work/app/"
PRODUCTS = "/work/build/products"
PINNED = {LIB:"533c6e06ebc83d3b7f22ab89ffbea63293f694ad",
          MAIN:"7380eb3c1895f3c4608d15fbe75fed927fb291e6",
          DESIGN:"8bc97e6e0b15d3f11b665f5dd80d3530e57ddf81",
          PRELUDE:"a121382dbf82d099be5f83b68427fd50aebdefe9",
          PACKAGE + "/Package.swift":"e1a875cf2b2a219bc4114dd64e90cbea87cc9fc4"}
PROBE = b"""
// QA-only instrumentation: read the actual product's path and bundle, not a surrogate.
public enum TelegramCache4163 {
    private static func body() -> String { "private-A" }
    public static var lines: [String] {
        [body(), LoomTelegramResources.source.path, LoomTelegramResources.bundle.resourceURL!.path]
    }
}
"""
API = b'\npublic extension TelegramCache4163 { static var newMember: String { "public-B" } }\n'
ENTRY = b'if arguments == [arguments[0], "--qa-4163"] {\n    print(TelegramCache4163.lines.joined(separator: "\\n"))\n    exit(0)\n}\n'
MARK = b"\nQA-only bundled markdown mutation: cache-4163.\n"
PHASES = ("clean", "noop", "private", "private-undo", "public", "public-undo", "resource", "resource-undo")
STOCK = {"testEveryLanguageHasItsOwnForms","testATextForZeroComesFirstAndTheGeneralOneLast","testNumbersBeyond32Bits"}
FLAGS = ["--package-path", SOURCE + PACKAGE, "--scratch-path", PRODUCTS, "-c", "debug",
         "--build-system", "swiftbuild", "--manifest-cache", "none", "--jobs", "4",
         "-Xswiftc", "-Rcache-compile-job", "-v"]
BUILD = ["swift","build",*FLAGS,"--product","loom-screens"]
TEST = ["swift","test",*FLAGS,"--filter","PluralFormsTests"]
GIB = 1024**3
CACHE_CAP, SCRATCH_CAP, FREE_FLOOR = 4*GIB, 8*GIB, 2*GIB
MAX_RAW, MAX_PACKED = 160*1024**2, 100*1024**2
E = Path("evidence").resolve()
REPORT = {"scope":"Linux x86_64 LoomTelegram/loom-screens Debug ONLY, at the pinned revisions; not the full app, Windows, cross-machine, different roots, normal checkout, or deployment evidence.",
          "app":APP,"loom":LOOM,"image":IMAGE,"command":BUILD,"pairs":["empty/seeded","seeded/empty","empty/seeded"],
          "configuration":"Identical cache-enabled settings in both arms. Only previously populated builtin CAS vs empty CAS differs; not the cost/benefit of enabling caching by default.",
          "rows":{}}
class Gate(RuntimeError): pass
def need(test, message):
    if not test: raise Gate(message)
def text(cmd):
    return sp.check_output(cmd, text=True, timeout=60, stdin=sp.DEVNULL).strip()
def git(repo, *args):
    return text(["git","-C",str(repo),*args])
def sha(data):
    return hashlib.sha256(data).hexdigest()
def digest(file):
    with file.open("rb") as f: return hashlib.file_digest(f, "sha256").hexdigest()
def save():
    (E/"report.json").write_text(json.dumps(REPORT,sort_keys=True,indent=2)+"\n")
def size(path):
    return int(text(["du","-sB1",str(path)]).split()[0])
def replace(data, was, becomes):
    need(data.count(was)==1, "source edit anchor missing or ambiguous")
    return data.replace(was,becomes)
def checkrepo(app):
    loom=app/"packages/Loom"
    for repo,pin,upstream in ((app,APP,"telegram-macos"),(loom,LOOM,"Loom")):
        need(git(repo,"rev-parse","HEAD")==pin, "incorrect revision: "+str(repo))
        need(git(repo,"remote","get-url","origin").removesuffix(".git")=="https://github.com/TelegramMessenger/"+upstream, "unexpected origin")
        need(not git(repo,"status","--short","--untracked-files=all","--ignored=matching"), "worktree not pristine: "+str(repo))
    need(git(app,"ls-tree","HEAD","packages/Loom").split()[:3]==["160000","commit",LOOM],"wrong Loom gitlink")
    for path,blob in PINNED.items():
        need(git(app,"hash-object",path)==blob, "incorrect source blob: "+path)
def originals(app):
    return {p:(app/p).read_bytes() for p in (LIB,MAIN,DESIGN)}
def phase(app, orig, label):
    values=dict(orig)
    values[LIB]+=PROBE
    old=b"let arguments = CommandLine.arguments\n"
    values[MAIN]=replace(orig[MAIN],old,old+ENTRY)
    if label=="private": values[LIB]=replace(values[LIB],b'"private-A"',b'"private-B"')
    elif label=="public":
        values[LIB]+=API
        values[MAIN]=replace(values[MAIN],b"TelegramCache4163.lines.joined",b"(TelegramCache4163.lines + [TelegramCache4163.newMember]).joined")
    elif label=="resource": values[DESIGN]+=MARK
    else: need(label in PHASES, "unknown phase")
    for p,data in values.items():
        if (app/p).read_bytes()!=data: (app/p).write_bytes(data)
    return values
def restore(app, orig):
    for p,data in orig.items():
        if (app/p).read_bytes()!=data: (app/p).write_bytes(data)
    checkrepo(app)

# The tagged frontend prints an input hit before deciding whether the entire batch can replay.
# Therefore a key lookup alone, "Cache hit", cache size, or lower build time proves nothing.
# Require producer miss + consumer hit on the same unique real source/key, and a materialized
# object for that source/target explicitly reported as replayed. Never infer from Clang or
# from aggregate SwiftBuild counters if this command did not expose per-source provenance.
SGR = re.compile(r"\x1b\[[0-9;]*m") # actual Swift 6.4.4 cold trace formatting
LOC = r"(?:(?:<unknown>|/[^\n]+?):\d+(?::\d+)?:\s*)?"
KEY = re.compile(LOC+r"remark: cache (hit|miss) for input file '([^'\n]+)': key '([^'\s]+)'\s*$")
OBJ = re.compile(LOC+r"remark: replay output file '([^'\n]+)': id '([^'\s]+)'\s*$")
MAPPED = re.compile(r"""(?<![A-Za-z0-9_-])-(?:f?(?:debug|file|coverage|macro)-prefix-map|scanner-prefix-map|cache-replay-prefix-map)(?![A-Za-z0-9_-])""")
TIMER = re.compile(r"^QA_TIME real=(\d+\.\d+) user=(\d+\.\d+) sys=(\d+\.\d+)$")
def target_source(s):
    p=PurePosixPath(s)
    return s==str(p) and p.is_relative_to(SOURCE+ROOT) and ".." not in p.parts and p.suffix==".swift"
def argvals(argv,flag):
    return [argv[i+1] for i,t in enumerate(argv[:-1]) if t==flag]
def scratch_file(scratch,path):
    p=PurePosixPath(path)
    if scratch is None or not p.is_relative_to(PRODUCTS) or ".." in p.parts: return None
    local=(scratch/p.relative_to("/work/build")).resolve()
    if not local.is_relative_to(scratch.resolve()) or not local.is_file() or local.stat().st_size>1024*1024: return None
    return local
def compilation(argv,scratch):
    # The SwiftBuild verbose stream flushes per completed task. Only a genuine object
    # frontend invocation, not the planning driver, module emitter, or a nearby task,
    # can open a scope for this gate. Ambiguous batching or opaque argv do not qualify.
    if not argv or PurePosixPath(argv[0]).name!="swift-frontend" or ("-c" not in argv and "-emit-object" not in argv): return {}
    if argvals(argv,"-module-name")!=["LoomTelegram"] or "-cache-compile-job" not in argv: return {}
    src=argvals(argv,"-primary-file"); dest=argvals(argv,"-o")
    def listfile(flag):
        vals=argvals(argv,flag)
        if len(vals)!=1:return []
        f=scratch_file(scratch,vals[0])
        return f.read_text().splitlines() if f else []
    if not src: src=listfile("-primary-filelist")
    if not dest: dest=listfile("-output-filelist")
    if len(src)!=len(set(src)) or not src: return {}
    if len(src)==len(dest) and len(dest)==len(set(dest)):
        mapping=dict(zip(src,dest))
    elif not dest:
        mapping={}
        names=argvals(argv,"-output-file-map")+argvals(argv,"-supplementary-output-file-map")
        if len(names)!=1:return {}
        f=scratch_file(scratch,names[0])
        if not f:return {}
        m=json.loads(f.read_text())
        if not isinstance(m,dict):return {}
        for p in src:
            if isinstance(m.get(p),dict) and isinstance(m[p].get("object"),str):mapping[p]=m[p]["object"]
        if len(set(mapping.values()))!=len(mapping):return {}
    else: return {}
    return {f:o for f,o in mapping.items() if target_source(f) and PurePosixPath(o).is_relative_to(PRODUCTS)
            and ".." not in PurePosixPath(o).parts and target_object(PurePosixPath(o))
            and PurePosixPath(o).name in (PurePosixPath(f).stem+".o",PurePosixPath(f).name+".o")}
def events(lines,scratch=None):
    out={"hit":set(),"miss":set(),"objects":set(),"cache_sources":set(),"scoped_misses":set(),"scoped_replayed":set(),
         "cache_commands":0,"generic_hits":0,"generic_misses":0,"scoped_swb_hits":0,
         "scoped_swb_replays":set(),"scoped_swb_outputs":set(),"scoped_miss_cmds":set(),"_argv":{},
         "literal_log_markers":{"SwiftCompile":0,"SwiftEmitModule":0,"Ld":0},"time":None}
    scope={}; keys={}; outputs={}; command=None; result=None
    for line in lines:
        plain=SGR.sub("",line)
        # The frontend emits a separate ANSI reset-only line after diagnostics. Preserve
        # a proven task boundary only across that color control, never a real blank line.
        if SGR.search(line) and not plain.strip(): continue
        s=plain.strip()
        need("cache replay failed:" not in s.lower() and not MAPPED.search(s),"replay failure or prefix remapping in raw log")
        match=KEY.fullmatch(s)
        if match:
            state,src,key=match.groups()
            if target_source(src): out[state].add((src,key))
            if src in scope:
                if state=="miss":
                    out["scoped_misses"].add((src,key,scope[src]))
                    out["scoped_miss_cmds"].add((src,key,scope[src],command))
                else: keys.setdefault(src,set()).add(key)
            continue
        match=OBJ.fullmatch(s)
        if match:
            dest,cid=match.groups()
            out["objects"].add((dest,cid))
            for src,obj in scope.items():
                if dest==obj and result is None:
                    outputs.setdefault(src,[]).append(cid)
                if dest==obj and len(keys.get(src,()))==1:
                    key=next(iter(keys[src]))
                    out["scoped_replayed"].add((src,key,obj,cid))
            continue
        if s in ("Cache hit","Cache miss"):
            out["generic_hits" if s=="Cache hit" else "generic_misses"]+=1
            if scope:
                # Verified tagged SWB performs object replay and only then prints Cache hit.
                # This is task-level (not key-level) evidence. A subsequent identical
                # opposite/duplicate marker in the same scope makes it ambiguous.
                if result is not None:
                    out["scoped_swb_replays"]={r for r in out["scoped_swb_replays"] if r[2]!=command}
                    out["scoped_swb_outputs"]={r for r in out["scoped_swb_outputs"] if r[2]!=command}
                    scope={};keys={};outputs={};command=None;result=None
                else:
                    result=s
                    if s=="Cache hit":
                        out["scoped_swb_hits"]+=1
                        out["scoped_swb_replays"].update((src,obj,command) for src,obj in scope.items())
                        # SwiftBuild 6.4.4 prints replayed output IDs before the task hit.
                        # One unambiguous exact object ID in that same command is required.
                        for src,ids in outputs.items():
                            if len(ids)==1 and re.fullmatch(r"llvmcas://[0-9a-f]{64}",ids[0]):
                                out["scoped_swb_outputs"].add((src,scope[src],command,ids[0]))
            # This message is also emitted before invoking a missed frontend. It is
            # deliberately NOT keyed output-replay evidence and cannot open a scope.
            continue
        # Any new task, command, progress header, unexplained output, or blank line
        # ends the old association. This is intentionally conservative about log formats.
        scope={};keys={};outputs={};command=None;result=None
        # SwiftBuild can interleave status prose and argv on one physical line. Only
        # shell-parse a line beginning with a supported compiler executable token;
        # a malformed genuine compiler command still stops rather than opening a scope.
        if re.match(r"(?:/usr/bin/)?(?:swift-frontend|swiftc)(?=\s|$)",s) and re.search(r"(?<![\w-])-cache-compile-job(?![\w-])",s):
            tokens=shlex.split(s)
            if tokens and PurePosixPath(tokens[0]).name in ("swiftc","swift-frontend") and "-cache-compile-job" in tokens:
                argv=[t for t in tokens if t not in ("-Xfrontend","-Xclang")]
                paths=argvals(argv,"-cas-path")+[t.split("=",1)[1] for t in argv if t.startswith("-cas-path=")]
                need(paths and set(paths)=={"/work/cas/builtin"},"cache-bearing Swift command not bound to mounted builtin CAS")
                scope=compilation(argv,scratch)
                if scope:
                    # Fingerprint exact physical frontend argv, no path or option normalization.
                    command=sha(json.dumps(tokens,separators=(",",":")).encode())
                    if command in out["_argv"]:
                        # Repeated target job command text is insufficient to identify one replay.
                        out["scoped_swb_replays"]={r for r in out["scoped_swb_replays"] if r[2]!=command}
                        out["scoped_swb_outputs"]={r for r in out["scoped_swb_outputs"] if r[2]!=command}
                        scope={};command=None;continue
                    out["_argv"][command]=tokens
                    out["cache_sources"].update(scope)
                    out["cache_commands"]+=1
        for op in out["literal_log_markers"]:
            if re.match(r"^"+op+r"\s",s): out["literal_log_markers"][op]+=1
        timing=TIMER.fullmatch(s)
        if timing:
            need(out["time"] is None,"ambiguous build timing")
            out["time"]=dict(zip(("wall","user","sys"),map(float,timing.groups())))
    return out
def target_object(path):
    # A project's ancestor may also be called LoomTelegram.build. Only the target
    # immediately owning its Objects(-normal)/[arch]/file is evidence for LoomTelegram.
    parts=path.parts
    for i in range(len(parts)-1,0,-1):
        if parts[i] in ("Objects","Objects-normal"):
            return parts[i-1] in ("LoomTelegram.build","LoomTelegram-t.build") and len(parts)-i in (2,3) and not any(p.endswith(".build") for p in parts[i+1:])
    return False
def replay(seed, consumer, app, scratch, require_direct=True):
    need(seed["cache_commands"] and consumer["cache_commands"],"cannot attribute compiler commands to mounted CAS; inconclusive")
    proved=[]
    for src,key,dest,cid in sorted(consumer["scoped_replayed"]):
        if (src,key,dest) not in seed["scoped_misses"] or any(m==src for m,_ in consumer["miss"]): continue
        source=app/src.removeprefix(SOURCE)
        if not target_source(src) or not source.resolve().is_relative_to((app/ROOT).resolve()) or not source.is_file(): continue
        if sum(1 for _ in (app/ROOT).rglob(source.name))!=1: continue
        local=scratch/PurePosixPath(dest).relative_to("/work/build")
        if not local.resolve().is_relative_to(scratch.resolve()) or not local.is_file(): continue
        with local.open("rb") as f:
            if f.read(4)!=b"\x7fELF": continue
        file_sha=digest(local)
        if seed["produced_objects"].get(dest)==file_sha:
            proved.append({"source":src,"key":key,"object":dest,"id":cid,"object_sha256":file_sha})
    if require_direct: need(proved,"no attributable materialized LoomTelegram Swift object replay across independent checkouts; no timings qualify")
    return proved
def producer_objects(ev,scratch):
    objects={}
    for _,_,dest in ev["scoped_misses"]:
        file=scratch/PurePosixPath(dest).relative_to("/work/build")
        if not file.resolve().is_relative_to(scratch.resolve()) or not file.is_file(): continue
        with file.open("rb") as f:
            if f.read(4)!=b"\x7fELF": continue
        objects[dest]=digest(file)
    return objects
def summarize_event(ev):
    return {k:sorted(v) if isinstance(v,set) else v for k,v in ev.items() if not k.startswith("_")}

VERSION_CHECK = r"""
set -euo pipefail
test "$(id -u)" -ne 0
test "$(pwd -P)" = /work/app
test "$(realpath "$TMPDIR")" = /work/build/tmp
printf '#!/bin/sh\nexit 0\n' > "$TMPDIR/exec-check"; chmod 700 "$TMPDIR/exec-check"; "$TMPDIR/exec-check"; rm "$TMPDIR/exec-check"
printf 'UID=%s TMPDIR=%s\n' "$(id -u)" "$TMPDIR"; cat /etc/os-release
swift --version; swiftc -print-target-info; swift package --version
swift package --package-path /work/app/packages/LoomTelegram --scratch-path /work/build/preflight --manifest-cache none dump-package > /work/build/verified-manifest.json
grep -q '"LoomTelegram"' /work/build/verified-manifest.json; echo EXEC_MANIFEST_OK
for t in swift swiftc swift-frontend swift-build clang; do sha256sum "$(readlink -f "$(command -v "$t")")"; done
swiftc -frontend -help-hidden | grep -E -- '(^| )-(Rcache-compile-job|cache-compile-job|cas-path)( |$)'
"""
CLOCKED = r"""
set -eu
TIMEFORMAT='QA_TIME real=%3R user=%3U sys=%3S'
time "$@"
"""
PROBE_SH = r"""
set -euo pipefail
mapfile -t bins < <(find /work/build/products -type f -name loom-screens -executable -print | sort -u)
test "$(printf '%s\n' "$bins" | head -c 1)" = /
test "$(printf '%s\n' "${bins[@]}" | wc -l)" = 1
exe="$bins"
test "$(od -An -tx1 -N4 "$exe" | tr -d ' \n')" = 7f454c46
out="$("$exe" --qa-4163)"
printf '%s\n' "$out" > /work/build/probe-lines
bundle="$(sed -n '3p' /work/build/probe-lines)"
case "$(realpath -e -- "$bundle")" in /work/build/products/*) ;; *) exit 43;; esac
printf 'QA_BEGIN\n%s\n' "$out"
sha256sum -- "$bundle/design.md" "$bundle/prelude.loom" "$exe"
printf 'QA_END\n'
# Use the production loom-screens entry point, not just the QA switch. Always compile
# fresh bytecode; stale success must fail the one/two/undo comparison.
r=/work/build/semantic-fixture
mkdir -p "$r/Sources/Fixture/Loom"
for marker in one two one; do
    mkdir "$r/out" "$r/local"
    printf 'title ""\n\nLabel(text: "%s", role: .headline)\n' "$marker" > "$r/Sources/Fixture/Loom/sample.loom"
    "$exe" "$r/Sources/Fixture/Loom" "$r/out" "$r/local" >&2
    test -s "$r/out/sample.loomb"
    printf 'LOOMB-%s %s\n' "$marker" "$(sha256sum "$r/out/sample.loomb" | cut -d' ' -f1)"
    rm -r -- "$r/out" "$r/local"
done
"""

ENV = {"HOME":"/work/build/home","XDG_CACHE_HOME":"/work/build/home/.cache","LC_ALL":"C","TZ":"UTC",
       "TMPDIR":"/work/build/tmp","TEMP":"/work/build/tmp","TMP":"/work/build/tmp","SWIFT_DETERMINISTIC_HASHING":"1",
       "EnableSwiftCachingByDefault":"YES","EnableClangCachingByDefault":"YES","EnableSwiftExplicitModulesByDefault":"YES",
       "CompilationCachingCASPath":"/work/cas","EnableDebugActivityLogs":"YES"}
def dockerargs(app,scratch,cas,tag):
    need(os.getuid()!=0,"refusing root")
    return ["docker","run","--rm","--name",tag,"--platform","linux/amd64","--network","none","--read-only",
            "--cap-drop","ALL","--security-opt","no-new-privileges","--user",f"{os.getuid()}:{os.getgid()}",
            "--pids-limit","768","--cpus","4","--memory","12g","--tmpfs","/tmp:rw,noexec,nosuid,nodev,size=512m",
            "--workdir","/work/app","-v",f"{app}:/work/app:ro","-v",f"{scratch}:/work/build:rw","-v",f"{cas}:/work/cas:rw",
            *[s for k,v in ENV.items() for s in ("-e",k+"="+v)],"--entrypoint","/bin/bash",IMAGE,"-c"]
def native(label,app,scratch,cas,script,args=(),limit=600):
    need(re.fullmatch(r"[a-z0-9-]+",label) is not None, "unsafe evidence label")
    tag="qa4163-"+uuid.uuid4().hex[:16]
    cmd=[*dockerargs(app,scratch,cas,tag),script,"qa4163",*args]
    raw=scratch.parent/("log-"+label)
    remaining=min(time.monotonic()+limit,DEADLINE)
    need(remaining>time.monotonic()+5, "experiment reached its 105-minute stop")
    need(size(scratch)<SCRATCH_CAP and size(cas)<CACHE_CAP and shutil.disk_usage(scratch).free>FREE_FLOOR,"scratch/CAS/disk budget")
    print("start",label,flush=True)
    try:
        # Keep raw output off the Actions console (untrusted command lines cannot issue workflow commands).
        with raw.open("xb") as f:
            p=sp.Popen(cmd,stdout=f,stderr=sp.STDOUT,stdin=sp.DEVNULL,start_new_session=True)
            try:
                while p.poll() is None:
                    need(time.monotonic()<remaining,"timed out: "+label)
                    need(raw.stat().st_size<MAX_RAW,"raw compiler log exceeds cap: "+label)
                    need(shutil.disk_usage(scratch).free>FREE_FLOOR,"disk below floor: "+label)
                    time.sleep(.5)
            finally:
                if p.poll() is None:
                    sp.run(["docker","rm","-f",tag],stdout=sp.DEVNULL,stderr=sp.DEVNULL,timeout=20,check=False)
                    if p.poll() is None: os.killpg(p.pid,signal.SIGKILL)
                    p.wait(timeout=10)
        need(raw.stat().st_size<=MAX_RAW,"raw output exceeded cap; truncated evidence cannot qualify")
        need(p.returncode==0,f"{label} exited {p.returncode}; see its raw log")
        need(size(cas)<CACHE_CAP and size(scratch)<SCRATCH_CAP,"end-of-command capacity exceeded")
    finally:
        if raw.exists():
            keep=E/(label+".log.gz")
            # Bounded prefix only on pathological failures; never label a truncated log complete.
            length=raw.stat().st_size
            with raw.open("rb") as src,gzip.open(keep,"xb",compresslevel=2) as dst:
                left=min(length,MAX_RAW)
                while left:
                    b=src.read(min(1024**2,left))
                    if not b: break
                    dst.write(b); left-=len(b)
            if length>MAX_RAW:
                REPORT.setdefault("truncated_logs",[]).append(label)
            raw.unlink()
            if sum(p.stat().st_size for p in E.glob("*.log.gz"))>MAX_PACKED:
                keep.unlink()
                raise Gate("total compressed evidence cap reached; omitted "+label)
    return keep
def lines(log):
    with gzip.open(log,"rt",encoding="utf-8",errors="replace") as f: yield from f

KEY_TOOL = r"""
set -euo pipefail
cd /work/app/packages
tool="$(command -v swift-cache-tool)"
sha256sum "$(readlink -f "$tool")"
# Verify the prior action AND all its cached objects in a pristine *copy* of
# the seed CAS, before letting key derivation add even lookup metadata.
"$tool" -cache-tool-action validate-outputs -cas-path /work/cas/builtin /work/build/qa-seed-keys.json
echo QA_SEED_ACTION_VALIDATED
# Derive the keys from exactly the emitted candidate compiler argv, as data.
# Do not execute that argv as a compiler command.
"$tool" -cache-tool-action print-output-keys -cas-path /work/cas/builtin -- "$@" >/work/build/qa-derived-keys.json
printf 'QA_DERIVED_KEYS_BEGIN\n'; cat /work/build/qa-derived-keys.json; printf '\nQA_DERIVED_KEYS_END\n'
"""
def candidate_swb(seed, consumer, app, scratch):
    # The pinned SwiftBuild compiler task emits its exact frontend argv and bare Cache hit
    # only after replayCachedCommandImpl successfully materializes all job outputs. That
    # is still not an explicit primary key. Link the same exact argv, primary source and
    # object path to a seed miss, then independently derive/validate the key.
    proved=[]
    for src,key,dest,cmd in sorted(seed["scoped_miss_cmds"]):
        if (src,dest,cmd) not in consumer["scoped_swb_replays"] or any(m==src for m,_ in consumer["miss"]): continue
        ids=[cid for f,obj,cmd_id,cid in consumer["scoped_swb_outputs"] if (f,obj,cmd_id)==(src,dest,cmd)]
        if len(ids)!=1 or not re.fullmatch(r"llvmcas://[0-9a-f]{64}",key): continue
        source=app/src.removeprefix(SOURCE)
        if not target_source(src) or not source.resolve().is_relative_to((app/ROOT).resolve()) or not source.is_file(): continue
        if sum(1 for _ in (app/ROOT).rglob(source.name))!=1: continue
        local=scratch/PurePosixPath(dest).relative_to("/work/build")
        if not local.resolve().is_relative_to(scratch.resolve()) or not local.is_file(): continue
        with local.open("rb") as f:
            if f.read(4)!=b"\x7fELF": continue
        d=digest(local)
        if seed["produced_objects"].get(dest)==d and seed["_argv"].get(cmd)==consumer["_argv"].get(cmd):
            proved.append({"source":src,"key":key,"object":dest,"argv_sha256":cmd,"object_sha256":d,"replayed_object_cas_id":ids[0],
                           "kind":"swb task hit + explicit object ID + independently derived key and validated seed action"})
    return proved
def verify_key_tool(log, p):
    s="".join(lines(log))
    need(s.count("QA_SEED_ACTION_VALIDATED\n")==1,"untouched seed action validation missing")
    m=re.findall(r"^QA_DERIVED_KEYS_BEGIN\n(.*?)\nQA_DERIVED_KEYS_END$",s,re.M|re.S)
    need(len(m)==1,"no unambiguous cache-tool key inventory")
    rows=json.loads(m[0])
    need(isinstance(rows,list),"invalid cache-tool output inventory")
    entries=[r for r in rows if isinstance(r,dict) and r.get("Input")==p["source"]]
    need(len(entries)==1 and entries[0].get("CacheKey")==p["key"],"candidate key differs from observed producer miss")
    outputs=entries[0].get("Outputs")
    need(isinstance(outputs,list) and any(isinstance(v,dict) and v.get("Kind")=="object" and v.get("Path")==p["object"] for v in outputs),"derived key does not identify the exact replayed object")
    need(sum(1 for v in outputs if isinstance(v,dict) and v.get("Kind")=="object")==1,"ambiguous derived object")
def corroborated_swb(label,seed,consumer,app,scratch,pristine,expected):
    candidates=candidate_swb(seed,consumer,app,scratch)
    need(candidates,"no matching same-task SwiftBuild replay; no qualified benchmark")
    # Keep one deterministic witness per clean warm arm; any verifier failure is
    # inconclusive, never an invitation to accept an arbitrary global cache hit.
    p=candidates[0]
    argv=consumer["_argv"][p["argv_sha256"]]
    need(argv[0]=="/usr/bin/swift-frontend","unexpected frontend executable path")
    proof=scratch.parent/("proof-cas-"+label);proof.mkdir()
    try:
        sp.run(["cp","-a","--reflink=auto",str(pristine/"builtin"),str(proof/"builtin")],check=True,timeout=180)
        need(inputs(proof/"builtin")==expected and inputs(pristine/"builtin")==expected,"verifier CAS not identical to immutable seed")
        (scratch/"qa-seed-keys.json").write_text(json.dumps([{"Input":p["source"],"CacheKey":p["key"],"Outputs":[{"Kind":"object","Path":p["object"]}]}]))
        log=native(label+"-key-tool",app,scratch,proof,KEY_TOOL,argv,limit=120)
        verify_key_tool(log,p)
        need(digest(scratch/PurePosixPath(p["object"]).relative_to("/work/build"))==p["object_sha256"],"key verifier changed native output")
        need(inputs(pristine/"builtin")==expected,"immutable producer CAS changed during verification")
        return [p]
    finally:
        shutil.rmtree(proof)


def stocktests(log):
    found=[]
    for s in lines(log):
        m=re.match(r"^\s*Test Case '([^']+)' (passed|failed|skipped)\b",s)
        if m:
            test=re.fullmatch(r"(?:LoomTelegramTests\.)?PluralFormsTests[. ](test\w+)",m[1])
            need(test is not None and m[2]=="passed", "unexpected/failed/skipped stock test")
            found.append(test[1])
    need(len(found)==len(STOCK) and set(found)==STOCK,"three exact stock XCTest cases were not observed passing")
    return sorted(found)
def probe(log,app,values,label):
    raw="".join(lines(log))
    section=re.findall(r"^QA_BEGIN\n(.*?)^QA_END$",raw,re.M|re.S)
    need(len(section)==1, "executable probe not present/ambiguous")
    p=section[0].splitlines()
    has_api=label=="public"
    need(len(p)==6+has_api, "unexpected real executable response")
    need(p[:2]==[("private-B" if label=="private" else "private-A"),SOURCE+ROOT+"Resources"],"stale source body or incorrect #filePath")
    bundle=PurePosixPath(p[2])
    need(bundle.is_relative_to(PRODUCTS) and ".." not in bundle.parts,"bundle outside fresh scratch")
    if has_api: need(p[3]=="public-B","public declaration/caller not rebuilt")
    digests=[]
    for line in p[3+has_api:]:
        m=re.fullmatch(r"([a-f0-9]{64})  (/.+)",line); need(m is not None,"bad digest line")
        digests.append(m.groups())
    need(digests[:2]==[(sha(values[DESIGN]),str(bundle/"design.md")),(digest(app/PRELUDE),str(bundle/"prelude.loom"))],"stale bundled resource")
    triples=re.findall(r"^LOOMB-(one|two) ([0-9a-f]{64})$",raw,re.M)
    need(len(triples)==3 and [x for x,_ in triples]==["one","two","one"] and triples[0]==triples[2] and triples[0][1]!=triples[1][1],"native generated output edit/undo failed")
    return {"body":p[0],"source":p[1],"bundle":p[2],"api":p[3] if has_api else None,
            "resources":[h for h,_ in digests[:2]],"loomb":[h for _,h in triples],
            "exe_sha256":digests[2][0]}
def semantic(p):
    return {k:v for k,v in p.items() if k!="exe_sha256"} # record, don't assume ELF bit-for-bit determinism
def inputs(cas):
    # Fingerprint exact file bytes before and after each copy; never persist tree/CAS itself.
    files={}
    for f in cas.rglob("*"):
        need(not f.is_symlink() and (f.is_file() or f.is_dir()),"nonregular CAS member")
        if f.is_file(): files[f.relative_to(cas).as_posix()]=digest(f)
    need(files,"empty builtin compiler CAS")
    return sha(json.dumps(files,sort_keys=True).encode()),len(files)
def fresh(root):
    root.mkdir(); (root/"tmp").mkdir(); (root/"home").mkdir()
def run():
    global DEADLINE
    DEADLINE=time.monotonic()+105*60
    seed,client=(Path(s).resolve() for s in ("seed","client"))
    for app in (seed,client): checkrepo(app)
    for path in (".git",LIB,"packages/Loom/.git","packages/Loom/Package.swift"):
        need(not os.path.samefile(seed/path,client/path), "checkouts share physical source: "+path)
    REPORT["sha256_driver"]=digest(Path(__file__).resolve())
    REPORT["checkout"]={"app_gitlink":git(seed,"ls-tree","HEAD","packages/Loom"),"source_inodes":[(app/LIB).stat().st_ino for app in (seed,client)],
                        "tracked_blobs":PINNED}
    REPORT["env"]=ENV
    (E/"runner.txt").write_text("\n\n".join(text(cmd) for cmd in (["uname","-a"],["lscpu"],["free","-h"],["df","-h","."],["nproc"]))+
        "\n\nTop 20 process names, no arguments/environment:\n"+"\n".join(text(["ps","-eo","comm,pcpu,pmem","--sort=-pcpu"]).splitlines()[:21])+
        "\nHosted co-tenancy and kernel file cache not controlled. No intentional competing workflow on this VM.\n")
    sp.run(["docker","pull","--platform","linux/amd64",IMAGE],check=True,timeout=540,stdin=sp.DEVNULL)
    inspect=json.loads(text(["docker","image","inspect",IMAGE]))[0]
    need(inspect["Os"]=="linux" and inspect["Architecture"]=="amd64" and any(v.endswith("@"+IMAGE.split("@")[1]) for v in inspect["RepoDigests"]),"unexpected platform or image digest")
    REPORT["image_id"]=inspect["Id"]
    orig={a:originals(a) for a in (seed,client)}
    need(orig[seed]==orig[client],"producer and consumer differ")
    with tempfile.TemporaryDirectory(prefix="qa4163-",dir=os.environ.get("RUNNER_TEMP")) as t:
        temp=Path(t).resolve(); shared=temp/"producer-cas"; shared.mkdir()
        def sandbox(name):
            s=temp/("scratch-"+name); fresh(s); return s
        pre=sandbox("preflight"); empty=temp/"preflight-cas"; empty.mkdir()
        l=native("preflight",seed,pre,empty,VERSION_CHECK,limit=120)
        pretext="".join(lines(l)); need("EXEC_MANIFEST_OK" in pretext and re.search(r"Swift version 6\.4\.4(?:\s|$)",pretext),"exact Swift/exec-manifest preflight missing")
        shutil.rmtree(pre); shutil.rmtree(empty)
        seed_events=None; seed_id=None; sem_seed=None
        def cohort(name,app,store,full,seeded,stock=False):
            scratch=sandbox(name); records=REPORT["rows"][name]={}
            try:
                outcome=None
                for item in (PHASES if full else ("clean",)):
                    values=phase(app,orig[app],item)
                    label=f"{name}-{item}"
                    ev=events(lines(native(label,app,scratch,store,CLOCKED,BUILD,limit=620)),scratch)
                    need(ev["time"] is not None,"no in-container Swift build timing")
                    if item=="clean" and not seeded:
                        ev["produced_objects"]=producer_objects(ev,scratch)
                    rec=records[item]={"events":summarize_event(ev),"cas_bytes":size(store),"scratch_bytes":size(scratch)}
                    save()
                    if item=="clean":
                        if seeded:
                            rec["proven_replays"]=replay(seed_events,ev,app,scratch,require_direct=False)
                            if not rec["proven_replays"]:
                                rec["proven_replays"]=corroborated_swb(label,seed_events,ev,app,scratch,shared,seed_id)
                        else:
                            need(ev["cache_commands"] and {f for f,_ in ev["miss"]} & ev["cache_sources"] and ev["produced_objects"] and (store/"builtin").is_dir(),"empty-CAS target misses/materialized outputs with matching Swift target/source provenance not demonstrated")
                        if name=="producer":
                            need(ev["time"]["wall"]<=420,"producer too slow for bounded qualification")
                    lp=native(label+"-semantic",app,scratch,store,PROBE_SH,limit=90)
                    chk=rec["probe"]=probe(lp,app,values,item); save()
                    if item=="clean":
                        outcome=ev,semantic(chk)
                        if sem_seed is not None: need(outcome[1]==sem_seed,"fresh output differs from producer")
                    elif item=="noop" or item.endswith("-undo"):
                        need(semantic(chk)==outcome[1],"original semantics did not return after "+item)
                    print(name,item,"build seconds",ev["time"]["wall"],"target keys (hit,miss)",len(ev["hit"]),len(ev["miss"]),flush=True)
                if stock:
                    records["stock_xctest"]=stocktests(native(name+"-stock",app,scratch,store,CLOCKED,TEST,limit=720))
                return outcome
            finally:
                restore(app,orig[app]); shutil.rmtree(scratch)
        seed_events,sem_seed=cohort("producer",seed,shared,False,False)
        seed_id=inputs(shared/"builtin")
        REPORT["producer"]={"builtin_inventory_sha256":seed_id[0],"files":seed_id[1],"bytes":size(shared/"builtin")}
        save()
        def arm(name,warm,full=True,stock=False):
            dst=temp/("cas-"+name); dst.mkdir()
            try:
                need(not any(dst.iterdir()),"CAS not initially empty")
                if warm:
                    begin=time.monotonic()
                    sp.run(["cp","-a","--reflink=auto",str(shared/"builtin"),str(dst/"builtin")],check=True,timeout=180)
                    REPORT.setdefault("copy_seconds",{})[name]=time.monotonic()-begin
                    need(inputs(dst/"builtin")==seed_id,"seeded CAS copy is not byte-identical")
                _,sem=cohort(name,client,dst,full,warm,stock)
                need(sem==sem_seed and inputs(shared/"builtin")==seed_id,"producer sources/seed changed")
            finally: shutil.rmtree(dst)
        # No paired benchmark work until replay reaches a real executable and matches native output.
        arm("qualifier",True,full=False)
        for i,order in enumerate(((False,True),(True,False),(False,True)),1):
            for seeded in order:
                arm(f"p{i}-"+("seeded" if seeded else "empty"),seeded,stock=i==3)
            for item in PHASES:
                a,b=(REPORT["rows"][f"p{i}-{m}"][item] for m in ("empty","seeded"))
                need(semantic(a["probe"])==semantic(b["probe"]),f"A/B output or paths differ: pair {i}/{item}")
                if item=="clean":
                    cold={tuple(p) for p in a["events"]["scoped_misses"] if not any(h==p[0] for h,_ in a["events"]["hit"])}
                    need(any((p["source"],p["key"],p["object"]) in cold for p in b["proven_replays"]),"empty-CAS control did not miss a replayed key")
        summary={}
        for p in PHASES:
            summary[p]={}
            for m in ("empty","seeded"):
                rows=[REPORT["rows"][f"p{i}-{m}"][p] for i in (1,2,3)]
                t=[r["events"]["time"]["wall"] for r in rows]
                summary[p][m]={"samples_seconds":t,"median":statistics.median(t),"range":[min(t),max(t)]}
        REPORT["measured"]=summary
        REPORT["result"]="qualified package-only; use raw median AND range regardless of direction; seed/copy cost reported separately"
def selftest():
    src=SOURCE+ROOT+"Thing.swift"; dest=PRODUCTS+"/LoomTelegram.build/Objects/Thing.o"
    command="swift-frontend -frontend -c -module-name LoomTelegram -primary-file "+src+" -o "+dest+" -cache-compile-job -cas-path /work/cas/builtin"
    with tempfile.TemporaryDirectory() as d:
        app=Path(d)/"app"; b=Path(d)/"b"
        f=app/src.removeprefix(SOURCE); f.parent.mkdir(parents=True); f.write_text("// fixture")
        obj=b/PurePosixPath(dest).relative_to("/work/build"); obj.parent.mkdir(parents=True); obj.write_bytes(b"\x7fELF fixture for parser controls only")
        def ev(state, out=dest):
            return events([command,f"remark: cache {state} for input file '{src}': key 'k'",
                           f"remark: replay output file '{out}': id 'abc'"])
        seed=ev("miss"); seed["produced_objects"]=producer_objects(seed,b)
        status="Discovering Swift tasks after 'Compiling Example.swift ... "+command
        need(not events([status])["cache_commands"],"interleaved status line opened a compiler scope")
        cmd_id=next(iter(seed["_argv"]))
        cid="llvmcas://"+"a"*64
        msg=f"remark: replay output file '{dest}': id '{cid}'"
        need(events([command,msg,"Cache hit"])["scoped_swb_outputs"]=={(src,dest,cmd_id,cid)},"no scoped object ID")
        for malformed in [[command,status,msg,"Cache hit"],[command,msg,msg,"Cache hit"],
                          [command,"Cache hit",msg],[command,msg,"Cache hit","Cache miss"],
                          [command,msg,"Cache hit",command]]:
            need(not events(malformed)["scoped_swb_outputs"],"ambiguous SWB object ID accepted")
        need(len(replay(seed,ev("hit"),app,b))==1,"positive parser control")
        for flag in [chr(39)+"-scanner-prefix-map"+chr(39), chr(34)+"-debug-prefix-map=/x=/y"+chr(34)]:
            try: events([command+" "+flag])
            except Gate: continue
            raise Gate("quoted prefix mapping accepted")
        bad_target=PurePosixPath(PRODUCTS+"/LoomTelegram.build/Debug/OtherTarget.build/Objects-normal/x86_64/Thing.o")
        need(not target_object(bad_target),"foreign target under project .build accepted")
        unrelated=events([command.replace(src,"/work/app/unrelated.swift"),f"remark: cache hit for input file \'{src}\': key \'k\'",f"remark: replay output file \'{dest}\': id \'id\'"])
        try: replay(seed,unrelated,app,b)
        except Gate: pass
        else: raise Gate("unrelated command accepted")
        hit=f"remark: cache hit for input file '{src}': key 'k'"
        ro=f"remark: replay output file '{dest}': id 'abc'"
        for candidate in (events([command]),ev("hit",dest+".other"),ev("miss"),events([command,hit,"Cache hit"]),
                          events([command.replace(" -c "," -emit-module "),hit,ro]),
                          events([command,hit,"swift-frontend -emit-module -module-name Other",ro])):
            try: replay(seed,candidate,app,b)
            except Gate: continue
            raise Gate("false-positive evidence accepted")
    print("Parser controls passed; synthetic controls are not native evidence.")
if __name__=="__main__":
    if sys.argv[1:]==["--self-test"]: selftest()
    else:
        if len(sys.argv)!=1: raise SystemExit("usage: shared-cache-4163.py [--self-test]")
        E.mkdir(exist_ok=False); selftest()
        try: run()
        except (Gate,sp.SubprocessError,OSError,ValueError) as exc:
            REPORT["result"]="stopped; no qualified benchmark/comparable speed claim"
            REPORT["reason"]=str(exc)
            print(REPORT["result"]+": "+str(exc),file=sys.stderr)
            raise SystemExit(1)
        finally: save()
