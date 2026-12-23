"""Public-fork-only native verification. Run from a fresh exact source checkout on macOS."""
from pathlib import Path
import collections
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

BASE = "e7d0b4295a16afa3417a22b1654315c0042faf3f"
HEAD = "97ef761e7f3f9112a32d0a92fbb15a69c19a0a2e"
LOOM = "38a246add08f1fa8792afd3b32c47bccfdc90476"
PKG = "packages/LoomTelegram"
CLS = "ShareExtensionFlowTests"
NEW = "testCommunitySearchFiltersLateUpdatesAndCurrentRowsOnReturn"
SRC = Path(PKG, "Tests/LoomTelegramTests", CLS + ".swift")
DOC = Path("TelegramShare/Loom/share.extension.loom")
FIX = DOC.with_suffix(".test.loom")
BLOBS = {"candidate": "114bb6812ec162e38e4c1aa6cd28859ec65d1480", "baseline": "9bdb9667bf57ef36e4133e47b37859d1e1f05081"}
ENV = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
QID = re.compile(r"^(LoomTelegram(?:UI)?Tests\.[\w.]+)/((?:test)\w+)(?:\(\))?$")
TG = ["tools/tgtest", "--workers", "1", "--no-retry", "--package", PKG]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def save_json(path, data):
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def cmd(args, prefix, temp=None):
    """No pipeline, mocked host, retry, or suppression of actual return codes."""
    print("$ " + shlex.join(str(a) for a in args), flush=True)
    env = dict(ENV)
    if temp:
        env["TMPDIR"] = str(temp)
    with prefix.with_suffix(".stdout").open("wb") as out, prefix.with_suffix(".stderr").open("wb") as err:
        code = subprocess.run(args, stdout=out, stderr=err, env=env).returncode
    print(f"{prefix.name}: exit {code}", flush=True)
    for ext in (".stdout", ".stderr"):
        if code or (ext == ".stdout" and args[0] == "tools/tgtest"):
            content = prefix.with_suffix(ext).read_text(errors="replace").strip()
            if content:
                print(content[-3500:], flush=True)
    return code


def qualified(cls, name, discovery):
    if name.endswith("()"):
        name = name[:-2]
    key = f"{cls}/{name}"
    if key not in discovery and "." not in cls:
        keys = [k for k in discovery if k.endswith("." + key)]
        if len(keys) == 1:
            return keys[0]
    return key


def terminal_cases(text, discovery):
    """XCTest raw, nonparallel terminal records; SwiftPM parallel xUnit can silently lose XCTSkip."""
    term = re.compile(r"""Test Case ['"](.+?)['"] (passed|failed|skipped|was skipped|not run)\b""", re.I)
    rows = []
    for line in text.splitlines():
        m = term.search(line)
        if not m:
            continue
        spec, state = m.group(1), m.group(2).lower()
        darwin = re.fullmatch(r"[+-]\[([^\s]+) ([^\s]+)\]", spec)
        if darwin:
            cls, name = darwin.groups()
        elif "/" in spec:
            cls, name = spec.rsplit("/", 1)
        elif "." in spec:
            cls, name = spec.rsplit(".", 1)
        else:
            raise ValueError(f"unrecognized XCTest terminal identity: {spec}")
        rows.append({"id": qualified(cls, name, discovery), "state": state if state in ("passed", "failed") else "skipped", "detail": [line]})
    require(rows, "missing actual per-test XCTest completion lines (skipped can be hidden by SwiftPM parallel xUnit)")
    return rows


def cases(xmls, discovery):
    """Normalize an unqualified XCTest classname only when discovery uniquely resolves it."""
    require(xmls, "no xUnit reports")
    rows = []
    for p in xmls:
        for el in ET.parse(p).getroot().iter("testcase"):
            cls, name = el.attrib.get("classname", ""), el.attrib.get("name", "")
            key = qualified(cls, name, discovery)
            markers = [e for e in el if e.tag in ("failure", "error", "skipped")]
            state = ("failure" if any(m.tag in ("failure", "error") for m in markers) else
                     "skipped" if markers or el.get("status", "").lower() in ("skipped", "notrun", "disabled") else "passed")
            detail = [m.attrib.get("message", "") + " " + "".join(m.itertext()) for m in markers]
            rows.append({"id": key, "state": state, "detail": detail})
    require(rows, "xUnit contains zero testcases")
    return rows


