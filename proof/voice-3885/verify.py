"""Fork-only native MediaRecorder baseline/candidate gate. No production files or test logic are edited."""
from __future__ import annotations

import collections
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess as sp
import sys
import tempfile

BASE = "2bc9ae801cd05c1ce763bcea0323f8cdaf92677d"
IOS = "d97259c9d03100d284a1a1fe1da3428795872cfc"  # public contributor fallback, not the private gitlink
PRIVATE = "32c67f0439d687ab81fb288ec40ca7df5f9d5e8b"
LOOM = "41ba261d763b173e0c5110789619662f8da9e50d"
OPUS_ARCHIVE_SHA = "6ffcb593207be92584df15b32466ed64bbec99109f007c82205f0194572411a1"
T = "packages/MediaRecorder/Tests/MediaRecorderTests/"
AFFECTED = {"ManagedAudioRecorderTests": 7, "NativeOpusRecordingTests": 3, "VoiceMessageTests": 4}
MAC = "RecorderTrimAndDataItemTests"
SCOPED = {
    T + "ManagedAudioRecorderTests.swift": "710d2b4835f67196d0042b1c16b810f6df3f5263",
    T + "VoiceMessageTests.swift": "0e585af2b8f96d66764e69cc207744b613f4ba41",
    T + "NativeOpusRecordingTests.swift": "c0e36d583bf306a9d81fe9549cf28c0c215a10cf",
    T + MAC + ".swift": "5dafda93c8e5a1f87b5b4ad6bda70e8b83701211",
    T + "MediaRecorderTestCase.swift": "8464fc94c5bd87fc0f5c67523588245c82b35075",
    "tools/lint-swift-size.baseline.json": "3f2be9079b7bc5770dd7ccbabf51b524caceb314",
}
GROUPS = {"MediaRecorderTests": 51, "OpusPacketsTests": 5, "VideoMessageRulesTests": 22, "VoiceRecordingTests": 50}
IOS_PATHS = (
    "build-system/SwiftTL build-system/lean third-party/lean-runtime third-party/mtproto-engine "
    "third-party/opus submodules/sqlcipher submodules/SSignalKit submodules/Utils submodules/ManagedFile "
    "submodules/Emoji submodules/MediaPreuploadRegistry submodules/SimBindRules submodules/TelegramCore "
    "submodules/MTProtoRustEngine submodules/TelegramApi submodules/WalletContext submodules/PasscodeCore "
    "submodules/Postbox submodules/WebProxyTransport submodules/MediaPlayer "
    "submodules/TelegramUI/Components/RichTextEditor submodules/TelegramUI/Components/PeerInfo"
).split()
GITHUB = "https://github.com/"
OFFICIAL = GITHUB + "TelegramMessenger/telegram-macos.git"
FORK = GITHUB + "Aerennel/telegram-macos.git"
PUBLIC_SUBS = ["packages/Loom", "tools/agent-harness", "third-party/widget-sandbox", "third-party/twidget"]
F = ["--manifest-cache", "none", "--build-system", "native"]
WIN = sys.platform == "win32"


