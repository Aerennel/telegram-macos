"""Native A/B of upstream's entire official isolated ContentDigest test target."""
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

BASE = "dadb827191fde3658b1cc7d2c677cee3ec210c5f"
BASE_TREE = "d9b6c4661b4683d719dccd1fd8a69e16bf2c44fb"
PINS = json.loads((Path(__file__).with_name("sources.json")).read_text(encoding="utf-8"))
FEATURE = PINS["candidate"]
TREES = {BASE: BASE_TREE, FEATURE: PINS["candidate_tree"]}
UP = "https://github.com/TelegramMessenger/telegram-macos.git"
FORK = "https://github.com/Aerennel/telegram-macos.git"
PK = "packages/BoundedInflate"
T = PK + "/Tests/ContentDigestTests/"
SUITE = "ContentDigestTests"
LF = "tools/lint-swift-size.baseline.json"
TOOL = "tools/test-linux-parsers"
ROOT = Path.cwd()
OUT = ROOT / "digest-hex-results"
GIT = ["git","-c","core.longpaths=true","-c","core.autocrlf=false"]
WINDOWS = platform.system() == "Windows"
PLATFORM = "windows" if WINDOWS else "linux"
GHA = os.getenv("GITHUB_ACTIONS") == "true"
ALL_SHA = "15365e33b63b9436e2ee63479b7eb848087a299f453a5d0c22af8b2bb21e927b"
COUNTS = {"AES256BlockChainTests":4,"AES256Tests":8,"Curve25519ArithmeticTests":3,"Ed25519Tests":10,"HMACSHA512Tests":2,"KeyAgreementTests":5,"P256KeyAgreementTests":7,"SHA256DigestTests":6,"SHA256MACTests":3,"SHA512DigestTests":3}
GATED = {"Ed25519Tests.testKeysAndSignaturesAreInterchangeableWithCryptoKit","Ed25519Tests.testRandomSignaturesMatchCryptoKit"}
AFFECTED = {"AES256BlockChainTests","P256KeyAgreementTests","KeyAgreementTests"}
EXPECTED_FIXTURES = {"AES256BlockChainTests":7,"P256KeyAgreementTests":285,"KeyAgreementTests":2024}
EXPECTED_SYNTHETIC = 9
SCOPE = {T+c+".swift" for c in AFFECTED}
DELTA = PINS["blobs"]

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

def roster(src,label):
    identifiers=[]
    for f in sorted((src/T).glob("*.swift")):
        text=f.read_text(encoding="utf-8")
        cls=re.search(r"^final class (\w+): XCTestCase \{$",text,re.M)
        methods=re.findall(r"^    func (test\w+)\(",text,re.M)
        if methods:
            check(cls and cls[1]==f.stem, f"unclassified tests: {f}")
            identifiers.extend(f.stem+"."+m for m in methods)
        if f.stem=="Ed25519Tests":
            guarded=re.findall(r"^    #if canImport\(CryptoKit\)\n([\s\S]+?)^    #endif",text,re.M)
            check(len(guarded)==1 and set(f.stem+"."+m for m in re.findall(r"^    func (test\w+)\(",guarded[0],re.M))==GATED,"changed original CryptoKit platform gate")
    check(len(identifiers)==len(set(identifiers))==51 and Counter(x.split(".")[0] for x in identifiers)==COUNTS,"source roster mismatch")
    ids=sorted(set(identifiers)-GATED)
    digest=hashlib.sha256(("\n".join(ids)+"\n").encode()).hexdigest()
    check(len(ids)==49 and digest==ALL_SHA,"active roster mismatch")
    dump(label+"-expected",{"ids":ids,"sha256":digest,"source_counts":COUNTS,"compile_time_omitted":sorted(GATED)})
    return ids

