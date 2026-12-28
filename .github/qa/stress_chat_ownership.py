#!/usr/bin/env python3
"""Exercise the real stress-chat CLI with disposable stand-in app processes.

No launcher functions are patched. Gated launches use a scheduling-only Python
profile hook at the CLI's actual readiness-poll sleep; ordinary launches do not.
No network, user account, existing caches, desktop interaction or real Telegram.
"""
import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import platform
import runpy
import shutil
import signal
import subprocess
import sys
import tempfile
import time


def gated_cli():
    # Enter the original, unmodified executable script with its own argv & import path.
    cli = Path(sys.argv[2]).resolve()
    gate = Path(os.environ["STRESS_QA_CONTROL"])
    state = Path(os.environ["STRESS_CHAT_CACHE"]) / "running.json"
    def profile(frame, event, arg):
        if event != "c_call" or arg is not time.sleep or Path(frame.f_code.co_filename).name != "launcher.py":
            return
        try:
            if int((gate / "started").read_text()) != json.loads(state.read_text())["pid"]:
                return
        except (OSError, ValueError, KeyError):
            return
        sys.setprofile(None)
        (gate / "waiter-paused").touch()
        until = time.monotonic() + 120
        while not (gate / "resume").exists():
            if time.monotonic() > until:
                raise TimeoutError("QA scheduling barrier was not released")
            time.sleep(.025)
    sys.argv = sys.argv[2:]
    sys.path.insert(0, str(cli.parent))
    sys.setprofile(profile)
    try:
        runpy.run_path(str(cli), run_name="__main__")
    finally:
        sys.setprofile(None)


# This executable implements only the sample root/peer readiness protocol. It
# writes facts for outside observation, including its PID and receipt of SIGTERM.
APP = r"""
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <signal.h>
#ifdef _WIN32
#include <windows.h>
#include <direct.h>
#include <process.h>
#define MKDIR(x) _mkdir(x)
#define PID() _getpid()
#define NAP() Sleep(25)
#else
#include <sys/stat.h>
#include <unistd.h>
#define MKDIR(x) mkdir(x, 0700)
#define PID() getpid()
#define NAP() usleep(25000)
#endif
static volatile sig_atomic_t term = 0;
static void handle(int sig) { (void)sig; term = 1; }
static FILE *pathfile(const char *dir, const char *name, const char *mode) {
    char p[4096]; int n = snprintf(p, sizeof(p), "%s/%s", dir,name);
    if(n < 0 || (size_t)n >= sizeof(p)) return NULL;
    return fopen(p,mode);
}
static int has(const char *d,const char *n) {
    FILE *f=pathfile(d,n,"rb"); if(!f) return 0; fclose(f); return 1;
}
static void writefile(const char *d,const char *n,const char *s) {
    FILE *f=pathfile(d,n,"wb"); if(!f) exit(82);
    if(fputs(s,f)<0 || fclose(f)!=0) exit(82);
}
int main(int argc,char **argv){
    const char *ctl=getenv("STRESS_QA_CONTROL"), *profile=getenv("TG_ISOLATED_PROFILE"), *root=NULL,*peer=NULL;
    char pid[48]; int ready=0;
    for(int i=1;i+1<argc;i++){
        if(strcmp(argv[i],"--root")==0)root=argv[i+1];
        if(strcmp(argv[i],"--peer")==0)peer=argv[i+1];
    }
    if(!ctl || !root || !peer || !profile || strncmp(profile,"stress-",7)!=0) return 81;
    if(MKDIR(root)!=0 && errno!=EEXIST) return 81;
    signal(SIGTERM,handle);
    snprintf(pid,sizeof(pid),"%ld",(long)PID());
    writefile(ctl,"profile",profile);writefile(ctl,"started",pid);
    if(has(ctl,"exit-early")) return 93;
    for(int i=0;i<12000;i++){
        if(term){writefile(ctl,"term","1");term=0;if(!has(ctl,"ignore-term"))return 0;}
        if(has(ctl,"exit"))return 0;
        if(!ready && has(ctl,"allow-ready")){
            writefile(root,"stress-peer",peer);writefile(ctl,"ready",peer);ready=1;
        }
        NAP();
    }
    return 83;
}
"""


def wait_for(test, why, timeout=60):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = test()
        if v:
            return v
        time.sleep(.03)
    raise RuntimeError("timeout: " + why)


