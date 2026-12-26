#!/usr/bin/env python3
"""Replay XCTest evidence only; never rebuild, re-run tests, edit sources, or replace raw logs."""
import argparse
import collections
import hashlib
import json
from pathlib import Path
import re
import zipfile

BASE = "2bc9ae801cd05c1ce763bcea0323f8cdaf92677d"
CANDIDATE = "e4f3129bf8de9d7ca77e8f6158cbfa5eda9cf673"
LINUX_ARCHIVE = "8427f4cb544569fabc93d466f48763d2c3b276a928cc0fd869f490a613b4911d"
ROSTER = "5635f23ba5f7ead59ad74a6a55da729395cfc3205154e35e0ccbb271a75701ec"
OPUS = "6ffcb593207be92584df15b32466ed64bbec99109f007c82205f0194572411a1"
MSG = b"warning: '--build-system native' has been deprecated and will be removed in a future release; please report an issue at https://github.com/swiftlang/swift-package-manager/issues if you are unable to adopt the default build system."
CASE = rb"Test Case '(?:\w+\.)?(\w+\.test\w+)' "
START = re.compile(CASE + rb"started at \d{4}-\d\d-\d\d \d\d:\d\d:\d\d(?:\.\d+)?")
FINISH = re.compile(CASE + rb"(passed|failed|skipped) \([\d.]+ seconds?\)")
TARGETS = {"MediaRecorderTests":51,"OpusPacketsTests":5,"VideoMessageRulesTests":22,"VoiceRecordingTests":50}
AFFECTED = {"ManagedAudioRecorderTests":7,"NativeOpusRecordingTests":3,"VoiceMessageTests":4}
H = lambda data: hashlib.sha256(data).hexdigest()


def require(condition, note):
    if not condition: raise ValueError(note)


def assess(raw, roster):
    lines = raw.splitlines()
    repairs = []
    for i, original in enumerate(lines):
        if not original.startswith(b"Test Case '") or MSG not in original: continue
        # The harness merged stdout+stderr. Remove only this independently identified, complete
        # SwiftPM diagnostic, only if it split a START and reassembly gives a known exact ID/time.
        # Never construct an ID from a pass result, normalize another warning, or discard a failure.
        prefix, sep, suffix = original.partition(MSG)
        require(sep == MSG and not suffix and i+1 < len(lines), "ambiguous interleaving")
        repaired = prefix + lines[i+1]
        m = START.fullmatch(repaired)
        require(m and m[1].decode() in roster, "not a complete supported XCTest start")
        repairs.append({"line":i+1, "raw":[original.decode(),lines[i+1].decode()], "reassembled":repaired.decode()})
        lines[i:i+2] = [repaired,b""]
    starts, ends, active = collections.Counter(), collections.Counter(), set()
    states = {}
    for n,line in enumerate(lines,1):
        if not line.startswith(b"Test Case '"): continue
        a, b = START.fullmatch(line), FINISH.fullmatch(line)
        require(bool(a) != bool(b), f"unexpected XCTest record at line {n}: {line!r}")
        name = (a or b)[1].decode()
        require(name in roster, "unexpected test: "+name)
        if a:
            require(name not in active and name not in states, "duplicate start: "+name)
            starts[name]+=1; active.add(name)
        else:
            require(name in active, "missing or duplicated start/finish: "+name)
            active.remove(name); ends[name]+=1; states[name]=b[2].decode()
    expected = collections.Counter(roster)
    require(not active and starts==ends==expected, "missing/duplicated starts or finishes")
    require(all(v=="passed" for v in states.values()), "failed or skipped test present")
    # Total suite summaries provide a separate count. Windows native SwiftPM may use one
    # runner per target instead of a single combined runner.
    seq = b"\n".join(lines)
    summaries=re.findall(rb"^Test Suite 'All tests' (passed|failed)[^\n]*\n\s*Executed (\d+) tests?, with (\d+) failures?",seq,re.M)
    require(all(o==b"passed" and int(f)==0 for o,n,f in summaries),"non-green aggregate suite")
    totals=sorted(int(n) for o,n,f in summaries)
    require(totals in ([len(roster)],sorted(TARGETS.values())), "not a full aggregate suite: "+str(totals))
    return {"raw_sha256":H(raw),"start_count":sum(starts.values()),"passed":len(states),
            "summary_totals":totals, "repairs":repairs, "states":states}


