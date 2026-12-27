#!/usr/bin/env python3
"""Actual lint-linux CLI test. Supply the official source checkout, exact arm's tool and
the include tree from configure + make install-headers of verified FFmpeg 8.1.4.
Example: python -B native_cache_probe.py --source base --checker base/tools/lint-linux
--arm base --includes "$FFMPEG/include" --out "$RUNNER_TEMP/qa/base".
The real Mac projection of CallsMediaIsolation is intentional: it is what lint-linux reads.
Only the sibling Swift observer/leaf/control and four-entry test baseline are synthetic.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

ap = argparse.ArgumentParser()
for n in ("source", "checker", "includes", "out"):
    ap.add_argument("--" + n, type=Path, required=True)
ap.add_argument("--arm", choices=("base", "fixed"), required=True)
a = ap.parse_args()
out = a.out.resolve()
out.mkdir(parents=True, exist_ok=False)
source = a.source.resolve() / "packages/CallsMediaIsolation"
checker = a.checker.resolve()
includes = a.includes.resolve()
expected = {
    "Package.swift": "04e4f2bc3034ed6f31de80591b710a8f111941a1",
    "Sources/CCallParts/film.cpp": "f46044fc202aab5ac1ad9793bfa0d6f448d6b964",
    "Sources/CCallParts/parts.cpp": "6bfdf4f431af0b8755b786a9df3597646c24b74d",
    "Sources/CCallParts/parts.h": "de37d0528ed91fb59a8a57d6add67a2fdd62ef47",
    "Sources/CCallParts/sound.cpp": "9ce871107f2c1f807695600fbd5594e364adbda5",
    "Sources/CCallParts/include/call_parts.h": "0deeb0fd6e0bfe0cc00a00bca6a1bcd33609f3ae",
}
for fn, sha in expected.items():
    data = (source / fn).read_bytes()
    assert hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest() == sha, fn

manifest = """// swift-tools-version:5.5
import PackageDescription
let package = Package(name: "Probe", dependencies: [.package(name: "CallsMediaIsolation", path: "../CallsMediaIsolation")], targets: [
    .target(name: "Observer", dependencies: [.product(name: "CCallParts", package: "CallsMediaIsolation")]),
    .target(name: "Leaf", dependencies: ["Observer"]), .target(name: "Control")])
