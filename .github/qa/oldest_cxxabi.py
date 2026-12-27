#!/usr/bin/env python3
"""Fork-only native test of --oldest-system, not an app build."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import tarfile
import tempfile

BASE, CANDIDATE, E = map(lambda value: Path(value).resolve(), sys.argv[1:4])
E.mkdir(parents=True, exist_ok=True)
WORK = Path(tempfile.mkdtemp(prefix="tg-cxxabi-"))
EVID = E / "transcripts"
EVID.mkdir()
HOSTCFG = Path("packages/TelegramHost/package.json")
PACK = Path("tools/package-app/package.py")
OLD = {"GLIBC": "2.35", "GLIBCXX": "3.4.30"}
NEW = dict(OLD, CXXABI="1.3.13")
SRC = r'''#include <cstdio>
extern "C" void floor_sym() asm("_ZSt21__glibcxx_assert_failPKciS0_S0_");
#ifdef NEW_ABI
extern "C" void abi_sym() asm("__cxa_call_terminate");
#else
extern "C" void abi_sym() asm("_ZNSt15__exception_ptr13exception_ptr9_M_addrefEv");
#endif
using fn = void (*)();
static fn volatile floor_address = floor_sym;
static fn volatile abi_address = abi_sym;
int main() {
    if (!floor_address || !abi_address) return 2;
    std::puts("native ELF entered main");
    return 0;
}
'''
GOOD, BAD = "supported", "incompatible"
DATA = {}
def run(cmd, *, cwd=None, env=None, ok=True, label=None, show=True):
    got = sp.run(list(map(str, cmd)), cwd=cwd, env=env, stdout=sp.PIPE, stderr=sp.PIPE, text=True, errors="replace")
    if label:
        (EVID/(label+".stdout")).write_text(got.stdout)
        (EVID/(label+".stderr")).write_text(got.stderr)
        (EVID/(label+".exit")).write_text(str(got.returncode)+"\n")
    if show or (ok and got.returncode):
        print("+", *map(str, cmd), "\nexit", got.returncode, flush=True)
        print((got.stdout+got.stderr)[-3500:], flush=True)
    if ok and got.returncode: raise RuntimeError(f"{label or cmd}: {got.returncode}")
    return got
def digest(path): return hashlib.sha256(path.read_bytes()).hexdigest()
def ver(value): return tuple(map(int,value.split(".")))
def verify_elf(path, kind, label):
    output=run(["readelf","-W","--version-info",path],label=label+"-readelf",show=False).stdout
    needed=output.split("Version needs section",1)[1]
    requirements=re.findall(r"Name: (\S+)\s+Flags: (\S+)", needed)
    assert ("GLIBC_ABI_DT_RELR","none") not in requirements,requirements
    caps={"GLIBC":(2,35),"GLIBCXX":(3,4,30),"CXXABI":(1,3,13 if kind==GOOD else 15)}
    actual={}
    for family,limit in caps.items():
        vs=[ver(name.partition("_")[2]) for name,flags in requirements
            if flags=="none" and re.fullmatch(family+r"_[\d.]+",name)]
        assert vs,(family,requirements)
        actual[family]=max(vs)
        assert max(vs)<=limit and (family=="GLIBC" or max(vs)==limit),(family,vs,limit)
    syms=run(["readelf","-W","--dyn-syms",path],label=label+"-symbols",show=False).stdout
    abi_sym="_ZNSt15__exception_ptr13exception_ptr9_M_addrefEv@CXXABI_1.3.13" if kind==GOOD else "__cxa_call_terminate@CXXABI_1.3.15"
    assert re.search(r"\bGLOBAL\s+DEFAULT\s+UND\s+"+re.escape(abi_sym)+r"(\s|$)",syms),abi_sym
    assert "_ZSt21__glibcxx_assert_failPKciS0_S0_@GLIBCXX_3.4.30" in syms
    DATA[label]={"maxima":actual,"sha256":digest(path)}
    print(label,DATA[label],flush=True)

def build(kind, tag, major):
    cmd=r"""set -eu