TRACE_SWIFT = r'''
import Foundation
import XCTest

// Instrumented CI-generated package copy only. These calls never decode actual
// generated key material: only literal/generated published test vectors sent
// to the pre-existing fixture string decoder enter this recorder.
let __ciHexProbes = [
    "", "g-🙂", " A f", "x0-1_F e", "0🙂9", "ＡＦ", "０１",
    " 0a\tfF\n",
    (0...255).map { value -> String in
        let plain = String(value, radix: 16)
        let pair = plain.count < 2 ? "0" + plain : plain
        return value % 2 == 0 ? pair.uppercased() : pair
    }.joined(separator: ":")
]
let __ciOddInputs = ["a", "b-", "1🙂23"]

func __ciCheckOddContract() {
    // The original helper implicitly requires even filtered digit counts. Do
    // not execute known out-of-bounds inputs in the passing regression suite.
    for text in __ciOddInputs {
        XCTAssertEqual(text.compactMap(\.hexDigitValue).count % 2, 1)
    }
}

func __ciHexRecord(_ test: XCTestCase, _ suite: String, _ text: String, _ actual: [UInt8]) {
    let digits = text.compactMap(\.hexDigitValue)
    guard digits.count % 2 == 0 else { XCTFail("Unexpected odd fixture digits"); return }
    let multiply = stride(from: 0, to: digits.count, by: 2).map { UInt8(digits[$0] * 16 + digits[$0 + 1]) }
    let bitwise = stride(from: 0, to: digits.count, by: 2).map { UInt8(digits[$0] << 4 | digits[$0 + 1]) }
    XCTAssertEqual(actual, multiply)
    XCTAssertEqual(actual, bitwise)
    let row: [String: Any] = ["test": test.name, "suite": suite, "kind": __ciHexProbes.contains(text) ? "probe" : "fixture", "input": text, "digits": digits, "output": actual.map(Int.init)]
    var data = try! JSONSerialization.data(withJSONObject: row, options: [.sortedKeys])
    data.append(10)
    let dir = ProcessInfo.processInfo.environment["HEX_TRACE_DIRECTORY"]!
    let url = URL(fileURLWithPath: dir, isDirectory: true).appendingPathComponent(suite + ".jsonl")
    if !FileManager.default.fileExists(atPath: url.path) {
        XCTAssertTrue(FileManager.default.createFile(atPath: url.path, contents: nil))
    }
    let handle = try! FileHandle(forWritingTo: url)
    handle.seekToEndOfFile()
    handle.write(data)
    handle.closeFile()
}
'''

def trace_instrument(copy,label):
    """Instrument the unchanged upstream-generated sibling package only, after pristine full suite."""
    dd=copy/"Tests"/SUITE
    trace_changes={}
    (dd/"CIHexVectorTrace.swift").write_text(TRACE_SWIFT,encoding="utf-8")
    for cls in sorted(AFFECTED):
        p=dd/(cls+".swift")
        src=p.read_text(encoding="utf-8")
        if cls=="KeyAgreementTests":
            if label=="baseline":
                orig='        return Data(stride(from: 0, to: digits.count, by: 2).map { UInt8(digits[$0] << 4 | digits[$0 + 1]) })'
                replacement='        let result = Data(stride(from: 0, to: digits.count, by: 2).map { UInt8(digits[$0] << 4 | digits[$0 + 1]) })'
            else:
                orig='    private func data(_ hexadecimal: String) -> Data { Data(bytes(hexadecimal)) }'
                replacement='    private func data(_ hexadecimal: String) -> Data {\n        let result = Data(bytes(hexadecimal))'
            check(src.count(orig)==1,"KeyAgreement data wrapper did not match exactly")
            repl=replacement+'\n        __ciHexRecord(self, "'+cls+'", hexadecimal, [UInt8](result))\n        return result'+('\n    }' if label!='baseline' else '')
            changed=src.replace(orig,repl,1)
            method="    func testPublishedProducts() {"
            invocation="data"
        else:
            if label=="baseline":
                orig='        return stride(from: 0, to: digits.count, by: 2).map { UInt8(digits[$0] * 16 + digits[$0 + 1]) }'
                check(src.count(orig)==1,"legacy bytes decoder did not match exactly")
                repl='        let result = stride(from: 0, to: digits.count, by: 2).map { UInt8(digits[$0] * 16 + digits[$0 + 1]) }\n        __ciHexRecord(self, "'+cls+'", text, result)\n        return result'
                changed=src.replace(orig,repl,1)
                invocation="bytes"
            else:
                check("private func bytes(" not in src,"candidate contains old shadow")
                # Redirect actual fixture callsites only (argument labels and properties untouched).
                changed,n=re.subn(r"\bbytes\(","__ciBytes(",src)
                check(n>0,"no affected candidate callsite")
                marker=f"final class {cls}: XCTestCase {{"
                injection=f"""
    private func __ciBytes(_ text: String) -> [UInt8] {{
        let result = bytes(text)
        __ciHexRecord(self, "{cls}", text, result)
        return result
    }}
"""
                check(changed.count(marker)==1,"candidate class marker missing")
                changed=changed.replace(marker,marker+"\n"+injection,1)
                invocation="__ciBytes"
            method="    func testMatchesTheExampleOfFIPS197() {" if cls=="AES256BlockChainTests" else "    func testAgreesLikeThePublishedExamples() throws {"
        # Both formulas and actual helper also exercise all byte values, ignored
        # separators, hex case, Unicode and empty inputs, without invoking odd counts.
        check(changed.count(method)==1,"synthetic injection test missing")
        injection=method+'\n        __ciCheckOddContract()\n        for text in __ciHexProbes { _ = '+invocation+'(text) }'
        changed=changed.replace(method,injection,1)
        p.write_text(changed,encoding="utf-8")
        trace_changes[cls]={"original_sha256":hashlib.sha256(src.encode()).hexdigest(),"instrumented_sha256":hashlib.sha256(changed.encode()).hexdigest()}
    return trace_changes