def check(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def emit(path, value):
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def repodiff(a):
    return [p for p in a.splitlines() if p]


def planned(src):
    plan = {}
    folder = src / "packages/MediaRecorder/Tests"
    for package in GROUPS:
        names = []
        for f in sorted((folder / package).glob("*.swift")):
            matches = re.findall(r"^\s*func (test\w+)\s*\(", f.read_text(encoding="utf-8"), re.M)
            if not matches:
                continue
            check(re.search(r"\bclass\s+" + f.stem + r"\s*:", f.read_text(encoding="utf-8")), f"unrecognized test source: {f}")
            if f.stem == MAC:
                check(len(matches) == 5, "changed macOS-only inventory")
                continue
            if f.stem in AFFECTED:
                check(len(matches) == AFFECTED[f.stem], f"changed affected inventory: {f.stem}")
            names.extend(f"{f.stem}.{n}" for n in matches)
        check(len(names) == len(set(names)) == GROUPS[package], f"{package}: expected {GROUPS[package]}, found {len(names)}")
        plan[package] = sorted(names)
    return plan


def observed(raw):
    # swift-corelibs-xctest emits class.method on Linux and Windows; allow optional module prefix.
    p = r"^Test Case '(?:\w+[.])?(\w+[.]test\w+)' "
    started = collections.Counter(re.findall(p + r"started(?: at |\s*$)", raw, re.M))
    finished = re.findall(p + r"(passed|failed|skipped) \(", raw, re.M)
    return started, finished


def main():
    check(os.environ.get("GITHUB_ACTIONS") == "true" and os.environ.get("GITHUB_REPOSITORY") == "Aerennel/telegram-macos", "fork-only harness")
    candidate = os.environ["CANDIDATE_SHA"]
    check(re.fullmatch("[0-9a-f]{40}", candidate) and candidate != BASE, "pin exact reviewed candidate")
    out = Path(os.environ["GITHUB_WORKSPACE"]) / "voice-results"
    out.mkdir(exist_ok=False)
    if WIN:
        drives = [Path(p) for p in ("D:/", "C:/") if Path(p).exists()]
        tmp = Path(tempfile.mkdtemp(prefix="v", dir=max(drives, key=lambda p: shutil.disk_usage(p).free)))
    else:
        tmp = Path(tempfile.mkdtemp(prefix="voice-", dir=os.environ["RUNNER_TEMP"]))
    src, engine, opus, scratch = [tmp / s for s in ("s", "e", "o", "b")]
    src.mkdir()
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_PAGER="cat", PAGER="cat", PYTHONUTF8="1", CARGO_BUILD_JOBS="2" if WIN else "3", CARGO_PROFILE_RELEASE_DEBUG="0")
    git = ["git", "-c", "core.longpaths=true", "-c", "core.autocrlf=false", "-c", "url.https://github.com/.insteadOf=git@github.com:"]
    def run(tag, cmd, cwd=src, required=True, logfile=None):
        cmd = [str(x) for x in cmd]
        print("+", tag, ":", sp.list2cmdline(cmd), flush=True)
        dst = out / (logfile or tag + ".log")
        with dst.open("wb") as stream:
            with sp.Popen(cmd, cwd=cwd, stdin=sp.DEVNULL, stdout=stream, stderr=sp.STDOUT, env=env) as proc:
                while True:
                    try:
                        rc = proc.wait(timeout=45)
                        break
                    except sp.TimeoutExpired:
                        print(f"{tag}: running; log {dst.stat().st_size} bytes, free {shutil.disk_usage(tmp).free / (1024**3):.1f} GiB", flush=True)
        raw = dst.read_bytes().decode("utf-8", "replace")
        print(raw[-4500:] if rc else raw[-700:], flush=True)
        (out / (tag + ".exit")).write_text(str(rc) + "\n", encoding="ascii")
        if required: check(rc == 0, f"{tag} failed ({rc}): see {dst.name}")
        return rc, raw
    def read(cmd, cwd=src):
        return sp.check_output([str(i) for i in cmd], cwd=cwd, env=env, encoding="utf-8", errors="strict").strip()
    def g(*args, cwd=src):
        return read([*git, *args], cwd)
    def disk(tag):
        f = shutil.disk_usage(tmp).free / (1024**3)
        print(f"{tag}: {f:.1f} GiB free", flush=True)
    (out / "limitations.txt").write_text("Whole MediaRecorder package only. Documented public Telegram-iOS fallback, not the private gitlink. Portable manifest excludes five RecorderTrimAndDataItemTests; no macOS, full app, physical microphone, or device/UI verification. No other test or check is disabled by this harness.\n", encoding="utf-8")
    print(platform.platform(), platform.machine(), flush=True)
    disk("initial")
    swift = read(["swift", "--version"])
    check("Swift version 6.4.4 " in swift, f"need Swift 6.4.4, found {swift}")
    run("rustup", ["rustup", "toolchain", "install", "1.100.0", "--profile", "minimal"], tmp)
    rust = read(["rustc", "+1.100.0", "-vV"])
    check(("host: x86_64-pc-windows-msvc" if WIN else "host: x86_64-unknown-linux-gnu") in rust, "wrong Rust target")
    emit(out / "machine.json", {"swift": swift, "rust": rust, "machine": platform.machine(), "platform": platform.platform()})
    run("init", [*git, "init"])
    run("official-remote", [*git, "remote", "add", "origin", OFFICIAL])
    run("fork-remote", [*git, "remote", "add", "candidate", FORK])
    run("fetch-base", [*git, "fetch", "--no-tags", "--depth=1", "--filter=blob:none", "origin", BASE])
    run("fetch-candidate", [*git, "fetch", "--no-tags", "--depth=2", "--filter=blob:none", "candidate", candidate])
    run("checkout-base", [*git, "checkout", "--detach", BASE])
    check(g("rev-parse", "HEAD") == BASE and g("rev-parse", candidate + "^") == BASE, "candidate is not a single commit on exact requested base")
    changed = set(repodiff(g("diff", "--name-only", BASE, candidate)))
    check(changed == set(SCOPED), "candidate is not the five reviewed test files plus the tightened size baseline: " + repr(changed))
    check(all(g("rev-parse", candidate + ":" + fn) == expected for fn, expected in SCOPED.items()), "reviewed blob mismatch")
    run("diff-check", [*git, "diff", "--check", BASE, candidate])
    sources = {"base": BASE, "candidate": candidate, "tree_base": g("rev-parse", BASE + "^{tree}"), "tree_candidate": g("rev-parse", candidate + "^{tree}"), "candidate_test_blobs": {k:g("rev-parse", candidate + ":" + k) for k in sorted(changed)}}
    for path, want in (("submodules/telegram-ios", PRIVATE), ("packages/Loom", LOOM)):
        check(g("rev-parse", BASE + ":" + path) == want, "unexpected pin " + path)
    sources["app_private_ios_pin"] = PRIVATE
    sources["app_engine_stage"] = g("rev-parse", BASE + ":tools/engine")
    emit(out / "sources.json", sources)
    run("submodules", [*git, "submodule", "update", "--init", "--filter=blob:none", "--", *PUBLIC_SUBS])
    sources["public_gitlinks"] = {p:g("rev-parse", "HEAD", cwd=src/p) for p in PUBLIC_SUBS}
    check(all(sources["public_gitlinks"][p] == g("rev-parse", BASE + ":" + p) for p in PUBLIC_SUBS), "submodule mismatch")
    ios = src / "submodules/telegram-ios"
    run("clone-public-ios", [*git, "clone", "--filter=blob:none", "--single-branch", "--no-checkout", "--branch", "loom-macos-pin", GITHUB + "TelegramMessenger/Telegram-iOS.git", ios])
    run("sparse-ios", [*git, "sparse-checkout", "set", "--cone", *IOS_PATHS], ios)
    run("checkout-public-ios", [*git, "checkout", "--detach", IOS], ios)
    check(g("rev-parse", "HEAD", cwd=ios) == IOS, "public iOS pin mismatch")
    sources["public_ios"] = IOS
    sources["historical_swifttl"] = g("rev-parse", "52a7bbfe55^", cwd=ios)
    run("mtproto", [*git, "submodule", "update", "--init", "--filter=blob:none", "--", "third-party/mtproto-engine"], ios)
    mt = "third-party/mtproto-engine"
    sources["mtproto"] = g("rev-parse", "HEAD", cwd=ios/mt)
    check(sources["mtproto"] == g("rev-parse", "HEAD:" + mt, cwd=ios), "mtproto pin mismatch")
    emit(out / "sources.json", sources)
    disk("before stage")
    run("stage", [sys.executable, "-B", "tools/engine/stage.py", engine])
    check((engine/"Package.swift").is_file() and (engine/"native/Cargo.toml").is_file(), "missing staged package")
    # stage.py README explicitly permits deleting this downloaded tool after generated sources have been staged.
    lean = engine/"cache"/"lean-4.36.0"
    if lean.is_dir(): shutil.rmtree(lean)
    run("cargo-native", ["cargo", "+1.100.0", "build", "--release", "--locked", "--manifest-path", "native/Cargo.toml"], engine)
    native = engine/"native/target/release"/("client_native.lib" if WIN else "libclient_native.a")
    check(native.stat().st_size > 0, "missing compiled native library")
    archive = ios/"third-party/opus/opus-1.6.1.tar.gz"
    check(sha(archive) == OPUS_ARCHIVE_SHA, "Opus archive integrity failure")
    run("opus", [sys.executable, "-B", "core-xprojects/calls/opus.py", opus, "--jobs", "3"])
    lib = opus/"lib"/("opus.lib" if WIN else "libopus.a")
    check(lib.stat().st_size > 0, "libopus not built")
    emit(out/"native.json", {"Opus1.6.1_archive_sha256": sha(archive), "Opus_library_sha256": sha(lib), "engine_library_sha256": sha(native), "cargo_lock_sha256": sha(engine/"native/Cargo.lock")})
    env.update(TELEGRAM_ENGINE=str(engine), VOICE_OPUS_LIBRARY=str(opus), CLIENT_NATIVE_LIBRARY=str(native.parent))
    pkg = src / "packages/MediaRecorder"
    flags = [*F, "--package-path", pkg, "--scratch-path", scratch, "-j", "2" if WIN else "3"]
    expected = planned(src)
    emit(out/"expected-baseline.json", expected)
    flat = {n for names in expected.values() for n in names}
    runs, valid = {}, {}
    for kind, revision in (("baseline", BASE), ("candidate", candidate)):
        if kind == "candidate":
            # Same paths and identical native dependencies; SwiftPM invalidates changed test units.
            run("checkout-candidate", [*git, "checkout", "--detach", candidate])
        check(g("rev-parse", "HEAD") == revision, "untested commit switched")
        check(not g("status", "--porcelain", "--untracked-files=no", "--ignore-submodules=all"), "tracked source unexpectedly changed")
        check(planned(src) == expected, "source test roster changed")
        check(g("rev-parse", "HEAD", cwd=ios) == IOS, "public engine source changed")
        _, data = run(kind+"-manifest", ["swift", "package", "--manifest-cache", "none", "--package-path", pkg, "dump-package"])
        manifest = json.loads(data[data.index("{"):data.rindex("}")+1])
        targets = {v["name"]: v for v in manifest["targets"]}
        check(all(n in targets for n in [*GROUPS,"MediaRecorder","VoiceFixtures","OpusPackets","COpusPackets"]), "reduced graph is not acceptable")
        check(all("MEDIA_RECORDER_OPUS_PACKETS" in json.dumps(targets[n]["settings"]) for n in ("MediaRecorder","MediaRecorderTests")), "real codec define is off")
        disk(kind+" build")
        # No filter, no test sharding or parallel fixtures. Always run candidate even if stock tests fail.
        rc, output = run(kind+"-tests", ["swift", "test", *flags], required=False)
        started, results = observed(output)
        checknames = collections.Counter(flat)
        end = collections.Counter(n for n,v in results)
        states = dict(results)
        passed = rc == 0 and started == end == checknames and all(v=="passed" for _,v in results)
        runs[kind] = {"revision":revision, "rc":rc, "valid":passed, "tests":states, "starts":dict(started),
                      "missing":sorted(flat - set(end)), "unexpected":sorted(set(end) - flat), "test_count":len(results)}
        valid[kind] = passed
        emit(out/(kind+"-outcome.json"),runs[kind])
        print(kind, revision, rc, len(results), "passed", sum(v=="passed" for _,v in results), "exact", passed, flush=True)
    same = runs["baseline"]["tests"] == runs["candidate"]["tests"] and valid["baseline"] and valid["candidate"]
    emit(out/"comparison.json", {"complete_exact_roster":valid, "both_all_pass_same_outcomes":same,
                                    "groups":GROUPS,"affected":AFFECTED,"mac_excluded":5})
    check(same, "not a green paired full-scope comparison; inspect both outcome files and raw logs")


if __name__ == "__main__":
    main()