cat /etc/os-release
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends "g++-$2" > /tmp/fixture-apt.log
g++-$2 --version
dpkg-query -W libc6 libgcc-s1 libstdc++6 "g++-$2"
flags=""
if [ "$1" = incompatible ]; then flags="-DNEW_ABI"; fi
g++-$2 -O2 -Wl,--build-id=sha1,-z,nopack-relative-relocs '-Wl,-rpath,$ORIGIN:$ORIGIN/lib' $flags /in/probe.cpp -o "/out/$1"
"/out/$1"
"""
    image=pull(tag)
    run(["docker","run","--rm","--platform","linux/amd64","-v",f"{WORK/'inputs'}:/in:ro","-v",f"{WORK/'bins'}:/out",image,"sh","-c",cmd,"sh",kind,str(major)],label="build-"+kind)
    path=WORK/"bins"/kind
    verify_elf(path,kind,"input-"+kind)
    assert run([path],label="builder-"+kind).stdout.strip()=="native ELF entered main"
def pull(tag):
    run(["docker","pull","--platform","linux/amd64",tag],label=tag.replace(":","-")+"-pull")
    info=json.loads(run(["docker","image","inspect",tag],show=False).stdout)[0]
    DATA[tag]={"id":info["Id"],"digests":info["RepoDigests"],"arch":info["Architecture"]}
    assert info["Architecture"]=="amd64" and info["RepoDigests"]
    return info["Id"]
def package(arm, root, kind, checked):
    label=arm+"-"+kind+("-checked" if checked else "-unchecked")
    output=WORK/label
    cfg=json.loads((root/HOSTCFG).read_bytes())["oldest"]
    assert cfg==(OLD if arm=="stock" else NEW),cfg
    with tempfile.TemporaryDirectory(prefix="cxxabi-tree-",dir=root) as temp:
        tree=Path(temp)
        # Replacing ONLY the app build and resource inventory. The actual packager's
        # --tree path still builds, copies/strips/relocates, checks and publishes.
        (tree/"package.json").write_text(json.dumps(dict(programs=["Telegram"],script="build.py",engine="stage.py",licenses={},smoke=[],oldest=cfg)))
        (tree/"stage.py").write_text('print("fixture: engine not needed by native ABI probe")\n')
        (tree/"build.py").write_text('import os, shutil\nfrom pathlib import Path\nHELPERS={}\ndef helper_files(): return ()\nif __name__=="__main__":\n    p=Path(__file__).parent/".build"/"release"\n    p.mkdir(parents=True,exist_ok=True)\n    shutil.copy2(os.environ["ABI_PROBE"],p/"Telegram")\n')
        cmd=[sys.executable,"-B",root/PACK,output,"--tree",tree]
        if checked: cmd.append("--oldest-system")
        actual=run(cmd,cwd=root,env=os.environ|{"ABI_PROBE":str(WORK/"bins"/kind),"LANG":"C.UTF-8"},ok=False,label=label)
        fail=arm=="candidate" and checked and kind==BAD
        if fail:
            assert actual.returncode==1 and actual.stderr.strip()=="Telegram.bin asks for CXXABI_1.3.15, and the package promises to start with CXXABI_1.3.13",actual
            for path in (output,Path(str(output)+".tar.gz"),Path(str(output)+"-symbols")): assert not path.exists(),path
            assert not list(WORK.glob("unfinished-*"))
            DATA[label]={"exit":actual.returncode,"published":False}
            return
        assert actual.returncode==0,actual
        tgz=Path(str(output)+".tar.gz")
        assert tgz.is_file() and (output/"Telegram.bin").is_file()
        assert list((output/"lib").rglob("libstdc++*"))==[]
        to=E/"bundles"/label
        to.mkdir(parents=True)
        with tarfile.open(tgz,"r:gz") as archive:
            for name in ("Telegram.bin","Telegram"):
                member=archive.getmember(output.name+"/"+name)
                assert member.isfile()
                path=to/name; path.write_bytes(archive.extractfile(member).read()); path.chmod(0o755)
                assert digest(path)==digest(output/name)
        assert run([to/"Telegram"],label=label+"-host-launch").stdout.strip()=="native ELF entered main"
        verify_elf(to/"Telegram.bin",kind,label+"-package")
        DATA[label]={"exit":actual.returncode,"published":True,"elf":digest(to/"Telegram.bin")}
def runtime(tag,distro):
    image=pull(tag)
    script=r"""set -eu
