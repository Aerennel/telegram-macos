#!/usr/bin/env python3
"""Native Linux package launcher A/B: python3 launcher_qa.py STOCK.py PATCHED.py [official-i386.deb].
No Telegram/UI/physical output: tests include the genuine distro ALSA PCM Speex plugin writing to null.
All variable loader files and cache live in a disposable chroot. Needs cc, binutils, glibc, real
ALSA, libasound2-plugins + libspeexdsp1, dpkg-deb. Pass "-" as second argument for stock only.
"""
import hashlib, os, platform, re, runpy, shutil, statistics, subprocess, sys, tempfile, time
from pathlib import Path
from urllib.request import urlopen

STOCK_BLOB = "7c33fa5721c58c3e93b3aed60f47d8ed40ad410a"
DEB = "https://deb.debian.org/debian/pool/main/a/alsa-lib/libasound2t64_1.2.14-1%2Bdeb13u1_i386.deb"
DEB_SHA = "8e5c56690975924768c32ad126034e5888de0df3d6beced709da08566d77350d"
DSO_SHA = "277396103d6b4d4db63735bee930566dfb53582725edf348ce767cbbeb0a5900"
S = "libasound.so.2"
APP = "/bundle path [portable]"
BUNDLE = APP + "/lib/sound"
SOUND_PATH = "$ORIGIN/lib/sound"
FOREIGN = "/usr/lib/i386-linux-gnu"
CACHE = "/opt/distribution/alsa"
CALLER = "/caller libs:/untouched"
ARGV = ["--flag", "two words", "", "*?[x]"]
BASE_ENV = ["PATH=/usr/bin:/bin", "LC_ALL=C", "QA_KEEP=kept value"]
MAIN = r"""
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
extern const char *qa_origin(void), *qa_version(void);
const char *get(const char *n) { return getenv(n) ? getenv(n) : "(unset)"; }
int main(int argc, char **argv){
  FILE *f=fopen("/entries","a"); if (!f) return 80;
#ifdef HELPER
  fputs("H",f);
#else
  fputs("M",f);
#endif
  fclose(f);
  if (argc!=5 || strcmp(argv[0],getenv("QA_EXE") ?: "/bundle path [portable]/Telegram.bin") || strcmp(argv[1],"--flag") || strcmp(argv[2],"two words") ||
      strcmp(argv[3],"") || strcmp(argv[4],"*?[x]") || strcmp(get("QA_KEEP"),"kept value")) return 81;
#ifdef PARENT
  execv("/bundle path [portable]/AudioHelper",argv); perror("real helper exec"); return 82;
#elif defined(OWNED)
  void *h=dlopen("/bundle path [portable]/libqa_consumer.so.1",RTLD_NOW);
  if (!h) {fprintf(stderr,"real dlopen: %s\n",dlerror()); return 73;}
  const char *(*origin)(void)=dlsym(h,"qa_origin"), *(*version)(void)=dlsym(h,"qa_version");
  if (!origin || !version) return 84;
  printf("origin=%s\nversion=%s\n",origin(),version());
#elif defined(SOUND)
  printf("origin=%s\nversion=%s\n",qa_origin(),qa_version());
#else
  puts("origin=plain");
#endif
  printf("path=%s\npreload=%s\n",get("LD_LIBRARY_PATH"),get("LD_PRELOAD"));
#ifndef STATIC_TEST
  printf("inherited=%d\n",dlsym(RTLD_DEFAULT,"original_caller_preload") != NULL);
#endif
  fputs("main stderr\n",stderr); return 37;
}
"""
AUDIO = r"""
#define _GNU_SOURCE
#include <dlfcn.h>
extern const char *snd_asoundlib_version(void);
const char *qa_version(void) { return snd_asoundlib_version(); }
const char *qa_origin(void) { Dl_info i; return dladdr((void *)snd_asoundlib_version,&i) ? i.dli_fname : "unknown"; }
"""

