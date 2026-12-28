#!/usr/bin/env python3
"""Find official Swift plutil or compile its exact unmodified release sources."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import urllib.request
import tempfile
import plistlib

ROOT=Path(os.environ["RUNNER_TEMP"])/"swift-plutil-6.4"
ROOT.mkdir(exist_ok=True,parents=True)
E=Path(sys.argv[1]).resolve(); E.mkdir(exist_ok=True,parents=True)
EXE="plutil.exe" if os.name=="nt" else "plutil"
candidates=[]
def option(value):
    if value:
        f=Path(value)
        if f.is_file() and f not in candidates: candidates.append(f)
def invoke(cmd, **kw):
    p=sp.run(list(map(str,cmd)),stdout=sp.PIPE,stderr=sp.STDOUT,text=True,errors="replace",**kw)
    print("+",*map(str,cmd),"\n",p.stdout,flush=True)
    return p
swiftc=shutil.which("swiftc")
if not swiftc and os.name!="nt":
    for path in ["/usr/share/swift/usr/bin/swiftc","/usr/local/swift/usr/bin/swiftc","/opt/swift/usr/bin/swiftc"]:
        if Path(path).is_file():
            swiftc=path
            break
assert swiftc,"official Swift compiler not found"
v=invoke([swiftc,"--version"]); assert v.returncode==0 and "6.4." in v.stdout
(E/"swift-version.txt").write_text(v.stdout)
option(Path(swiftc).parent/EXE)
option(Path(swiftc).resolve().parent/EXE)
option(shutil.which("plutil"))
# These are source identity values from the official swift-6.4.4-RELEASE tag.
# 6.4.3/6.4.4 have byte-identical Sources/plutil Git tree.
REF="1d24f752ca119132ccc983faaf7006da2af9cde3"
FILES={
    "main.swift":"9ee9d7a1eb08ca47e6b18367102d7e90074d7c13",
    "PLUContext.swift":"46512ae4381e388816191b5521fdfd3ed1e85891",
    "PLUContext_Arguments.swift":"f245b77f92163353f1cd42232cb0440024eabc2a",
    "PLUContext_KeyPaths.swift":"fa97156fbe19ef397f8addd538107f65addd0703",
    "PLULiteralOutput.swift":"ce2b48b2c66b9976dbbd498dfa323b56e227c326",
}
with tempfile.TemporaryDirectory() as td:
    d=Path(td)
    fixture=d/"input.strings"; fixture.write_bytes('"Window" = "Window";'.encode("utf-16"))
    out=d/"converted.bplist"
    def valid(executable):
        if out.exists(): out.unlink()
        p=invoke([executable,"-convert","binary1","-o",out,fixture])
        if p.returncode!=0 or not out.is_file(): return False
        return out.read_bytes().startswith(b"bplist00") and plistlib.loads(out.read_bytes(),fmt=plistlib.FMT_BINARY)=={"Window":"Window"}
    chosen=next((x for x in candidates if valid(x)),None)
    kind="installed Swift plutil"
    if chosen is None:
        kind="unmodified official swift-corelibs-foundation plutil built from source"
        src=ROOT/"sources"; src.mkdir(exist_ok=True)
        for file,expected in FILES.items():
            url=f"https://raw.githubusercontent.com/swiftlang/swift-corelibs-foundation/{REF}/Sources/plutil/{file}"
            print("download",url)
            with urllib.request.urlopen(url,timeout=60) as response:
                body=response.read()
            actual=hashlib.sha1(b"blob "+str(len(body)).encode()+b"\0"+body).hexdigest()
            assert actual==expected,(file,actual)
            (src/file).write_bytes(body)
        (E/"release-source-blobs.json").write_text(json.dumps({"commit":REF,"blobs":FILES},indent=2))
        chosen=ROOT/EXE
        built=invoke([swiftc,"-O","-o",chosen,*(src/f for f in FILES)])
        assert built.returncode==0 and chosen.is_file() and valid(chosen)
    (E/"converted.bplist").write_bytes(out.read_bytes())
assert chosen.is_file()
info={"source":kind,"executable":str(chosen),"sha256":hashlib.sha256(chosen.read_bytes()).hexdigest()}
print(info,flush=True); (E/"plutil.json").write_text(json.dumps(info,indent=2))
with open(os.environ["GITHUB_PATH"],"a",encoding="utf-8") as file:
    file.write(str(chosen.resolve().parent)+"\n")
