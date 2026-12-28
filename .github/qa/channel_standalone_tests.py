#!/usr/bin/env python3
"""Fork-only QA. Do not copy into the submitted production patch."""
import argparse
import collections
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

CASES = {
    'AppWiring': ('PageWiringTests', (
        'testTheSettingsOfAHiddenChannelStayClosed',
        'testThePagesThatCreateAChatSayWhyTheServerRefused',
        'testARefusedSettingOfAGroupIsNotShownAsSaved',
        'testChannelReactionsShowsTheRequiredBoostLevel',
        'testAGroupIsGivenOnlyAPackOfTheKindItsPageIsFor',
    ), '5b54891566d9f8a4a0c122b0f6b89a77367f23ff'),
    'FeatureNavigation': ('FeatureNavigationAppActionsTests', (
        'testFeatureNavigationAppActionsRegisterByTypedKey',
    ), '4b8aa6606686fbe2d9843a3240b17e8226fcad34'),
}

# All named undefined references actually shown in job 162053817751; ld.lld stopped after its error limit.
SYMBOLS = """loom_text_glyph_count loom_vector_plan loom_vector_layouts loom_text_pairs
loom_text_window loom_text_menu_plan loom_text_menu_kind loom_text_edits loom_page_fill
loom_swipe_icon loom_swipe_button loom_swipe_header loom_swipe_layout loom_swipe_command
loom_swipe_configure loom_swipe_parameters loom_swipe_sample loom_swipe_info""".split()
OLD = 'https://github.com/Aerennel/telegram-macos/actions/runs/52390590738/job/162053817751'
ANSI = re.compile(r'\x1b\[[;0-9]*[A-Za-z]')
TERMINAL = re.compile(r"""Test Case ['"]([^'"]+)['"] (passed|failed|skipped)\b""")

def need(one, reason):
    if not one:
        raise RuntimeError(reason)

def run(*words, **kw):
    return subprocess.check_output([os.fspath(i) for i in words], text=True, **kw)

def write(path, obj):
    path.write_text(json.dumps(obj, indent=2, sort_keys=True) + '\n')

def blob(root, path):
    return run('git', '-C', root, 'hash-object', '--no-filters', '--', path).strip()