def alive(pid):
    if os.name == "nt":
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
        kernel.OpenProcess.restype = ctypes.c_void_p
        kernel.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        kernel.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = kernel.OpenProcess(0x1000, 0, pid)
        if not handle:
            return False
        code = ctypes.c_ulong()
        try:
            return bool(kernel.GetExitCodeProcess(handle, ctypes.byref(code))) and code.value == 259
        finally:
            kernel.CloseHandle(handle)
    r = subprocess.run(["ps", "-p", str(pid), "-o", "stat="], capture_output=True, text=True)
    state = r.stdout.strip()
    return bool(state) and not state.startswith("Z")


def jread(p):
    try:
        return json.loads(p.read_bytes())
    except (OSError, ValueError):
        return {}


def run(args):
    tool = Path(args.repo).resolve() / "tools/stress-chat/stress-chat"
    def sources(): return {p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(tool.parent.glob("*")) if p.is_file()}
    initial = sources()
    definitely = lambda fact, why: None if fact else (_ for _ in ()).throw(AssertionError(why))
    checks = []
    items = {}
    def check(name, passed):
        checks.append({"name": name, "pass": bool(passed)})
        print(("PASS " if passed else "FAIL ") + name, flush=True)
    with tempfile.TemporaryDirectory(prefix="tg-race-test-") as tmp:
        base = Path(tmp).resolve()
        src = base / "instrumented-app.c"
        src.write_text(APP,encoding="utf-8")
        exe = base / ("Telegram.exe" if os.name=="nt" else "Telegram")
        compiler_override = os.environ.get("STRESS_QA_CC")
        names = ("clang","gcc","cc") if os.name == "nt" else ("cc","gcc","clang")
        cc = shutil.which(compiler_override) if compiler_override else next((shutil.which(n) for n in names if shutil.which(n)), None)
        if not cc:
            raise RuntimeError("The independent stand-in needs a native C compiler")
        x = subprocess.run([cc,"-O2",str(src),"-o",str(exe)],capture_output=True, text=True)
        definitely(x.returncode==0, x.stderr)
        cache = base/"shared-cache"
        other = base/"control-cache"
        handles = []
        def environment(c, t):
            env = {k:v for k,v in os.environ.items() if not (k.startswith(("TG_OFFLINE_SEED","TGDEV_")) or k in ("FW_LANE","LANE_DIR","STRESS_CHAT_CACHE","STRESS_QA_CONTROL","PYTHONPATH","PYTHONHOME"))}
            return dict(env,STRESS_CHAT_CACHE=str(c),STRESS_QA_CONTROL=str(t),PYTHONUTF8="1",PYTHONUNBUFFERED="1",PYTHONDONTWRITEBYTECODE="1")
        def stop(c):
            r=subprocess.run([sys.executable,"-B",str(tool),"stop"],env=environment(c,base),timeout=95,text=True,capture_output=True)
            return [r.returncode,r.stdout.strip(),r.stderr.strip()]
        def start(tag,c,kind,ready=True,gated=False,mode=None):
            ctl=base/tag
            ctl.mkdir()
            if ready:(ctl/"allow-ready").touch()
            if mode:(ctl/mode).touch()
            cmd=[sys.executable,"-B"]
            if gated:cmd += [str(Path(__file__).resolve()),"--gate-cli"]
            cmd += [str(tool),"open","--app",str(exe),"--count","12","--rate","0","--only",kind]
            p=subprocess.Popen(cmd,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=environment(c,ctl))
            obj=dict(p=p,ctl=ctl,c=c,tag=tag)
            handles.append(obj)
            return obj
        def ended(o, timeout=115):
            so,se=o["p"].communicate(timeout=timeout)
            return [o["p"].returncode,so.strip(),se.strip()]
        def idof(o):
            def got():
                try: return int((o["ctl"]/"started").read_text())
                except (OSError,ValueError): return None
            return wait_for(got,o["tag"]+" app started",120)
        def pending(o, gated):
            pid=idof(o)
            wait_for(lambda:jread(o["c"]/"running.json").get("pid")==pid,o["tag"]+" registered")
            if gated:
                wait_for(lambda:(o["ctl"]/"waiter-paused").exists(),o["tag"]+" paused at readiness sleep")
            return pid
        def current(o):
            return jread(o["c"]/"running.json").get("pid")==idof(o) and alive(idof(o))
        def gone(o):
            return not alive(idof(o)) and not (o["c"]/"sessions"/(o["ctl"]/"profile").read_text()).exists()
        try:
            warm=start("warm",cache,"photos")
            warmrun=ended(warm)
            definitely(warmrun[0]==0,repr(warmrun))
            sizes=jread(cache/"seed/stress-v2")
            definitely(len(sizes)==23,"expected 23 stock-generated media files; got "+repr(sizes))
            check("real CLI warms and selects correctly filtered photo rows",current(warm) and len(jread(cache/"seed/stress.json")["rows"])==12 and {r["kind"] for r in jread(cache/"seed/stress.json")["rows"]}=={"photos"})
            check("23 genuine ffmpeg/tool seed files match manifest", all(n>0 and (cache/"seed"/s).stat().st_size==n for s,n in sizes.items()))
            probe=subprocess.run(["ffprobe","-v","error","-select_streams","v:0","-show_entries","stream=codec_name","-of","csv=p=0",str(cache/"seed/animation.mp4")],text=True,capture_output=True)
            decoded=subprocess.run(["ffmpeg","-v","error","-nostdin","-i",str(cache/"seed/animation.mp4"),"-map","0:v:0","-frames:v","1","-pix_fmt","rgb24","-threads","1","-f","rawvideo","-"],capture_output=True,timeout=60)
            check("genuine H.264 animation decodes to one 400x400 RGB frame",probe.returncode==0 and probe.stdout.strip()=="h264" and decoded.returncode==0 and len(decoded.stdout)==400*400*3 and len(set(decoded.stdout))>1)
            items["decoded-frame"]={"bytes":len(decoded.stdout),"sha256":hashlib.sha256(decoded.stdout).hexdigest()}
            items["media"]={s:n for s,n in sizes.items()}
            check("warm successful session stops and removes own state and home",stop(cache)[0]==0 and gone(warm) and not (cache/"running.json").exists())
            check("explicit stop on empty cache is idempotent",stop(cache)[0]==0)
            shutil.copytree(cache/"seed",other/"seed")
            sentinel=start("other",other,"voice")
            check("separate cache control starts normally",ended(sentinel)[0]==0 and current(sentinel))
            for i,(tag,n,gated) in enumerate([("natural",2,False),("held",2,True),("triple",3,True),("reverse",3,True)]):
                chain=[]
                for k,kind in enumerate(("photos","stickers","polls")[:n]):
                    ready=k==n-1
                    o=start(tag+str(k),cache,kind,ready=ready,gated=gated and not ready)
                    chain.append(o)
                    if not ready:
                        pending(o,gated)
                        if not gated:time.sleep(.12) # no monkeypatch or scheduling hook in natural run
                newest=chain[-1]; latest=ended(newest)
                check(tag+": replacement CLI reports success and stand-in reached correct peer",latest[0]==0 and (newest["ctl"]/"ready").read_text()=="8597704992")
                stale=[]
                for o in (list(reversed(chain[:-1])) if tag=="reverse" else chain[:-1]):
                    if gated:(o["ctl"]/"resume").touch()
                    stale.append(ended(o))
                state=jread(cache/"running.json")
                final_live=alive(idof(newest)); owns=state.get("pid")==idof(newest)
                selected={r["kind"] for r in jread(cache/"seed/stress.json")["rows"]}
                survived=bool(final_live and owns)
                items[tag]=dict(stale=stale,new=latest,state_pid=state.get("pid"),new_alive=final_live,state_new=owns,new_pid=idof(newest),filters=sorted(selected),scheduler="poll-sleep barrier" if gated else "ordinary uninstrumented separate CLI processes")
                check(tag+": every superseded nonready open returns nonzero",all(r[0]!=0 for r in stale))
                check(tag+": all superseded assigned homes/processes gone",all(gone(o) for o in chain[:-1]))
                if gated or args.expect=="fixed":
                    check(tag+": replacement survival matches "+args.expect,survived if args.expect=="fixed" else (not final_live and not state))
                else:
                    print("OBS ordinary stock race: replacement survived="+str(survived),flush=True)
                check(tag+": last selector not overwritten",selected=={("stickers" if n==2 else "polls")})
                check(tag+": other cache PID and session untouched",current(sentinel))
                sr=stop(cache)
                check(tag+": explicit stop leaves no registered session/alive replacement",sr[0]==0 and gone(newest) and not (cache/"running.json").exists())
            # Stop while the only waiter is pending and let that stale waiter finish.
            q=start("explicit-pending",cache,"photos",ready=False,gated=True)
            pending(q,True)
            result=stop(cache); (q["ctl"]/"resume").touch()
            er=ended(q)
            check("explicit stop works during readiness; failed waiter leaves empty state",result[0]==0 and er[0]!=0 and gone(q) and not (cache/"running.json").exists())
            fail=start("early-failure",cache,"photos",ready=False,mode="exit-early")
            fr=ended(fail)
            check("actual early application exit does not leak session",fr[0]!=0 and gone(fail) and not (cache/"running.json").exists())
            # Real check_history entrypoint, no mocked launcher. Copy these same tracked sources
            # to a bare temporary repo: a missing default Debug app is guaranteed even when
            # a real checkout/home has one. Only the tool's own disposable cache is shared.
            protected=start("preflight-control",cache,"photos")
            check("standing session launched before separate history check",ended(protected)[0]==0 and current(protected))
            htool=base/"bare"/"tools"/"stress-chat"
            shutil.copytree(tool.parent,htool,ignore=shutil.ignore_patterns("__pycache__"))
            fakehome=base/"no-installed-apps";fakehome.mkdir()
            env=environment(cache,base)
            env.update(HOME=str(fakehome),USERPROFILE=str(fakehome))
            py='import check_history; check_history.traverse("10")'
            h=subprocess.run([sys.executable,"-B","-c",py],cwd=htool,env=env,text=True,capture_output=True,timeout=75)
            preserved=current(protected)
            items["history-preflight"]={"exit":h.returncode,"standing-session-survived":preserved,"missing-app":("No app found" in h.stderr)}
            check("real history preflight returned its own missing-app error",h.returncode!=0 and "No app found" in h.stderr)
            check("missing-app history cleanup matches "+args.expect,preserved if args.expect=="fixed" else (not alive(idof(protected)) and not (cache/"running.json").exists()))
            check("standing session preflight touches no other cache",current(sentinel) and stop(cache)[0]==0 and gone(protected))
            if args.timeout_case:
                stalled=start("real-timeout",cache,"photos",ready=False)
                pending(stalled,False)
                begin=time.monotonic()
                tr=ended(stalled,timeout=270)
                elapsed=time.monotonic()-begin
                items["timeout"]={"wait_after_registration_s":round(elapsed,3),"exit":tr[0],"own_home_gone":gone(stalled)}
                check("genuinely waiting app times out and only its own state/process are removed",tr[0]!=0 and "Offline chat did not open" in tr[2] and elapsed>=50 and gone(stalled) and not (cache/"running.json").exists() and current(sentinel))
            if os.name!="nt":
                stuck=start("ignored-term",cache,"photos",mode="ignore-term")
                check("SIGTERM-ignoring host successfully launches",ended(stuck)[0]==0 and current(stuck))
                sr=stop(cache)
                items["ignored-term"]=sr
                check("#6729 forced-stop retry still kills only own uncooperative child",sr[0]==0 and "ignored SIGTERM" in sr[2] and (stuck["ctl"]/"term").exists() and gone(stuck) and not (cache/"running.json").exists())
            check("other cached session survives all labs then stops normally",current(sentinel) and stop(other)[0]==0 and gone(sentinel))
            check("all run directories and processes were removed by the real CLI",all(gone(o) for o in handles))
        finally:
            # Release only this test's named disposable processes even if assertions fail.
            for o in handles:
                (o["ctl"]/"resume").touch()
                (o["ctl"]/"exit").touch()
            for o in handles:
                if o["p"].poll() is None:
                    try:o["p"].communicate(timeout=10)
                    except subprocess.TimeoutExpired:o["p"].terminate();o["p"].communicate(timeout=10)
        hashes=sources()
        check("all original source digests remained unchanged throughout execution",hashes==initial)
        report=dict(expect=args.expect,python=sys.version,system=platform.platform(),cpu=platform.machine(),tool=hashes,checks=checks,observed=items)
        if args.out: Path(args.out).write_text(json.dumps(report,indent=2,ensure_ascii=True)+"\n",encoding="utf-8")
        print(json.dumps({"expect":args.expect,"passed":sum(v["pass"] for v in checks),"total":len(checks),"observed":{k:v for k,v in items.items() if k!="media"}},ensure_ascii=True),flush=True)
        return int(not all(item["pass"] for item in checks))


if __name__=="__main__":
    if len(sys.argv)>1 and sys.argv[1]=="--gate-cli": gated_cli()
    else:
        p=argparse.ArgumentParser()
        p.add_argument("--repo",required=True)
        p.add_argument("--expect",choices=["stock","fixed"],required=True)
        p.add_argument("--out")
        p.add_argument("--timeout-case",action="store_true",help="also wait through an actual full readiness timeout (about a minute)")
        raise SystemExit(run(p.parse_args()))
