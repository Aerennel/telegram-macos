from pathlib import Path
import os, re, subprocess, sys, tempfile, shutil
import xml.etree.ElementTree as ET

arm, dest = sys.argv[1:3]
assert arm in ("stock", "candidate")
dest = Path(dest).resolve(); dest.mkdir(exist_ok=True, parents=True)
root = Path.cwd()
probe = Path(tempfile.mkdtemp(prefix="tgskip-"))
pkg = probe / "Mix"; solo = probe / "Only"
manifest = '// swift-tools-version: 6.0\nimport PackageDescription\nlet package=Package(name:"Probe",targets:[.testTarget(name:"ProbeTests")])\n'
head = '''import Foundation
import XCTest
func witness(_ name: String) throws {
    let path = URL(fileURLWithPath: ProcessInfo.processInfo.environment["TG_PROBE_DIR"]!).appendingPathComponent(name)
    try Data([1]).write(to: path)
}
final class SkipOnly: XCTestCase {
    func testShared() throws { try witness("skipped"); throw XCTSkip("native runtime skip") }
}
'''
tail = '''import Testing
final class PassOnly: XCTestCase {
    func testShared() throws { try witness("passed"); XCTAssertEqual(3 + 4, 7) }
}
@Suite struct NativeSwiftSuite {
    @Test func swiftPass() throws { try witness("swift"); #expect(3 + 4 == 7) }
}
final class RetryProbe: XCTestCase {
    func testReplay() throws {
        let dir = ProcessInfo.processInfo.environment["TG_PROBE_DIR"]!
        let first = URL(fileURLWithPath: dir).appendingPathComponent("first").path
        if !FileManager.default.fileExists(atPath: first) {
            try witness("first")
            XCTFail("first run, intentional")
            return
        }
        try witness("second")
        switch ProcessInfo.processInfo.environment["TG_PROBE_MODE"] {
        case "skip": throw XCTSkip("retry really skipped")
        case "fail": XCTFail("retry really failed")
        default: XCTAssertTrue(true)
        }
    }
}
'''
for p, code in ((pkg, head+tail), (solo, head)):
    s = p/"Tests"/"ProbeTests"; s.mkdir(parents=True)
    (s/"Probe.swift").write_text(code, encoding="utf-8")
    (p/"Package.swift").write_text(manifest, encoding="utf-8")

def call(label, cmd, expected, witnesses=(), mode="pass", needles=(), absent=()):
    d=dest/label; d.mkdir()
    witnessdir=d/"witness"; witnessdir.mkdir()
    env=dict(os.environ, TG_PROBE_DIR=str(witnessdir), TG_PROBE_MODE=mode, PYTHONIOENCODING="utf-8")
    v=subprocess.run([str(x) for x in cmd], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
    text=v.stdout.decode("utf-8","replace")
    (d/"command.log").write_bytes(v.stdout)
    print(label, v.returncode, "expected", expected, "witnesses", sorted(p.name for p in witnessdir.iterdir()), flush=True)
    # Copy the tgtest logs and real XML, even when assertions below fail.
    for value in re.findall(r"; log ([^\r\n]+?\.log)(?:\s*$)", text, re.M):
        scratch=Path(value).parent
        if scratch.is_dir():
            for f in scratch.iterdir():
                if f.is_file() and f.suffix in (".xml",".log"):
                    shutil.copyfile(f,d/f.name)
    assert v.returncode==expected,(label, text[-2800:])
    assert {p.name for p in witnessdir.iterdir()}==set(witnesses),label
    assert all(n in text for n in needles) and all(n not in text for n in absent),(label,text[-2700:])
    return text

swift=["swift","test","--package-path",pkg]
call("list",swift+["list"],0,needles=("ProbeTests.SkipOnly/testShared","ProbeTests.PassOnly/testShared"))
report=dest/"raw-xctest.xml"
raw=call("raw-skip",swift+["--skip-build","--parallel","--num-workers","2","--filter",r"\.SkipOnly(/|$)","--xunit-output",report,"--verbose"],0,["skipped"])
nodes=list(ET.parse(report).iter("testcase"))
assert len(nodes)==1 and nodes[0].get("classname","").split(".")[-1]=="SkipOnly"
assert nodes[0].get("name")=="testShared" and all(nodes[0].find(x) is None for x in ("failure","error","skipped"))
assert re.search(r"^Test Case '[^\n]*SkipOnly[. ]testShared\]?' skipped \(",raw,re.M),raw[-4000:]

def check(label,p,names,expect,seen=(),mode="pass",needles=(),absent=(),extra=()):
    return call(label,[sys.executable,"-B",root/"tools"/"tgtest","--workers","2","--package",p,*names,*extra],expect,seen,mode,needles,absent)

candidate=arm=="candidate"
check("selected-skip",pkg,["SkipOnly"],1 if candidate else 0,["skipped"],needles=(("no requested tests executed",) if candidate else ("All tests passed.",)))
check("selected-mixed",pkg,["SkipOnly","PassOnly","NativeSwiftSuite"],0,["skipped","passed","swift"],needles=(("only skipped records for SkipOnly",) if candidate else ("All tests passed.",)))
check("whole-skip",solo,[],0,["skipped"],needles=(("0 executed, 1 skipped",) if candidate else ("All tests passed.",)))
check("serial-control",solo,["SkipOnly"],0,["skipped"],needles=("serial","All tests passed."),extra=["--serial"])
check("retry-skip",pkg,["RetryProbe"],1 if candidate else 0,["first","second"],"skip",needles=(("FAILED",) if candidate else ("timing-sensitive",)),absent=(("timing-sensitive",) if candidate else ()))
check("retry-pass",pkg,["RetryProbe"],0,["first","second"],"pass",needles=("timing-sensitive",))
check("retry-fail",pkg,["RetryProbe"],1,["first","second"],"fail",needles=("FAILED",),absent=("timing-sensitive",))
check("no-retry",pkg,["RetryProbe"],1,["first"],"skip",needles=("FAILED",),absent=("timing-sensitive",),extra=["--no-retry"])
check("repo-hotkey",root/"packages"/"HotKey",["KeyNamesTests"],0,[],needles=("6 tests","All tests passed."))
hotkey_cases=[(node.get("classname"),node.get("name")) for path in (dest/"repo-hotkey").glob("*.xml") for node in ET.parse(path).iter("testcase")]
hotkey_names={"testNamedKeysNeverAskTheLayout","testEveryOtherKeyIsNamedByTheLayout","testHeldModifiersComeFirstInAFixedOrder","testALeftModifierIsNamedOnlyByItsFlag","testARightModifierRepeatsTheGlyphOfItsFlag","testAKeyWithoutACharacterAddsNothing"}
assert sorted(hotkey_cases)==sorted(("HotKeyTests.KeyNamesTests",name) for name in hotkey_names),hotkey_cases
print("PASS",arm,flush=True)