PCM = r"""
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
typedef struct _snd_pcm snd_pcm_t;
extern const char* snd_asoundlib_version(void),*snd_strerror(int);
extern int snd_pcm_open(snd_pcm_t **,const char*,int,int);
extern int snd_pcm_set_params(snd_pcm_t*,int,int,unsigned,unsigned,int,unsigned);
extern long snd_pcm_writei(snd_pcm_t*,const void*,unsigned long);
extern int snd_pcm_drain(snd_pcm_t*); extern int snd_pcm_close(snd_pcm_t*);
int main(int argc,char **argv){
 FILE *receipt=fopen("/entries","a"); if (!receipt) return 80; fputs("P",receipt); fclose(receipt);
 Dl_info origin;if(!dladdr((void*)snd_asoundlib_version,&origin))return 89;
 printf("ALSA=%s (%s); path=%s\n",origin.dli_fname,snd_asoundlib_version(),getenv("LD_LIBRARY_PATH")?:"unset");
 if(argc==1)return 0;
 snd_pcm_t *pcm=0;static const short silence[480]={0};
 int r=snd_pcm_open(&pcm,"qavoice",0,0);
 if(r<0){fprintf(stderr,"snd_pcm_open: %s (%d)\n",snd_strerror(r),r);return 21;}
 if((r=snd_pcm_set_params(pcm,2,3,1,48000,1,200000))<0){fprintf(stderr,"snd_pcm_set_params: %s\n",snd_strerror(r));return 22;}
 long n=snd_pcm_writei(pcm,silence,480); if(n!=480)return 23;
 r=snd_pcm_drain(pcm);snd_pcm_close(pcm);printf("opened ALSA PCM; wrote %ld frames to null; drain=%d\n",n,r);return r==0?0:24;
}
"""

def run(*a, checked=True, **kw):
    return subprocess.run(list(map(str,a)), text=True, capture_output=True, check=checked, timeout=60, **kw)

