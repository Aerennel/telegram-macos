#!/usr/bin/env bash
# Fork-only separate Ubuntu 24.04 job. No network use at app runtime. No writes to upstream.
# This is a deliberately different dependency combination, never exact private-gitlink evidence.
# Run from a full candidate checkout. Output should go to a fresh path outside the working tree.
set -euo pipefail
export GIT_TERMINAL_PROMPT=0 GIT_PAGER=cat PAGER=cat
ROOT="$(cd "${TG_ROOT:-.}" && pwd)"
OUT="${HOST_EVIDENCE:?set HOST_EVIDENCE to a disposable absolute path}"
mkdir -p "$OUT"
stamp() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*" | tee -a "$OUT/stages.log"; df -Pk "$OUT" | tail -1 >>"$OUT/disk-kib.txt"; }
trap 'r=$?; echo "phase=${phase:-preflight} exit=$r" >>"$OUT/status.txt"' EXIT
cd "$ROOT"
IOS_PUBLIC=d97259c9d03100d284a1a1fe1da3428795872cfc
LOOM_PIN=3215d85c8e4734ede3774e7c03cc29572621ed37
IOS_PRIVATE=32c67f0439d687ab81fb288ec40ca7df5f9d5e8b
SOURCE=packages/AvatarEditorUI/Sources/AvatarEditorUI/Loom/avatar.constructor.loom
{
 echo "Telegram $(git rev-parse HEAD), tree $(git rev-parse 'HEAD^{tree}')"
 echo "Avatar doc $(git rev-parse HEAD:$SOURCE), docs/production engine target $(git rev-parse HEAD:submodules/telegram-ios)"
 echo "Public contributor fallback to test: $IOS_PUBLIC (not $IOS_PRIVATE)"
 echo "Loom $(git rev-parse HEAD:packages/Loom)"
 uname -m; cat /etc/os-release|grep PRETTY_NAME; df -h "$OUT"
} | tee "$OUT/provenance.txt"
[[ "$(git rev-parse HEAD:packages/Loom)" = "$LOOM_PIN" && "$(git rev-parse HEAD:submodules/telegram-ios)" = "$IOS_PRIVATE" ]]
# Local preflight is intentionally independent of the full host phase; never say the build ran if this fails.
need=0; for tool in swift rustup cargo clang cmake meson ninja nasm python3 git; do
 if command -v "$tool" >/dev/null; then printf '%s: %s\n' "$tool" "$(command -v "$tool")"; else echo "Missing tool: $tool"; need=1; fi