def audit(path, expected_sha):
    archive = Path(path).read_bytes()
    require(re.fullmatch(r"[a-f0-9]{64}",expected_sha) and H(archive)==expected_sha,"input archive digest mismatch")
    with zipfile.ZipFile(path) as z:
        def entry(fn):
            require(z.namelist().count(fn)==1 and z.getinfo(fn).file_size<=100000000,"unexpected archive entry: "+fn)
            return z.read(fn)
        j=lambda name:json.loads(entry(name))
        src=j("sources.json"); native=j("native.json"); machine=j("machine.json")
        require(src["base"]==BASE and src["candidate"]==CANDIDATE and src["tree_base"]=="f3c0a38c31ca6c8a740b317e569b067c54215ed0" and src["tree_candidate"]=="f7d7af7fbf77687fa67c6250062a2de0344cd5ff","wrong source")
        require(src["public_ios"]=="d97259c9d03100d284a1a1fe1da3428795872cfc" and src["mtproto"]=="21baadcd1cf22e088d8310c0d86767efb5abff77" and native["Opus1.6.1_archive_sha256"]==OPUS,"wrong native provenance")
        require("Swift version 6.4.4 " in machine["swift"] and "rustc 1.100.0" in machine["rust"],"wrong toolchains")
        expected=j("expected-baseline.json")
        canonical=(json.dumps(expected,indent=2,sort_keys=True)+"\n").encode()
        require(H(canonical)==ROSTER and {k:len(v) for k,v in expected.items()}==TARGETS,"wrong official source roster")
        roster={n for names in expected.values() for n in names}
        require(len(roster)==128 and all(sum(x.startswith(k+".") for x in roster)==v for k,v in AFFECTED.items()),"incomplete platform evidence")
        runs={}
        for tag,revision in (("baseline",BASE),("candidate",CANDIDATE)):
            prev=j(tag+"-outcome.json")
            require(int(entry(tag+"-tests.exit"))==0 and prev["revision"]==revision and prev["rc"]==0,"wrong revision or nonzero Swift exit")
            raw=entry(tag+"-tests.log")
            if expected_sha==LINUX_ARCHIVE:
                log_sha={"baseline":"4bed7a2ff003c98f5dc8328b01b12c535cb7db99aa8f780de3f23b313eeef2e0",
                         "candidate":"5a911e179cdc7da80fec91a9786dcc91e7e9884f1a183582beb9780da5dd9152"}[tag]
                require(H(raw)==log_sha,"immutable Linux raw log digest mismatch")
            result=assess(raw,roster)
            require(result["states"]==prev["tests"],"old/new terminal outcomes disagree")
            result.update({"revision":revision,"swift_exit":0,"original_gate":prev["valid"],
                           "original_start_count":sum(prev["starts"].values()),"original_missing_starts":sorted(roster-set(prev["starts"]))})
            runs[tag]=result
        require(runs["baseline"]["states"]==runs["candidate"]["states"],"different results")
        return {"artifact_sha256":H(archive),"sources":src,"machine":machine,"native":native,"groups":TARGETS,"affected":AFFECTED,
                "same_128_all_pass":True,"limits":"macOS-only RecorderTrimAndDataItemTests excluded by the unchanged portable manifest; paired package runs, not full Telegram app/device tests",
                "runs":runs}


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("archive")
    p.add_argument("--sha256",default=LINUX_ARCHIVE,help="immutable SHA256 from GitHub artifact metadata")
    p.add_argument("--output",help="write derived audit only; raw logs never change")
    a=p.parse_args()
    result=audit(a.archive,a.sha256)
    data=json.dumps(result,sort_keys=True,indent=2)+"\n"
    if a.output: Path(a.output).write_text(data,encoding="utf-8")
    print(json.dumps({tag:{k:v for k,v in r.items() if k not in ("states","repairs")} for tag,r in result["runs"].items()},sort_keys=True))
    for tag,r in result["runs"].items():
        print(tag, "reassembled exact known diagnostic:",[x["line"] for x in r["repairs"]])