. /etc/os-release
echo "system: $ID $VERSION_ID"
test "$ID:$VERSION_ID" = "$1"
apt-get update -qq
DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends libstdc++6 binutils > /tmp/fixture-apt.log
dpkg-query -W libc6 libgcc-s1 libstdc++6
so=$(ldconfig -p | awk '$1=="libstdc++.so.6" {print $NF; exit}')
test -f "$so"
readelf -W --version-info "$so" | awk '/Rev:/{print}' > /tmp/definitions
grep -q 'Name: GLIBCXX_3.4.30$' /tmp/definitions
grep -q 'Name: CXXABI_1.3.13$' /tmp/definitions
! grep -Eq 'Name: CXXABI_1.3.(14|15)$' /tmp/definitions || exit 1
cd /probes
sha256sum -c SHA256SUMS
for label in stock-supported-checked candidate-supported-checked stock-incompatible-checked candidate-incompatible-unchecked; do
    echo "$label"
    ldd "$label/Telegram.bin" > /tmp/deps 2>&1 || :
    cat /tmp/deps
    for cmd in Telegram.bin Telegram; do
        set +e
        env -u LD_LIBRARY_PATH "./$label/$cmd" > /tmp/stdout 2> /tmp/stderr
        status=$?
        set -e
        echo "command=$cmd status=$status"
        cat /tmp/stdout /tmp/stderr
        case "$label" in *-incompatible-*)
            test "$status" -ne 0
            test ! -s /tmp/stdout
            test "$(wc -l < /tmp/stderr)" -eq 1
            grep -F 'CXXABI_1.3.15' /tmp/stderr | grep -F 'not found'
            ;;
        *)
            test "$status" -eq 0
            test "$(cat /tmp/stdout)" = 'native ELF entered main'
            test ! -s /tmp/stderr
            ;;
        esac
    done
done"""
    run(["docker","run","--rm","--platform","linux/amd64","-v",f"{E/'bundles'}:/probes:ro",image,"sh","-c",script,"sh",distro],label=tag.replace(":","-")+"-native-loader")
try:
    (WORK/"inputs").mkdir(); (WORK/"bins").mkdir()
    (WORK/"inputs"/"probe.cpp").write_text(SRC)
    (E/"probe.cpp").write_text(SRC)
    build(GOOD,"debian:12-slim",12)
    build(BAD,"debian:13-slim",14)
    for arm,root in [("stock",BASE),("candidate",CANDIDATE)]:
        for kind in (GOOD,BAD):
            package(arm,root,kind,True)
    package("candidate",CANDIDATE,BAD,False)
    assert DATA["stock-supported-checked"]["elf"]==DATA["candidate-supported-checked"]["elf"]
    assert DATA["stock-incompatible-checked"]["elf"]==DATA["candidate-incompatible-unchecked"]["elf"]
    (E/"bundles"/"SHA256SUMS").write_text("".join(f"{digest(p)}  {p.relative_to(E/'bundles').as_posix()}\n" for p in sorted((E/"bundles").glob("*/*"))))
    runtime("debian:12-slim","debian:12")
    runtime("ubuntu:22.04","ubuntu:22.04")
    print("Both exact manifests through real CLI; identical packaged bytes on both target loaders: PASS",flush=True)
finally:
    (E/"evidence.json").write_text(json.dumps(DATA,indent=2))
    shutil.rmtree(WORK)