def child_main():
    """Upstream --prefix hook. In primary mode this is a transparent subprocess forwarding layer; the optional diagnostic modifies only its staged copy."""
    args=sys.argv[2:]
    check(args,"missing upstream tool invocation")
    destination=Path(os.environ["HEX_OUT"])
    label=os.environ["HEX_LABEL"]
    phase=os.environ["HEX_PHASE"]
    if args[:2]==["swift","test"]:
        check("--filter" not in args and "--skip" not in args and "--skip-build" not in args,"official suite was narrowed or did not rebuild")
        check(args[args.index("-c")+1]=="release" and args[args.index("--num-workers")+1]=="1" and "--parallel" in args and "--enable-swift-testing" in args and "-enable-testing" in args,"official Release/worker flags changed")
        copy=Path(args[args.index("--package-path")+1])
        check(copy.name==f"BoundedInflate.{PLATFORM}" and copy.parent.name=="packages","not official sibling copy")
        manifest=(copy/"Package.swift").read_text(encoding="utf-8")
        for text in ['let portableTargets: Set<String> = ["ContentDigest", "ContentDigestTests"]','let portableProducts: Set<String> = []','let portablePackages: Set<String> = []']:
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
    # SwiftPM's official one-worker parallel runner emits one "[n/49] Testing <module>.<class>/<method>" per case.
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
        os.environ.update(HEX_OUT=str(OUT),HEX_LABEL=label,HEX_PHASE=phase,HEX_TRACE_DIRECTORY=str(outtrace))
        rc,logs=run(label+"-"+phase,[sys.executable,"-B",tool,SUITE,"--prefix",prefix],src,required=False,stream=True)
        report=build/(PLATFORM+"-parsers")/(SUITE+".xml")
        results[phase]=parse_report(label,phase,rc,logs,report,ids)
        if build.exists():
            build.rename(tmp/(label+"-"+phase+"-build"))
        check(gittext(src,"status","--porcelain")=="","official isolated suite did not clean sibling copy")
        if not results[phase]["ok"]:
            return {"ok":False,"phases":results}
    traces={}
    for cls in sorted(AFFECTED):
        trace=outtrace/(cls+".jsonl")
        raw=trace.read_bytes()
        rows=[json.loads(line) for line in raw.decode("utf-8").splitlines()]
        by_method={}
        fixture_count=probe_count=0
        for row in rows:
            check(row["suite"]==cls,"wrong fixture class")
            # Normalize XCTest test.name from native hosts; require exactly one
            # original active test identifier matching the class and method.
            pattern=r"\b(test\w+)\b"
            ms=re.findall(pattern,row["test"])
            check(len(ms)==1 and cls+"."+ms[0] in ids,"unexpected test name: "+row["test"])
            method=cls+"."+ms[0]
            text=row["input"]
            digits=row["digits"]
            output=row["output"]
            check(all(type(d)==int and 0<=d<=15 for d in digits) and len(digits)%2==0,"invalid traced hex digits")
            if text.isascii():
                check(digits==[int(ch,16) for ch in text if ch in "0123456789abcdefABCDEF"],"ASCII compactMap mismatch")
            plus=[digits[i]*16+digits[i+1] for i in range(0,len(digits),2)]
            bitwise=[(digits[i]<<4)|digits[i+1] for i in range(0,len(digits),2)]
            check(output==plus==bitwise,"independent legacy decoder mismatch")
            check(row["kind"] in ("probe","fixture"),"unexpected trace kind")
            fixture_count+=row["kind"]=="fixture"
            probe_count+=row["kind"]=="probe"
            by_method.setdefault(method,[]).append({k:row[k] for k in ("kind","input","digits","output")})
        check(fixture_count==EXPECTED_FIXTURES[cls],f"actual fixture call count mismatch {cls}: {fixture_count}")
        check(probe_count==EXPECTED_SYNTHETIC,f"synthetic probe count mismatch {cls}: {probe_count}")
        if cls=="KeyAgreementTests":
            check(len(by_method["KeyAgreementTests.testPublishedRepeatedProducts"])==2000,"missing generated repeated-product vector inputs")
        if cls=="P256KeyAgreementTests":
            check(len(by_method["P256KeyAgreementTests.testFieldKeepsItsLawsNearThePrime"])==218,"missing generated field vectors")
        check(any(r["kind"]=="probe" and r["output"]==list(range(256)) for r in rows),"missing all-byte pair probe")
        shutil.copyfile(trace,OUT/(label+"-"+cls+".jsonl"))
        canonical=(json.dumps(by_method,sort_keys=True,ensure_ascii=True,separators=(",",":"))+"\n").encode()
        (OUT/(label+"-"+cls+"-normalized.json")).write_bytes(canonical)
        traces[cls]={"fixture_calls":fixture_count,"probe_calls":probe_count,"raw_sha256":hashlib.sha256(raw).hexdigest(),"normalized_sha256":hashlib.sha256(canonical).hexdigest(),"oracle_match":True,"methods":{k:len(v) for k,v in by_method.items()}}
    check(set(p.name for p in outtrace.iterdir())=={c+".jsonl" for c in AFFECTED},"unexpected trace file")
    dump(label+"-trace-summary",traces)
    return {"ok":True,"phases":results,"traces":traces}