def build_module(root):
    spec = importlib.util.spec_from_file_location('channel_standalone_host', root / 'packages/TelegramHost/build.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    need(module.SYSTEM == 'Linux', 'this evidence is Linux-only')
    return module

def archive_check(root, out):
    lib = root / 'rust/app/build/libloom_bridge.a'
    need(lib.is_file() and lib.stat().st_size > 0, 'missing real Rust archive')
    defs = run('nm', '-g', '--defined-only', lib)
    (out / 'bridge-nm.txt').write_text(defs)
    exported = {cols[2] for line in defs.splitlines() if len(cols := line.split()) == 3 and cols[1] in ('T', 'W')}
    source = (root / 'packages/Loom/rust/bridge/src/border.rs').read_text()
    for symbol in SYMBOLS:
        need(symbol in exported and re.search(r'\b' + re.escape(symbol) + r'\b', source),
             f'{symbol} missing from actual archive/source')
    write(out / 'verified-bridge-symbols.json', {
        'visibleFromPreviouslyFailedLink': SYMBOLS, 'previousJob': OLD,
        'archiveSHA256': run('sha256sum', lib).split()[0],
        'memberListing': run('ar', 't', lib).splitlines(),
        'pinnedSourceBlob': blob(root / 'packages/Loom', 'rust/bridge/src/border.rs'),
    })
    print('Real archive exports all', len(SYMBOLS), 'names previously reported by the linker.', flush=True)

def native(root, engine, scratch, out, jobs):
    # The window library embeds the same code. For package tests the documented
    # stand-alone route is one REAL static Rust bridge, not both Rust providers.
    need(os.environ.get('TELEGRAM_RUST_STANDALONE') == '1', 'stand-alone required')
    need(os.environ.get('TELEGRAM_ENGINE') == str(engine), 'staging folder mismatch')
    archive_check(root, out)
    build = build_module(root)
    os.environ.pop('CARGO_BUILD_TARGET', None)
    native = build.engine_library(engine, jobs)
    calls = build.call_engine(jobs)
    need(build.speech_library(), 'speech library build did not complete')
    bridge = root / 'rust/app/build'
    speech = root / 'core-xprojects/speech-native/build'
    for f in [native / 'libclient_native.a', calls / 'libcall_engine.so', calls / 'libopus.a', speech / 'libtelegram_speech.a']:
        need(f.is_file() and f.stat().st_size > 0, 'missing actual native dependency ' + str(f))
    env = {
        'TELEGRAM_ENGINE': str(engine), 'TELEGRAM_RUST_STANDALONE': '1',
        'LOOM_RUST_LIBRARY': str(bridge), 'CLIENT_NATIVE_LIBRARY': str(native),
        'CLIENT_CALLS_LIBRARY': str(calls), 'VOICE_OPUS_LIBRARY': str(calls.parent),
        'LD_LIBRARY_PATH': ':'.join([str(calls), *([os.environ['LD_LIBRARY_PATH']] if os.environ.get('LD_LIBRARY_PATH') else [])]),
    }
    write(out / 'native-env.json', env)
    for mode in ('app', 'standalone'):
        actual = dict(os.environ, **env)
        if mode == 'app':
            actual.pop('TELEGRAM_RUST_STANDALONE')
        command = ['swift', 'package', '--manifest-cache', 'none', '--package-path', str(root / 'packages/TelegramRust'),
                   '--scratch-path', str(scratch.parent / ('manifest-' + mode)), 'dump-package']
        raw = run(*command, cwd=root, env=actual)
        (out / ('telegram-rust-manifest-' + mode + '.json')).write_text(raw)
        target, = [t for t in json.loads(raw)['targets'] if t['name'] == 'TelegramRust']
        settings = [s['kind'] for s in target.get('settings', [])]
        linked = any(s.get('linkedLibrary', {}).get('_0') == 'loom_bridge' for s in settings)
        configured = any(s.get('unsafeFlags', {}).get('_0') == ['-L', str(bridge)] for s in settings)
        need((linked, configured) == (mode == 'standalone', mode == 'standalone'), 'unexpected ' + mode + ' manifest: ' + str(settings))
    print('Actual manifest: app omits loom_bridge, package runner links -L', bridge, '-lloom_bridge.', flush=True)

def audit_receipts(xml_path, log_path, cls, expected, require_all=True):
    expected = set(expected)
    def full(text):
        return text.rsplit('.', 1)[-1]
    observed = []
    code = ET.parse(xml_path)
    for case in code.iter():
        if case.tag.rsplit('}', 1)[-1] != 'testcase':
            continue
        name = case.get('name', '').removesuffix('()')
        need(full(case.get('classname', '')) == cls and name in expected, 'wrong XML case: ' + str(case.attrib))
        need(not any(i.tag.rsplit('}', 1)[-1] in ('error', 'failure', 'skipped') for i in case.iter()),
             'failed/errored/skipped XML case ' + name)
        observed.append(name)
    need(collections.Counter(observed) == collections.Counter(expected), 'wrong or duplicate XML cases: ' + str(observed))
    results = collections.defaultdict(list)
    diagnostics = collections.deque(maxlen=32)
    with log_path.open(errors='replace') as lines:
        for line in lines:
            m = TERMINAL.search(ANSI.sub('', line))
            if not m:
                continue
            title, outcome = m.groups()
            if title.startswith('-[') and title.endswith(']') and ' ' in title:
                suite, method = title[2:-1].split(' ', 1)
            else:
                suite, _, method = title.rpartition('.')
            diagnostics.append((title, outcome))
            if full(suite) == cls and method in expected:
                results[method].append(outcome)
    need((not require_all or set(results) == expected) and all(outcomes == ['passed'] for outcomes in results.values()),
         f'missing, duplicate, skipped or failed actual XCTest terminal: {dict(results)}; last terminals {list(diagnostics)}')
    return sorted(f'{cls}.{m}' for m in expected)

def suite(root, scratch, out, package, jobs):
    cls, methods, digest = CASES[package]
    testdir = root / 'packages' / package
    source = Path('Tests') / (package + 'Tests') / (cls + '.swift')
    need(blob(testdir, source) == digest, 'original test source changed')
    need(all(re.search(r'\bfunc\s+' + re.escape(n) + r'\s*\(', (testdir / source).read_text()) for n in methods), 'test source methods changed')
    env = dict(os.environ, **json.loads((out / 'native-env.json').read_text()))
    env['TG_ISOLATED_PROFILE'] = 'ch6779-' + os.environ['ARM'] + '-' + package
    need(env['TELEGRAM_RUST_STANDALONE'] == '1', 'unexpected Rust mode')
    defs = build_module(root)
    define = defs.app_information(defs.PACKAGE, 'Debug')['SOURCE']
    xml, log = out / (package + '.xml'), out / (package + '.log')
    need(not xml.exists() and not log.exists(), 'outdated report or log')
    argv = ['swift', 'test', '--package-path', str(testdir), '--scratch-path', str(scratch),
            '--configuration', 'debug', '--jobs', str(jobs), '--manifest-cache', 'none',
            '--filter', cls + '/(' + '|'.join(methods) + ')$', '--parallel', '--num-workers', '1',
            '--verbose', '--xunit-output', str(xml), '-Xswiftc', '-D' + define,
            '-Xswiftc', '-use-ld=lld', '-Xlinker', '-z', '-Xlinker', 'nostart-stop-gc',
            '-Xlinker', '-lfreetype', '-Xlinker', '-lfontconfig']
    print('Running', argv, flush=True)
    with log.open('wb') as stream:
        result = subprocess.run(argv, cwd=testdir, env=env, stdout=stream, stderr=subprocess.STDOUT)
    rc = result.returncode
    write(out / (package + '-invocation.json'), {'argv': argv, 'exit': rc, 'testSource': digest,
          'telegram': run('git', '-C', root, 'rev-parse', 'HEAD').strip(), 'loom': run('git', '-C', root / 'packages/Loom', 'rev-parse', 'HEAD').strip()})
    with log.open(errors='replace') as f:
        last = collections.deque(f, maxlen=65)
    print(''.join(i[:1450] for i in last), flush=True)
    # Inspect any real ELF runners/bundles even when run/test discovery failed.
    for pattern in [package + 'Tests-test-runner', package + 'Tests.so', package + 'PackageTests.xctest']:
        for binary in scratch.rglob(pattern):
            if not binary.is_file() or binary.is_symlink():
                continue
            with binary.open('rb') as f:
                if f.read(4) != b'\x7fELF':
                    continue
            suffix = '-' + hashlib.sha256(str(binary).encode()).hexdigest()[:10]
            receipt = out / (package + '-' + binary.name + suffix + '-elf.txt')
            with receipt.open('w') as f:
                f.write(str(binary) + '\n'); f.flush()
                subprocess.run(['readelf', '-d', binary], env=env, stdout=f, stderr=subprocess.STDOUT, check=True)
                # Record loader resolution; a running XCTest is the actual pass criterion.
                subprocess.run(['ldd', binary], env=env, stdout=f, stderr=subprocess.STDOUT)
    if rc:
        raise SystemExit(rc)
    # The parallel SwiftPM reporter can suppress successful child stdout. Its XML must
    # list every real ID, and any visible terminal must agree. Never retry a failed or
    # skipped run. A second, serial native run of the same built bundle provides
    # independent, explicit pass receipts for EVERY method.
    audit_receipts(xml, log, cls, methods, require_all=False)
    serial = [*argv[:argv.index('--parallel')], '--skip-build', '--verbose', *argv[argv.index('-Xswiftc'):]]
    replay = out / (package + '-serial.log')
    need(not replay.exists(), 'outdated serial log')
    serial_env = dict(env)
    serial_env['TG_ISOLATED_PROFILE'] += '-serial'
    with replay.open('wb') as stream:
        r = subprocess.run(serial, cwd=testdir, env=serial_env, stdout=stream, stderr=subprocess.STDOUT)
    write(out / (package + '-serial-invocation.json'), {'argv': serial, 'exit': r.returncode})
    with replay.open(errors='replace') as f:
        print(''.join(i[:1450] for i in collections.deque(f, maxlen=65)), flush=True)
    if r.returncode:
        raise SystemExit(r.returncode)
    ids = audit_receipts(xml, replay, cls, methods)
    write(out / (package + '-passed.json'), ids)
    print('Explicit XCTest passes:', ', '.join(ids), flush=True)

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=['native', *CASES])
    p.add_argument('--root', type=Path, default=Path.cwd())
    p.add_argument('--engine', type=Path, required=True)
    p.add_argument('--scratch', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--jobs', type=int, default=3)
    a = p.parse_args()
    root, engine, scratch, out = [i.resolve() for i in (a.root, a.engine, a.scratch, a.out)]
    need(1 <= a.jobs <= 3, 'expected bounded runner concurrency')
    out.mkdir(exist_ok=True, parents=True)
    if a.action == 'native':
        native(root, engine, scratch, out, a.jobs)
    else:
        suite(root, scratch, out, a.action, a.jobs)

if __name__ == '__main__':
    main()