def digest(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def suite(w, source, stock):
    label = "stock" if stock else "candidate"
    arch = run("cc","-print-multiarch").stdout.strip()
    native_dir = "/usr/lib/" + arch
    native = Path(run("cc","-print-file-name=" + S).stdout.strip())
    if not native.is_file():
        temp=w/"native-package"; temp.mkdir(exist_ok=True)
        if not (temp/"unpacked").exists():
            run("apt-get","download","libasound2t64",cwd=temp)  # extracted only, no apt install
            run("dpkg-deb","-x",next(temp.glob("*.deb")),temp/"unpacked")
        native=next((temp/"unpacked").rglob(S))
    if os.geteuid()==0: prefix=[]
    elif os.getenv("GITHUB_ACTIONS")=="true" and shutil.which("sudo"): prefix=["sudo","-n"]
    else: prefix=["unshare","-Ur","--"]
    root = w / label
    root.mkdir()
    def at(path):
        return root / str(path).lstrip("/")
    def put(src, path):
        target = at(path); target.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(src,target)
    def deps(path):
        desc=run("ldd",path).stdout
        for line in desc.splitlines():
            p=re.sub(r"\s+\(0x[0-9a-fA-F]+\)$","",line.strip()).split(" => ")[-1]
            if p.startswith("/") and not Path(p).name.startswith("libasound.") and not Path(p).is_relative_to(w):
                put(p,p)
    at("/dev").mkdir(); at("/dev/null").touch(); at("/proc").mkdir()
    for name in ("/bin/sh","/usr/bin/env","/usr/bin/readlink","/usr/bin/dirname","/usr/bin/awk","/usr/bin/grep","/usr/bin/sed"):
        put(name,name); deps(name)
    deps(native)
    interp=re.search(r"Requesting program interpreter: ([^\]]+)\]",run("readelf","-l","/usr/bin/env").stdout)[1]
    put(interp,"/qa-runtime/loader")
    hdr=native.read_bytes()[:20]
    assert hdr[:6]==b"\x7fELF\2\1" and int.from_bytes(hdr[18:20],"little")=={"x86_64":62,"aarch64":183}[platform.machine()], "expected a real DSO matching the native CPU"
    (w/"main.c").write_text(MAIN); (w/"audio.c").write_text(AUDIO)
    (w/"pre.c").write_text("int original_caller_preload(void) {return 1;}\n")
    run("cc","-shared","-fPIC",w/"pre.c","-o",w/"libqa_pre.so")
    put(w/"libqa_pre.so","/caller libs/libqa_pre.so")
    package = runpy.run_path(str(source))
    stage = w / (label+"-packages"); stage.mkdir()
    for mode in ("direct","through DSO","helper","owned DSO","plain","alternate interpreter"):
        d=stage / mode; d.mkdir()
        def exe(name,flags=(),link=()):
            run("cc","-Wall","-Werror","-fPIC","-pie",*flags,w/"main.c",*link,"-ldl","-Wl,-rpath,$ORIGIN:$ORIGIN/lib","-o",d/name)
            deps(d/name)
        own={}
        if mode in ("direct","alternate interpreter"):
            flags=["-DSOUND"]+(["-Wl,--dynamic-linker,/qa-runtime/loader"] if mode=="alternate interpreter" else [])
            exe("Telegram.bin",flags,[w/"audio.c",native]); programs=["Telegram.bin"]
        elif mode in ("through DSO","owned DSO"):
            shim="libqa_consumer.so.1"
            run("cc","-shared","-fPIC",w/"audio.c",native,"-ldl","-Wl,-soname,"+shim,"-o",d/shim)
            if mode=="through DSO": exe("Telegram.bin",["-DSOUND"],[d/shim])
            else: exe("Telegram.bin",["-DOWNED"])
            programs=["Telegram.bin"]; own={shim:[]}
        elif mode=="helper":
            exe("Telegram.bin",["-DPARENT"]); exe("AudioHelper",["-DHELPER","-DSOUND"],[w/"audio.c",native]); programs=["Telegram.bin","AudioHelper"]
        else:
            exe("Telegram.bin"); programs=["Telegram.bin"]
        # Production packaging function, including actual ldd collection/writing/chmod of launcher.
        previous=os.environ.get("LD_LIBRARY_PATH"); os.environ["LD_LIBRARY_PATH"]=str(native.parent)
        try: shipped=package["collect_libraries"](d,programs,own)
        finally:
            if previous is None: del os.environ["LD_LIBRARY_PATH"]
            else: os.environ["LD_LIBRARY_PATH"]=previous
        assert (S in shipped)==(mode!="plain") and (d/"Telegram").stat().st_mode & 0o111
        if mode!="plain": assert digest(d/"lib/sound"/S)==digest(native)
        print(label,mode,"launcher",digest(d/"Telegram"),"DT_NEEDED",re.findall(r"Shared library: \[([^\]]+)\]",run("readelf","-d",d/"Telegram.bin").stdout))
    static=stage/"plain"/"plain-static"
    run("cc","-Wall","-Werror","-DSTATIC_TEST","-static",w/"main.c","-o",static)
    real_mode=None
    def select(mode):
        nonlocal real_mode
        if real_mode==mode: return
        app=at(APP)
        if app.exists(): shutil.rmtree(app)
        shutil.copytree(stage/mode,app)
        menu=app/"add-to-menu"; menu.write_text('#!/bin/sh\n[ "$#" = 1 ] && [ "$1" = --moved ] || exit 91\nprintf X >>/menus\necho menu-stdout; echo menu-stderr >&2\n')
        menu.chmod(0o755)
        real_mode=mode
    def files(*dirs):
        for d in (native_dir,FOREIGN,CACHE,"/caller libs","/usr/lib"):
            at(d+"/"+S).unlink(missing_ok=True)
        for d in dirs: put(w/"foreign" if d in (FOREIGN,"/usr/lib") else native,d+"/"+S)
        at("/etc").mkdir(exist_ok=True)
        at("/etc/ld.so.cache").unlink(missing_ok=True)
        if CACHE in dirs:
            at("/etc/ld.so.conf").write_text(CACHE+"\n")
            run(*prefix,shutil.which("ldconfig") or "/sbin/ldconfig","-r",root)
    # Real procfs for glibc's $ORIGIN; bind /dev/null only inside this private mount namespace.
    quarantine=[*prefix,"unshare","-mpf","--propagation","private","--mount-proc="+str(at("/proc")),"--",
                "/bin/sh","-ec",'mount --bind /dev/null "$1/dev/null"; exec chroot "$@"',"setup",str(root),
                "/usr/bin/env","-i",*BASE_ENV]
    n=0
    def check(title, origin=None, paths=None, incoming=None, preload=None, error=None, entries=None, direct=False, static_mode=False, menu=True, error_rc=127, app=APP):
        nonlocal n
        for f in ("/menus","/entries"): at(f).unlink(missing_ok=True)
        env=(["LD_LIBRARY_PATH="+incoming] if incoming is not None else []) + (["LD_PRELOAD="+preload] if preload is not None else [])
        if app!=APP: env+=["QA_EXE="+app+"/Telegram.bin"]
        program=app+("/Telegram.bin" if direct else "/Telegram")
        res=run(*quarantine,*env,program,*ARGV,checked=False)
        def marks(f): return at(f).read_text() if at(f).exists() else ""
        data=dict(line.split("=",1) for line in res.stdout.splitlines() if "=" in line)
        where="plain" if origin=="plain" else (None if origin is None else origin+"/"+S)
        prefix_msg=f"{label} {title}: exit={res.returncode} stdout={res.stdout!r} stderr={res.stderr!r}"
        assert marks("/menus")==("" if direct or not menu else "X"), (prefix_msg,marks("/menus"))
        want=entries if entries is not None else ("" if error else ("MH" if real_mode=="helper" else "M"))
        assert marks("/entries")==want,(prefix_msg,marks("/entries"),want)
        if error:
            tag={127:"error while loading shared libraries",73:"real dlopen:",82:"real helper exec:"}[error_rc]
            assert res.returncode==error_rc and not res.stdout and error in res.stderr and tag in res.stderr,prefix_msg
            assert len(res.stderr.splitlines())==1,prefix_msg
        else:
            expected=37
            assert res.returncode==expected and data["origin"]==where, prefix_msg
            if origin!="plain": assert re.fullmatch(r"[0-9][0-9.]+(?:[-+].*)?",data["version"]),prefix_msg
            if paths is not None: assert data["path"]==paths,(prefix_msg,"expected path",paths)
            assert data["preload"]==(preload or "(unset)"),prefix_msg
            if not static_mode:
                assert data["inherited"]==("1" if preload and not (stock and paths==SOUND_PATH) else "0"),prefix_msg
            if stock and preload and paths==SOUND_PATH:
                assert "libqa_pre.so" in res.stderr and "cannot be preloaded" in res.stderr and res.stderr.endswith("main stderr\n"),prefix_msg
            else: assert res.stderr=="main stderr\n", prefix_msg
            assert len(res.stdout.splitlines())==(2+(origin!="plain")+1+(not static_mode)),prefix_msg
        n+=1; print(f"PASS {label}: {title}: exit {res.returncode}; {data.get('origin') or error}")
    def scenario(mode):
        select(mode); files()
        check("no system "+mode,BUNDLE,SOUND_PATH)
        files(FOREIGN)
        check("normal i386-only directory (#6530 regression) "+mode,BUNDLE,SOUND_PATH)
        files(native_dir)
        check("native system "+mode,native_dir,"(unset)")
        files(native_dir,FOREIGN)
        check("both architectures "+mode,native_dir,"(unset)")
        files(CACHE)
        check("private cache "+mode,BUNDLE if stock else CACHE,SOUND_PATH if stock else "(unset)")
        files("/caller libs")
        check("caller-selected native "+mode,BUNDLE if stock else "/caller libs",SOUND_PATH if stock else CALLER,incoming=CALLER)
        files(); check("keep caller paths and preload "+mode,BUNDLE,SOUND_PATH if stock else CALLER+":"+SOUND_PATH,incoming=CALLER,preload="libqa_pre.so")
    for mode in ("direct","through DSO","helper","owned DSO"): scenario(mode)
    select("direct"); files(native_dir,"/caller libs",CACHE)
    check("caller-selected native wins over default and cached paths","/caller libs",CALLER,incoming=CALLER)
    files("/caller libs",CACHE)
    check("caller-selected native wins over private cache",BUNDLE if stock else "/caller libs",SOUND_PATH if stock else CALLER,incoming=CALLER)
    files(); select("direct")
    token_path="$ORIGIN/caller"
    caller_origin=APP+"/caller"
    put(native,caller_origin+"/"+S)
    check("caller-selected native via existing literal ORIGIN mapping",BUNDLE if stock else caller_origin,
          SOUND_PATH if stock else token_path,incoming=token_path)
    at(caller_origin+"/"+S).unlink()
    check("fallback retains caller literal ORIGIN mapping",BUNDLE,SOUND_PATH if stock else token_path+":"+SOUND_PATH,
          incoming=token_path)
    for title,odd in (("apostrophe and Unicode","/portable client's набор"),
                      ("colon","/portable:audio"),("semicolon","/portable;audio"),
                      ("literal ORIGIN token","/portable $ORIGIN audio")):
        shutil.copytree(at(APP),at(odd))
        # Upstream already fixed the literal-path delimiter bug; protect that fix on both arms.
        check("relocated folder "+title,odd+"/lib/sound",SOUND_PATH if stock else CALLER+":"+SOUND_PATH,
              incoming=CALLER,app=odd)
    select("direct"); files(native_dir)
    at("/portable-link").symlink_to(APP, target_is_directory=True)
    for f in ("/menus","/entries"): at(f).unlink(missing_ok=True)
    result=run(*quarantine,"/portable-link/Telegram",*ARGV,checked=False)
    assert result.returncode==37 and "origin="+native_dir+"/"+S in result.stdout and result.stderr=="main stderr\n",result
    assert at("/entries").read_text()=="M" and at("/menus").read_text()=="X"
    n+=1; print(f"PASS {label}: symlink resolves canonical app directory; exact entry+menu")
    # Simulate unavailable readlink to exercise the latest upstream's early-exit path.
    at("/usr/bin/readlink").rename(at("/usr/bin/readlink.saved"))
    try:
        for f in ("/menus","/entries"): at(f).unlink(missing_ok=True)
        result=run(*quarantine,APP+"/Telegram",*ARGV,checked=False)
        assert result.returncode==1 and not result.stdout and "readlink" in result.stderr,result
        assert not at("/entries").exists() and not at("/menus").exists()
        n+=1; print(f"PASS {label}: readlink failure exits before menu or app")
    finally: at("/usr/bin/readlink.saved").rename(at("/usr/bin/readlink"))
    select("helper"); files()
    (at(APP)/"AudioHelper").unlink()
    check("removed trace consumer surfaces only real helper error",error="No such file",entries="M",error_rc=82)
    select("direct"); files(FOREIGN)
    check("direct ELF control rejects i386",error=S,direct=True)
    files("/usr/lib")
    check("genuine i386 in native default search directory",None if stock else BUNDLE,None if stock else SOUND_PATH,error=S if stock else None)
    files(CACHE); check("direct ELF control honors private cache",CACHE,"(unset)",direct=True)
    files(native_dir)
    (at(APP)/"add-to-menu").chmod(0o644)
    check("menu not installed",native_dir,"(unset)",menu=False)
    (at(APP)/"add-to-menu").chmod(0o755)
    files(native_dir); check("native empty caller path",native_dir,"",incoming="")
    files(); check("fallback empty caller path",BUNDLE,SOUND_PATH,incoming="")
    files(native_dir); check("native retains caller preload",native_dir,CALLER,incoming=CALLER,preload="libqa_pre.so")
    at(BUNDLE+"/"+S).unlink(); files()
    check("absent fallback reports real loader error",error=S)
    select("through DSO"); files(native_dir)
    (at(APP)/"libqa_consumer.so.1").rename(at(BUNDLE)/"libqa_consumer.so.1")
    check("unrelated missing DSO is not rescued by sound fallback",error="libqa_consumer.so.1")
    select("plain"); files()
    check("non-ALSA package no sound bundle", "plain",SOUND_PATH if stock else "(unset)")
    check("non-ALSA caller paths untouched","plain",SOUND_PATH if stock else CALLER,incoming=CALLER)
    select("direct"); files()
    shutil.copy2(static,at(APP)/"Telegram.bin")
    check("static replacement never executes main twice or changes a caller path","plain",SOUND_PATH if stock else CALLER,incoming=CALLER,static_mode=True)
    select("alternate interpreter"); files("/caller libs")
    check("unrecognized interpreter retains old search while preserving caller precedence",BUNDLE if stock else "/caller libs",SOUND_PATH if stock else CALLER+":"+SOUND_PATH,incoming=CALLER)
    files()
    check("unrecognized interpreter retains #6530 fallback when no native directory matches",BUNDLE,SOUND_PATH if stock else CALLER+":"+SOUND_PATH,incoming=CALLER)
    files(); put(native,"/usr/lib/"+S)
    check("unrecognized interpreter retains generic default native behavior","/usr/lib",CALLER,incoming=CALLER)
    # Use the distro's genuine CPU-native plugin; only its genuine DSP dependency is installed in caller's path.
    def native_package_file(pkg,name):
        usual=(Path("/usr/lib")/arch, Path("/usr/lib")/arch/"alsa-lib", Path("/lib")/arch)
        hit=next((d/name for d in usual if (d/name).is_file()),None)
        if hit is None:
            dest=w/("extract-"+pkg)
            if not dest.exists():
                dest.mkdir(); run("apt-get","download",pkg,cwd=dest)
                run("dpkg-deb","-x",next(dest.glob("*.deb")),dest/"extracted")
            hit=next((dest/"extracted").rglob(name))
        return hit
    plugin=native_package_file("libasound2-plugins","libasound_module_pcm_speex.so")
    dsp=native_package_file("libspeexdsp1","libspeexdsp.so.1")
    assert re.search(r"\(NEEDED\).*\[libspeexdsp.so.1\]",run("readelf","-d",plugin).stdout)
    print(label,"REAL PCM distro Speex plugin SHA256",digest(plugin),"DSP",digest(dsp),"native ALSA",digest(native),flush=True)
    deps(dsp); put(plugin,"/qa-alsa-plugins/"+plugin.name)
    dspdir="/audio DSP/caller lib"; dso=dspdir+"/libspeexdsp.so.1"; put(dsp,dso)
    pcmconf="/etc/alsa-qa.conf"
    at(pcmconf).write_text('pcm.null { type null }\npcm.qavoice { type speex slave.pcm "null" denoise yes }\n')
    pcmdir="/PCM portable"; a=stage/"real PCM"; a.mkdir(); (w/"pcm.c").write_text(PCM)
    run("cc","-Wall","-Werror",w/"pcm.c","-ldl","-Wl,-rpath,$ORIGIN:$ORIGIN/lib",native,"-o",a/"Telegram.bin")
    previous=os.environ.get("LD_LIBRARY_PATH"); os.environ["LD_LIBRARY_PATH"]=str(native.parent)
    try: shipped=package["collect_libraries"](a,["Telegram.bin"],{})
    finally:
        if previous is None: del os.environ["LD_LIBRARY_PATH"]
        else: os.environ["LD_LIBRARY_PATH"]=previous
    assert S in shipped and digest(a/"lib/sound"/S)==digest(native)
    shutil.copytree(a,at(pcmdir)); pbundle=pcmdir+"/lib/sound"
    menu=at(pcmdir+"/add-to-menu"); menu.write_text('#!/bin/sh\n[ "$#" = 1 ] && [ "$1" = --moved ] || exit 91\nprintf X >>/menus\n'); menu.chmod(0o755)
    print(label,"real PCM exact packaged launcher",digest(a/"Telegram"),flush=True)
    def pcm(title,ld,rc,origin,error=None,direct=False):
        nonlocal n
        for f in ("/menus","/entries"): at(f).unlink(missing_ok=True)
        args=["ALSA_CONFIG_PATH="+pcmconf,"ALSA_PLUGIN_DIR=/qa-alsa-plugins"]
        if ld is not None: args+=["LD_LIBRARY_PATH="+ld]
        exe=pcmdir+("/Telegram.bin" if direct else "/Telegram")
        r=run(*quarantine,*args,exe,"PCM",checked=False)
        assert r.returncode==rc and "ALSA="+origin+"/"+S+" " in r.stdout,(title,r)
        assert at("/entries").read_text()=="P" and (not at("/menus").exists() if direct else at("/menus").read_text()=="X"),title
        if rc==0: assert "opened ALSA PCM; wrote 480 frames to null; drain=0" in r.stdout and not r.stderr,(title,r)
        else: assert "snd_pcm_open: " in r.stderr and "(-6)" in r.stderr and error in r.stderr and "480 frames" not in r.stdout,(title,r)
        n+=1; print(f"PASS {label}: {title}: exit {rc}; " + (r.stdout+" "+r.stderr).strip().replace("\n"," | "),flush=True)
    files()
    pcm("real PCM: only bundled ALSA, genuine Speex dependency in caller path",dspdir,21 if stock else 0,pbundle,
        error="libspeexdsp.so.1" if stock else None)
    pcm("direct control: genuine Speex + null sink, caller plus bundle",dspdir+":"+pbundle,0,pbundle,direct=True)
    pcm("negative: DSP absent, genuine ALSA diagnostic unchanged",None,21,pbundle,error="libspeexdsp.so.1")
    files(native_dir)
    pcm("standard native ALSA plus caller-only Speex DSP",dspdir,0,native_dir)
    files(CACHE)
    pcm("private cached native ALSA plus caller-only Speex DSP",dspdir,21 if stock else 0,pbundle if stock else CACHE,
        error="libspeexdsp.so.1" if stock else None)
    files("/caller libs")
    pcm("caller-supplied native ALSA and Speex DSP","/caller libs:"+dspdir,21 if stock else 0,pbundle if stock else "/caller libs",
        error="libspeexdsp.so.1" if stock else None)
    return n,quarantine,select,files,check,at

def main():
    if len(sys.argv) not in (3,4): raise SystemExit(__doc__)
    a,b=map(Path,sys.argv[1:3])
    assert run("git","hash-object",a).stdout.strip()==STOCK_BLOB, "wrong upstream baseline"
    if platform.machine() not in ("x86_64","aarch64"): raise SystemExit("use native x86_64 or aarch64 Linux")
    print("platform",platform.machine(),run("getconf","GNU_LIBC_VERSION").stdout.strip(),"stock",STOCK_BLOB,"candidate",run("git","hash-object",b).stdout.strip() if str(b)!="-" else "(stock only)",flush=True)
    with tempfile.TemporaryDirectory(prefix="tg-alsa-ab-") as tmp:
        w=Path(tmp); deb=w/"foreign.deb"
        if len(sys.argv)==4: shutil.copyfile(sys.argv[3],deb)
        else:
            with urlopen(DEB,timeout=30) as resp: deb.write_bytes(resp.read())
        assert digest(deb)==DEB_SHA,"foreign Debian package digest mismatch"
        run("dpkg-deb","-x",deb,w/"debian-foreign")
        foreign=next((w/"debian-foreign").rglob("libasound.so.2.0.0"))
        assert digest(foreign)==DSO_SHA and foreign.read_bytes()[:6]==b'\x7fELF\1\1' and int.from_bytes(foreign.read_bytes()[18:20],'little')==3
        shutil.copy2(foreign,w/"foreign")
        if str(b)=="-":
            v=suite(w,a,True); print("PASS stock:",v[0]); return
        data=[suite(w,a,True),suite(w,b,False)]
        # Re-copy pristine packages and measure same tiny genuine ALSA consumer, not Telegram startup.
        each=12; pairs=5; elapsed=[[],[]]
        for n,q,select,files,check,at in data:
            select("plain");select("direct");files("/usr/lib/"+run("cc","-print-multiarch").stdout.strip())
        cmd='i=0; while [ "$i" -lt "$1" ]; do "$2" --flag "two words" "" "*?[x]" >/dev/null 2>/dev/null; [ "$?" = 37 ] || exit 1; i=$((i+1)); done'
        for pair in range(pairs):
            for i in ((0,1) if pair%2==0 else (1,0)):
                n,q,select,files,check,at=data[i]
                t=time.perf_counter(); run(*q,"/bin/sh","-c",cmd,"bench",str(each),APP+"/Telegram")
                elapsed[i].append(1000*(time.perf_counter()-t)/each)
        print("PASS totals per revision:",*[d[0] for d in data])
        print(f"bounded launcher+stub wall ms incl. chroot setup amortized, {pairs} alternating pairs of {each} (not app startup):",*[round(statistics.median(x),3) for x in elapsed])

if __name__=="__main__": main()
