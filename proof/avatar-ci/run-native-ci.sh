#!/usr/bin/env bash
# Environment requirements: official pinned compiled LoomDesktop, Python 3 + PIL, Ubuntu mesa-vulkan-drivers.
# Fresh public-only tg checkout at the asserted engine pin with real host profile and localization data.
set -euo pipefail
: "${TG_ROOT:?}" "${LOOM_BIN:?}" "${BASE_DOC:?}" "${CANDIDATE_DOC:?}" "${EVIDENCE:?}"
export TG_ROOT LOOM_BIN
SCRIPTS="$(cd "$(dirname "$0")" && pwd)"
export TG_STRINGS="${TG_STRINGS:-$TG_ROOT/Telegram-Mac/en.lproj/Localizable.strings}"
mkdir -p "$EVIDENCE"/{before,after}
test -s "$TG_STRINGS"; test -f "$TG_ROOT/packages/LoomTelegram/Sources/LoomTelegram/Resources/families/media.loom"
actual_pin="$(git -C "$TG_ROOT" ls-tree HEAD packages/Loom | awk '{print $3}')"
test "$actual_pin" = 3215d85c8e4734ede3774e7c03cc29572621ed37
# In GitHub Actions, download prebuilt-forest artifact from own project using Actions read-only permission:
# gh api repos/Aerennel/telegram-macos/actions/artifacts/17868397933/zip > renderer.zip
# printf '%s  %s\n' 3567170c453357aa5725424a403d86f64247a759ad6ea1f807ee1098ae250a28 renderer.zip | sha256sum --check
# unzip -q renderer.zip -d renderer && (cd renderer && sha256sum -c SHA256SUMS && grep -Fx "Loom: $actual_pin" provenance.txt && tar xzf LoomDesktop.tar.gz)
{
 echo "engine=$actual_pin"
 echo "telegram checkout=$(git -C "$TG_ROOT" rev-parse HEAD)"
 sha256sum "$BASE_DOC" "$CANDIDATE_DOC" "$LOOM_BIN" "$TG_STRINGS" "$TG_ROOT/packages/LoomTelegram/Sources/LoomTelegram/Resources/prelude.loom"
} > "$EVIDENCE/provenance.txt"
/usr/bin/python3 "$SCRIPTS/native_matrix.py" "$BASE_DOC" "$EVIDENCE/before" baseline full
/usr/bin/python3 "$SCRIPTS/native_matrix.py" "$CANDIDATE_DOC" "$EVIDENCE/after" candidate full
/usr/bin/python3 "$SCRIPTS/verify-native.py" "$EVIDENCE/before" "$EVIDENCE/after"
for version in before after; do
 if [[ "$version" = before ]]; then doc="$BASE_DOC"; else doc="$CANDIDATE_DOC"; fi
 "$LOOM_BIN" --test "${doc%.loom}.test.loom" --prelude "$TG_ROOT/packages/LoomTelegram/Sources/LoomTelegram/Resources/prelude.loom" --strings "$TG_STRINGS" | tee "$EVIDENCE/$version/upstream-sidecar.txt"
done
