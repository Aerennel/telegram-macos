from pathlib import Path
import collections, json, os, re, shutil, subprocess, sys, tempfile
import xml.etree.ElementTree as ET

arm, dest = sys.argv[1:3]
assert arm in ("diagnostic","stock","candidate")
root = Path.cwd()
dest = Path(dest).resolve(); dest.mkdir(exist_ok=True, parents=True)
pkg = Path(tempfile.mkdtemp(prefix="tg-collide-")) / "Collision"
targets = ("AlphaTests", "BetaTests")
src = '''import Foundation
import XCTest
final class Identical:XCTestCase {
    func testShared() throws {
        let env=ProcessInfo.processInfo.environment
        let dir=URL(fileURLWithPath:env["TG_COLLISION_DIR"]!)
        try Data([1]).write(to:dir.appendingPathComponent("ROLE"))
        let mode=env["TG_COLLISION_MODE"]
        if (mode == "mixed" && "ROLE" == "alpha") || (mode == "reverse" && "ROLE" == "beta") { Thread.sleep(forTimeInterval:0.22) }
        if mode == "both" || (mode == "mixed" && "ROLE" == "alpha") || (mode == "reverse" && "ROLE" == "beta") { throw XCTSkip("omitted ROLE on purpose") }
        XCTAssertEqual(3 + 4, 7)
    }
}
'''
for role,name in zip(("alpha","beta"),targets):
    d=pkg/"Tests"/name;d.mkdir(parents=True)
    (d/"Tests.swift").write_text(src.replace("ROLE",role),encoding="utf-8")
(pkg/"Package.swift").write_text('// swift-tools-version: 6.0\nimport PackageDescription\nlet package=Package(name:"Collision",targets:[.testTarget(name:"AlphaTests"),.testTarget(name:"BetaTests")])\n',encoding="utf-8")
allids={(f"{target}.Identical","testShared") for target in targets}
event=re.compile(r"^Test Case '([^'\r\n]+)' (passed|skipped) \([\d.]+ seconds?\)\.?$",re.M)
ansi=re.compile(r"\x1b\[[0-9;]*m")
def command(label,argv,mode,seen):
    d=dest/label;d.mkdir()
    witness=d/"witness";witness.mkdir()
    env=dict(os.environ,TG_COLLISION_DIR=str(witness),TG_COLLISION_MODE=mode,PYTHONIOENCODING="utf-8")
    p=subprocess.run([str(x) for x in argv],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,env=env)
    s="\n".join(p.stdout.decode("utf-8","replace").splitlines())+"\n"; (d/"command.log").write_bytes(p.stdout)
    for value in re.findall(r"; log ([^\r\n]+?\.log)(?:\s*$)",s,re.M):
        parent=Path(value).parent
        if parent.is_dir():
            for f in parent.iterdir():
                if f.is_file() and f.suffix in (".xml",".log"): shutil.copyfile(f,d/f.name)
    observed={f.name for f in witness.iterdir()}
    print(label,p.returncode,sorted(observed),flush=True)
    assert observed==set(seen),(label,observed,s[-2000:])
    return p.returncode,s
sw=["swift","test","--package-path",pkg]
c,listing=command("list",sw+["list"],"mixed",[])
assert c==0 and all(k+"/"+v in listing for k,v in allids),listing[-2200:]
raw={}
for mode,sk in (("both",2),("mixed",1),("reverse",1)):
    rep=dest/(mode+"-raw.xml")
    c,s=command(mode+"-raw",sw+["--skip-build","--parallel","--num-workers","2","--xunit-output",rep,"--verbose"],mode,["alpha","beta"])
    nodes=list(ET.parse(rep).iter("testcase"));identities=[(x.get("classname"),x.get("name")) for x in nodes]
    ev=event.findall(ansi.sub("",s))
    print(mode,"XML identities",identities,"terminal events",ev,flush=True)
    assert len(identities)==len(allids) and set(identities)==allids,(mode,identities)
    assert c==0 and all(all(x.find(k) is None for k in ("skipped","failure","error")) for x in nodes)
    assert len(ev)==2 and sum(kind=="skipped" for _,kind in ev)==sk,(ev,s[-4000:])
    assert [kind for _,kind in ev] == ["skipped" if mode=="both" or cls.startswith("AlphaTests." if mode=="mixed" else "BetaTests.") else "passed" for cls,_ in identities],(mode,identities,ev)
    raw[mode]={"xml_rows":identities,"terminal_events":ev}
(dest/"terminal.json").write_text(json.dumps(raw,indent=2),encoding="utf-8")
if arm=="diagnostic":
    print("RAW DIAGNOSTIC OK");sys.exit(0)
cand=arm=="candidate"
def tool(label,names,mode,seen):
    return command(label,[sys.executable,"-B",root/"tools"/"tgtest","--package",pkg,"--workers","2",*names],mode,seen)
def assert_result(x,code,needle=""):
    c,s=x;assert c==code and needle in s,(c,code,needle,s[-2700:])
for mode,sk in (("both",2),("mixed",1),("reverse",1)):
    assert_result(tool(mode+"-all",[],mode,["alpha","beta"]),0,(f"{2-sk} executed, {sk} skipped" if cand else "All tests passed."))
assert_result(tool("both-targets-both-skipped",list(targets),"both",["alpha","beta"]),int(cand),"no requested tests executed" if cand else "All tests passed.")
assert_result(tool("alpha-alone",[targets[0]],"mixed",["alpha"]),int(cand),"no requested tests executed" if cand else "All tests passed.")
assert_result(tool("beta-alone",[targets[1]],"mixed",["beta"]),0,"All tests passed.")
# A single class selector covers both targets; it has one executed case regardless of the precise module.
assert_result(tool("single-overlapping-class",["Identical"],"mixed",["alpha","beta"]),0,"1 executed, 1 skipped" if cand else "All tests passed.")
for mode,skipped_target,other in (("mixed","AlphaTests","BetaTests"),("reverse","BetaTests","AlphaTests")):
    c,s=tool("two-targets-"+mode,list(targets),mode,["alpha","beta"])
    assert c==0,s[-2400:]
    if cand:
        assert "only skipped records for "+skipped_target in s and "only skipped records for "+other not in s,s[-2500:]
        # Confirm order also on this exact CLI invocation (not just the separate raw runs).
        d=dest/("two-targets-"+mode); rows=[]; terminals=[]
        for file in d.glob("*.xml"):
            rows.extend((node.get("classname"),node.get("name")) for node in ET.parse(file).iter("testcase"))
        for file in d.glob("*.log"):
            if file.name not in ("command.log",) and not file.name.endswith("-build.log"):
                terminals+=event.findall(ansi.sub("",file.read_text(encoding="utf-8",errors="replace")))
        assert len(rows)==len(terminals)==2 and set(rows)==allids,(rows,terminals)
        assert [outcome for _,outcome in terminals]==["skipped" if cl.split(".")[0]==skipped_target else "passed" for cl,_ in rows],(rows,terminals)
        print(mode,"CLI XML",rows,"CLI terminals",terminals,flush=True)
print("COLLISION CHECKS PASS",arm,flush=True)