"""
programs = {"Observer": "import CCallParts\npublic func observed() -> Int { _ = call_parts_copy_answer; return 42 }",
            "Leaf": "import Observer\npublic func leaf() -> Int { observed() }",
            "Control": "public func independent() -> Int { 7 }"}
names = {"CCallParts", *programs}
family = names - {"Control"}
rows = []

def run_case(form):
    root = out / form / "root"
    package = root / "packages/CallsMediaIsolation"
    native = package / "Sources/CCallParts"
    shutil.copytree(source / "Sources/CCallParts", native)
    assert {str(p.relative_to(package)) for p in native.rglob("*") if p.is_file()} == set(expected) - {"Package.swift"}
    original = (source / "Package.swift").read_text()
    split = '["-I", projects + "ffmpeg/build/ffmpeg/include"]'
    assert original.count(split) == 1
    (package / "Package.swift").write_text(original if form == "split" else original.replace(split, '["-I" + projects + "ffmpeg/build/ffmpeg/include"]'))
    target = root / "core-xprojects/ffmpeg/build/ffmpeg/include"
    shutil.copytree(includes, target)
    header = target / "libavformat/avformat.h"
    old = header.read_bytes()
    declaration = b"AVFormatContext *avformat_alloc_context(void);"
    assert old.count(declaration) == 1
    broken = old.replace(declaration, b"AVFormatContext *qa_removed_alloc_context(void);")
    probe = root / "packages/Probe"
    probe.mkdir(parents=True)
    (probe / "Package.swift").write_text(manifest)
    for name, body in programs.items():
        p = probe / "Sources" / name / (name + ".swift")
        p.parent.mkdir(parents=True)
        p.write_text(body + "\n")
    (root / "tools").mkdir()
    (root / "tools/lint-linux.baseline.json").write_text(json.dumps({"total": 4, "packages": [],
        "modules": {"CallsMediaIsolation": ["CCallParts"], "Probe": sorted(programs)}}))
    normal = form == "joined" or a.arm == "fixed"
    passed = {n: "passed" for n in names}
    failed = {"CCallParts": "failed", "Observer": "blocked", "Leaf": "blocked", "Control": "passed"}
    skipped = {n: "skipped" if n in family else "passed" for n in names}
    def invoke(phase, cacheid, exp, created):
        cache = out / form / cacheid
        def cache_state():
            return {p.parent.name: (p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest())
                    for p in cache.glob("modules/*/result.json")}
        before = cache_state()
        argv = [sys.executable, "-B", str(checker), "--root", str(root), "--cache", str(cache),
                "--jobs", "2", "--ci", "--json", *sorted(names)]
        proc = subprocess.run(argv, capture_output=True, text=True, cwd=root)
        (out / f"{form}-{phase}.stdout").write_text(proc.stdout)
        (out / f"{form}-{phase}.stderr").write_text(proc.stderr)
        assert proc.returncode == (1 if exp == failed else 0), (phase, proc.returncode, proc.stdout, proc.stderr)
        report = json.loads(proc.stdout)
        records = {k:v for m in report["packages"].values() for k,v in m.items()}
        assert {k:v["state"] for k,v in records.items()} == exp, (phase, records)
        assert set(report["failed"]) == (family if exp == failed else set()), report["failed"]
        if exp == failed:
            assert any("parts.cpp:57" in q and "undeclared identifier 'avformat_alloc_context'" in q for q in records["CCallParts"]["errors"]), records
            assert set(records["Observer"]["by"]) == {"CCallParts"} and set(records["Leaf"]["by"]) == {"CCallParts"}, records
        if exp == skipped:
            for n in family:
                assert records[n]["by"] == ["the headers in core-xprojects/ffmpeg/build/ffmpeg/include"], records[n]
        after = cache_state()
        assert all(after.get(k) == v for k,v in before.items()), (phase,"rewrote cache results")
        new = after.keys() - before.keys()
        assert {k.split("-")[0] for k in new} == set(created) and len(new) == len(created), (phase, new, created)
        row = dict(form=form,phase=phase,arm=a.arm,exit=proc.returncode,
                   states={k:v["state"] for k,v in records.items()},new=sorted(new),reused_result_files=len(before),
                   header_sha256=hashlib.sha256(header.read_bytes()).hexdigest() if header.exists() else None,
                   commands=argv,results=after)
        rows.append(row)
        print(f"{a.arm} {form} {phase}: {proc.returncode} " + str(row["states"]) + "; newly compiled: " + str(row["new"]), flush=True)
    invoke("clean", "warm", passed, names)
    invoke("noop", "warm", passed, set())
    header.write_bytes(old + b"\n/* QA: ABI-neutral include edit */\n")
    invoke("benign", "warm", passed, family if normal else set())
    header.write_bytes(broken)
    invoke("broken-warm", "warm", failed if normal else passed, {"CCallParts"} if normal else set())
    invoke("broken-cold", "cold", failed, {"CCallParts", "Control"})
    header.write_bytes(old)
    invoke("restored-warm", "warm", passed, set())
    # Reverse-direction bug: old red stays red after repair in a cache first seeded red.
    invoke("restored-cold-seed", "cold", passed if normal else failed, family if normal else set())
    target.rename(target.with_name("headers-hidden"))
    invoke("absent", "warm", skipped, set())
    target.with_name("headers-hidden").rename(target)
    invoke("present-again", "warm", passed, set())

for flag in ("split", "joined"):
    run_case(flag)
(out / "trace.json").write_text(json.dumps(rows, indent=2))
assert len(rows) == 18