done | tee "$OUT/toolchain.txt"
if grep -q '^Missing tool:' "$OUT/toolchain.txt"; then echo "Missing tool(s); no staging, build or sample run." >&2; exit 4; fi
swift --version|tee -a "$OUT/provenance.txt"; rustc --version|tee -a "$OUT/provenance.txt"
test "$(/usr/bin/env swift --version | head -1 | grep -c 'Swift version 6.4.4 ')" -eq 1
[[ "${1:-}" != --preflight ]] || exit 0
[[ "$(git rev-parse HEAD)" = "${CANDIDATE_COMMIT:?set the pinned candidate commit}" ]]
[[ "$(git rev-parse HEAD:$SOURCE)" = b99f74b5cc345c24665638a2627c989ac5d1f27b ]] || { echo "unexpected avatar source; review before rerun"; exit 5; }
[[ -z "$(git status --porcelain --untracked-files=no --ignore-submodules=all)" ]] || { echo 'Tracked files changed; use a clean candidate checkout'; exit 5; }
JOBS="${HOST_JOBS:-3}"
# Fresh, disposable, ordinary public GHA checkout only; this deliberately changes its own submodule configuration.
g() { git -c url.https://github.com/.insteadOf=git@github.com: "$@"; }
phase=public_source; stamp "$phase"
live="$(git ls-remote https://github.com/TelegramMessenger/Telegram-iOS.git refs/heads/loom-macos-pin)"
[[ -n "$live" ]]; echo "Current public branch: $live (using explicit fallback commit)" >> "$OUT/provenance.txt"
git config submodule.packages/Loom.url https://github.com/TelegramMessenger/Loom.git
git config submodule.submodules/tg_owt.url https://github.com/macosswift/tg_owt.git
git config submodule.submodules/tgcalls.url https://github.com/TelegramMessenger/tgcalls.git
git config submodule.submodules/tlottie.url https://github.com/dkaraush/tlottie.git
g submodule update --init --filter=blob:none -- packages/Loom submodules/tg_owt submodules/tgcalls submodules/tlottie
[[ ! -e submodules/telegram-ios/.git ]] || { echo 'Refusing to overwrite an existing iOS dependency'; exit 6; }
# Full history essential for tools/engine/stage.py (old SwiftTL generator revision).
git clone --filter=blob:none --single-branch --branch loom-macos-pin https://github.com/TelegramMessenger/Telegram-iOS.git submodules/telegram-ios
git -C submodules/telegram-ios checkout --detach "$IOS_PUBLIC"
[[ "$(git -C submodules/telegram-ios rev-parse HEAD)" = "$IOS_PUBLIC" ]]
git -C submodules/telegram-ios rev-parse '52a7bbfe55^' >>"$OUT/provenance.txt"
g -C submodules/telegram-ios submodule update --init --filter=blob:none -- third-party/mtproto-engine third-party/td/td
git -C submodules/telegram-ios submodule status third-party/mtproto-engine third-party/td/td >>"$OUT/provenance.txt"
phase=stage; stamp "$phase"; ENGINE="${RUNNER_TEMP:-$OUT}/avatar-public-engine"
python3 -B tools/engine/stage.py "$ENGINE" 2>&1 | tee "$OUT/stage.log"
test -f "$ENGINE/Package.swift"
# Use the upstream builder, including all of its native media/calling dependencies and its entire test suite.
phase=telegram_debug; stamp "$phase"; S="${RUNNER_TEMP:-$OUT}/telegram-debug-cache"
build_rc=0
python3 -B packages/TelegramHost/build.py --configuration debug --engine "$ENGINE" --jobs "$JOBS" --scratch "$S" --test 2>&1 | tee "$OUT/build-and-tests.log" || build_rc=$?
echo "$build_rc" >"$OUT/full-build-and-tests.exit"
if [[ ! -x "$S/debug/Telegram" ]]; then echo "No Telegram binary: sample and Settings route not tested"; if [[ "$build_rc" -ne 0 ]]; then exit "$build_rc"; else exit 7; fi; fi
# If a suite failed late, still gather the targeted facts. Preserve the aggregate failure when returning.
phase=targeted; stamp "$phase"; export TELEGRAM_ENGINE="$ENGINE"
E="$S/debug/TelegramHostPackageTests.xctest"; test -x "$E"
"$E" --list-tests >"$OUT/registered-tests.txt"
for name in testTheAvatarConstructorOpensFromTheProfilePhotoAction testTheAvatarConstructorOpensWithTheScreensOfThePackage; do
 t="$(grep -F "/$name" "$OUT/registered-tests.txt" | grep -E "/$name$")"
 [[ -n "$t" && "$(printf '%s\n' "$t" | wc -l)" = 1 ]]
 "$E" "$t" 2>&1 | tee "$OUT/$name.log"
 grep -Eq 'Executed 1 test, with 0 failures|Executed 1 test, with 0 failure' "$OUT/$name.log"
done
phase=offline_sample; stamp "$phase"
mkdir -p "$OUT/sample" "$OUT/runtime"; chmod 0700 "$OUT/runtime"
for size in 380,360 640,360 540,540; do
 run="$OUT/sample/$size"; mkdir -p "$run"/{config,data,fake-account}
 # Actual production app screenshot using its sample direct-open, not a document fixture;
 # the separate AccountMediaTests above is the genuine profile-photo action integration.
 XDG_CONFIG_HOME="$run/config" XDG_DATA_HOME="$run/data" XDG_RUNTIME_DIR="$OUT/runtime" \
 "$S/debug/Telegram" --day --root "$run/account-root" --sample "$run/fake-account" --open avatar.constructor --size "$size" --wait 3 --shot "$run/shot.png" --tree "$run/tree.json" 2>&1 | tee "$run/app.log"
 test -s "$run/shot.png"; test -s "$run/tree.json"
 python3 - "$run/tree.json" "$size" <<'PY'
import json,sys
from PIL import Image
from pathlib import Path
w,h=map(int,sys.argv[2].split(','));p=Path(sys.argv[1]);assert Image.open(p.with_name('shot.png')).size==(w,h)
tree=json.loads(p.read_text());found={}
for k in ('set','close'):
 targets=[r for r in tree if r.get('id')==k and r.get('visible') and r.get('tappable')]
 assert targets,(k,'missing/hidden; inspect production hierarchy, do not bypass',len(tree))
 good=[]
 for r in targets:
  x,y,a,b=r['frame']
  if a>0 and b>0 and x>=-.01 and y>=-.01 and x+a<=w+.02 and y+b<=h+.02:good.append(r)
 assert good,(k,'clipped',targets);found[k]=[r['frame'] for r in good]
print(found)
PY
done
phase=done; stamp "$phase"; exit "$build_rc"