def match(rows, expected, require_green=True):
    ids = [r["id"] for r in rows]
    duplicated = [k for k, n in collections.Counter(ids).items() if n != 1]
    require(not duplicated, f"duplicate XML testcases: {duplicated}")
    missing = sorted(expected - set(ids))
    unexpected = sorted(set(ids) - expected)
    require(not missing and not unexpected, f"discovery/XML mismatch: missing={missing}, unexpected={unexpected}")
    bad = [r for r in rows if r["state"] != "passed"]
    if require_green:
        require(not bad, f"skipped/failed cases: {[(r['id'],r['state']) for r in bad]}")
    return bad


def verify(variant, evidence):
    require(variant in BLOBS, "unknown variant")
    require(git("rev-parse", "HEAD") == (HEAD if variant == "candidate" else BASE), "unexpected source HEAD")
    require(git("hash-object", str(SRC)) == BLOBS[variant], "wrong test bytes")
    require(git("rev-parse", "HEAD:packages/Loom") == git("-C", "packages/Loom", "rev-parse", "HEAD") == LOOM, "wrong real engine")
    require(not any(ENV.get(k) for k in ("LOOM_BIN", "LOOM_CLI_NO_BUILD", "LOOM_SWIFTPM_NATIVE")), "unexpected tooling override")
    evidence.mkdir(parents=True, exist_ok=True)
    require(not (evidence/"stages.json").exists(), "old receipts would contaminate this run")
    stages = {}
    discovered = set()
    members = set(re.findall(r"^\s*func (test\w+)\(", SRC.read_text(), re.M))
    require(len(members) == (7 if variant == "candidate" else 6) and (NEW in members) == (variant == "candidate"), "wrong class shape")
    class_ids = {f"LoomTelegramTests.{CLS}/{m}" for m in members}

    def stage(name, fn):
        try:
            fn()
        except Exception as exc:
            stages[name] = {"status": "FAILED", "reason": str(exc)}
        else:
            stages[name] = {"status": "passed"}
        print(name, json.dumps(stages[name], ensure_ascii=False), flush=True)
        save_json(evidence/"stages.json", stages)
        return stages[name]["status"] == "passed"

    def discover():
        p = evidence/"discovery"
        rc = cmd(["swift", "test", "--package-path", PKG, "list"], p)
        require(rc == 0, f"test discovery/build exited {rc}")
        for line in p.with_suffix(".stdout").read_text().splitlines():
            m = QID.fullmatch(line.strip())
            if m:
                discovered.add("/".join(m.groups()))
        require(class_ids <= discovered and len(discovered) > len(class_ids), "missing class or package tests in discovery")
        require(any(k.startswith("LoomTelegramUITests.") for k in discovered), "missing UI test target in full package discovery")
        save_json(evidence/"discovered.json", sorted(discovered))
        print(f"Discovered {len(discovered)} package cases, {len(class_ids)} exact class cases.", flush=True)

    def test(name, full=False):
        folder = evidence/name
        folder.mkdir()
        with tempfile.TemporaryDirectory(prefix="tg707-", dir=os.environ.get("RUNNER_TEMP")) as tmp:
            rc = cmd(TG + ([] if full else [CLS]), folder/"tgtest", tmp)
            files = sorted(Path(tmp).glob("tgtest-*/packages-LoomTelegram*"))
            for f in files:
                if f.is_file() and f.suffix in (".log", ".xml"):
                    shutil.copyfile(f, folder/f.name)
        rows = cases(sorted(folder.glob("*.xml")), discovered or class_ids)
        save_json(folder/"cases.json", rows)
        counts = dict(collections.Counter(r["state"] for r in rows))
        print(f"{name}: {counts}; {len(rows)} xUnit entries", flush=True)
        if full:
            require(discovered and len(discovered) > len(class_ids), "cannot prove complete full package without successful discovery")
        expected = discovered if full else class_ids
        # The parallel SwiftPM xUnit writer treats XCTSkip as subprocess success on some
        # Xcode toolchains. Obtain real terminal events through a second, standard tgtest
        # serial run. This is corroboration, never a retry: BOTH runs must pass.
        serial = folder/"serial"
        serial.mkdir()
        with tempfile.TemporaryDirectory(prefix="tg707-serial-", dir=os.environ.get("RUNNER_TEMP")) as tmp:
            src = ["tools/tgtest", "--serial", "--no-retry", "--package", PKG]
            serial_rc = cmd(src + ([] if full else [CLS]), serial/"tgtest", tmp)
            for f in Path(tmp).glob("tgtest-*/packages-LoomTelegram*.log"):
                shutil.copyfile(f, serial/f.name)
        terminal = (serial/"packages-LoomTelegram.log").read_text(errors="replace")
        actual = terminal_cases(terminal, discovered or class_ids)
        save_json(serial/"cases.json", actual)
        states = dict(collections.Counter(r["state"] for r in actual))
        print(f"{name}, serial XCTest terminals: {states}", flush=True)
        match(actual, expected)
        summaries = [line for line in terminal.splitlines() if re.search(r"\bExecuted \d+ tests?\b", line)]
        require(summaries and not any(re.search(r"\b[1-9]\d* (?:tests? )?skipped\b|\bskipped [1-9]\d* tests?\b", line, re.I) for line in summaries),
                "missing overall XCTest execution summary or a nonzero skip count")
        match(rows, expected)
        require(rc == 0 and serial_rc == 0, f"tgtest exited parallel={rc}, serial={serial_rc}")

    def loom(action):
        p = evidence/("loom-" + action)
        rc = cmd(["tools/loom/loom", action, str(DOC), "--json"], p)
        require(rc == 0, f"Loom {action} exited {rc}")
        data = json.loads(p.with_suffix(".stdout").read_text())
        require(data.get("ok") is True, f"not ok: {data}")
        if action == "check":
            require(data["checked"] == data["files"] > 0 and data["nodes"] > 0, f"incomplete document check: {data}")
            require(not any(i["severity"] in ("error", "skipped") for i in data["issues"]), f"skipped/errored inputs: {data}")
            print(f"Loom compiled {data['checked']} files, {data['nodes']} nodes", flush=True)
        else:
            expected = re.findall(r'^test "([^"]+)"\s*\{', FIX.read_text(), re.M)
            actual = data["tests"]
            require(len(expected) == 13 and data["passed"] == len(expected) and data["failed"] == 0, f"incomplete 13-fixture receipt: {data}")
            require(collections.Counter(r["name"] for r in actual) == collections.Counter(expected) and
                    all(not r.get("error") and Path(r["file"]).resolve() == FIX.resolve() for r in actual), f"wrong executed fixtures: {data}")
            print("13/13 expected named real share.extension.test.loom cases passed", flush=True)

    def mutant():
        require(stages.get("class", {}).get("status") == "passed", "blocked: real complete candidate class did not pass")
        key = f"LoomTelegramTests.{CLS}/{NEW}"
        require(key in discovered, "blocked: new test was not discovered")
        orig = DOC.read_bytes()
        from_ = b"from shareExtension.items(itemsMode(), inDestination() ? last(destinations).peerId : folderId ?? 0, itemsQuery())"
        to = from_[:-len(b"itemsQuery())")] + b'itemsMode() == "community" ? query : itemsQuery())'
        require(orig.count(from_) == 1 and not DOC.is_symlink() and git("hash-object", str(DOC)) == git("rev-parse", f"HEAD:{DOC}"), "wrong isolated mutation site")
        folder = evidence/"negative-control"
        folder.mkdir()
        try:
            DOC.write_bytes(orig.replace(from_, to))
            require(git("diff", "--name-only") == str(DOC), "mutation escaped one isolated runtime document")
            out = folder/"negative.xml"
            rc = cmd(["swift", "test", "--package-path", PKG, "--skip-build", "--parallel", "--num-workers", "1",
                      "--filter", "^" + re.escape(key) + "$", "--xunit-output", str(out)], folder/"swift")
            rows = cases([out], discovered)
            save_json(folder/"cases.json", rows)
            bad = match(rows, {key}, require_green=False)
            require(rc != 0 and len(bad) == 1 and bad[0]["state"] == "failure", "mutant must cause precisely the new case to fail, not skip/build failure")
            diag = " ".join(bad[0]["detail"]) + " " + " ".join((folder/("swift"+ext)).read_text(errors="replace") for ext in (".stdout", ".stderr"))
            require("XCTAssertEqual" in diag and "community 500 iVeR" in diag, "mutant did not prove the extra typed community source-request assertion")
        finally:
            DOC.write_bytes(orig)
            require(git("hash-object", str(DOC)) == git("rev-parse", f"HEAD:{DOC}"), "failed to restore immutable document after mutation")

    stage("discover", discover)
    stage("class", lambda: test("class"))
    if variant == "candidate":
        stage("negative-control", mutant)
        stage("restored-class", lambda: test("restored-class"))
    for action in ("check", "test"):
        stage("loom-" + action, lambda action=action: loom(action))
    stage("full-package", lambda: test("full-package", full=True))
    stage("unchanged", lambda: require(not git("status", "--porcelain","--untracked-files=normal"), "worktree changed after checks"))
    receipts = {str(f.relative_to(evidence)): hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(evidence.rglob("*")) if f.is_file()}
    save_json(evidence/"sha256.json", receipts)
    return 0 if all(r["status"] == "passed" for r in stages.values()) else 1


if __name__ == "__main__":
    sys.exit(verify(sys.argv[1], Path(sys.argv[2]).resolve()))