def main():
    OUT.mkdir(exist_ok=True)
    os.environ.update(LOOM_PORTABLE="1",GIT_TERMINAL_PROMPT="0",PAGER="cat",GIT_PAGER="cat",NO_COLOR="1")
    for key in ("LOOM_PORTABLE_WEBP","TELEGRAM_ENGINE","TELEGRAM_IOS"):
        os.environ.pop(key,None)
    (OUT/"limitations.txt").write_text("Official upstream tools/test-linux-parsers ContentDigestTests native Release, isolated target only, 49 original active tests; 2 compile-time CryptoKit-only methods absent on Linux and Windows, not skipped. Diagnostic traces actual test fixture decoder calls and checks both original arithmetic formulas in CI-only generated package copies, plus safe even, empty, ignored-character and all-byte probes. Odd filtered counts classified without invoking potentially trapping helper. No production cryptographic changes, no native macOS/CryptoKit or full app build.\n",encoding="utf-8")
    _,v=run("swift-version",["swift","--version"]); _,i=run("swift-target",["swiftc","-print-target-info"])
    triple=json.loads(i[0])["target"]["triple"]
    check(re.search(r"Swift version 6\.4\.4\s",v[0]+v[1]) and re.match(r"^x86_64-.*"+("windows-msvc" if WINDOWS else "linux-gnu"),triple),
          f"wrong compiler or host target: {v}, {triple}")
    dump("machine",{"swift":v,"triple":triple,"platform":platform.platform(),"github_actions":GHA,
                    "ci_sha":os.getenv("GITHUB_SHA"),"run_id":os.getenv("GITHUB_RUN_ID"),"run_attempt":os.getenv("GITHUB_RUN_ATTEMPT"), "config":"release"})
    tmp=Path(tempfile.mkdtemp(prefix="hex-",dir=os.environ.get("RUNNER_TEMP")))
    check(PINS["base"]==BASE and PINS["base_tree"]==BASE_TREE and FEATURE!=BASE and all(re.fullmatch(r"[a-f0-9]{40}",v) for v in (FEATURE,*TREES.values())),"incorrect immutable refs")
    helper=T+"HexTestVector.swift"
    check(set(DELTA)==SCOPE|{helper,LF} and DELTA[helper][0] is None and DELTA[LF][0] is not None,"unexpected file scope")
    src=tmp/"s"
    src.mkdir()
    run("git-init",[*GIT,"init","-q"],src)
    run("git-upstream",[*GIT,"remote","add","upstream",UP],src)
    run("git-fork",[*GIT,"remote","add","fork",FORK],src)
    run("sparse-init",[*GIT,"sparse-checkout","init","--cone"],src)
    run("sparse-set",[*GIT,"sparse-checkout","set",PK,"packages/PlatformServices","tools"],src)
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
        exact=all((OUT/("baseline-"+c+"-normalized.json")).read_bytes()==(OUT/("candidate-"+c+"-normalized.json")).read_bytes() for c in AFFECTED)
    passed=all(x["ok"] for x in outcomes.values()) and exact
    dump("comparison",{"ok":passed,"baseline":BASE,"candidate":FEATURE,"trace_exact_match":exact,"suites":outcomes})
    check(passed,"paired verification failed; see stage exit files, raw logs, xunit and trace artifacts")
    print(f"{triple}: 49/49 primary and 49/49 diagnostic on both pinned revisions; identical ordered fixture inputs/output bytes per test; all actual values match both original formulas",flush=True)

if __name__=="__main__":
    if len(sys.argv)>1 and sys.argv[1]=="--prefix-child":
        sys.exit(child_main())
    try:
        main()
    finally:
        if OUT.is_dir():
            dump("file-digests",{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(OUT.iterdir()) if p.is_file() and p.name!="file-digests.json"})
