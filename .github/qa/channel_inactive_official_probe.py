#!/usr/bin/env python3
"""Fork-only offline Linux app evidence. No mock network responses, no submitting buttons.
Run clean against unchanged app; install instruments only TelegramStart launch entry for the second build.
Test inputs stand in for quota responses. It is not a live join, creation, or upgrade."""
import argparse, hashlib, json, os, re, struct, subprocess, sys, tempfile
from pathlib import Path

MARK = "TG6779_EVIDENCE "
REASONS = {"join-ordinary": ("Join.ChannelsTooMuch", False),
           "join-unresolved": ("Join.ChannelsTooMuch", True),
           "create-nil": ("Create.ChannelsTooMuch", True),
           "upgrade-ordinary": ("Upgrade.ChannelsTooMuch", False)}
ANCHOR = "        guard context != nil, let screen else { return }\n"
HOOK = r'''        #if DEBUG && os(Linux)
        // Disposable fork-only native QA entry. Never start a real join, create, upgrade, payment or leave.
        if screen.hasPrefix("qa6779-"), let context,
           ProcessInfo.processInfo.environment["TG6779_PROBE"] == "1",
           CommandLine.arguments.contains("--sample") {
            let mode = String(screen.dropFirst("qa6779-".count))
            let runWindow = window, report = warn
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) {
                let present = AppActions.isRegistered(.featureShowInactiveChannels)
                let before = Set(LoomModals.controllers(in: runWindow).map { ObjectIdentifier($0) })
                let ordinary = Analytics.shared.privacyContext(peerId: context.peerId)
                switch mode {
                case "join-ordinary": presentJoinChannelError(.tooMuchJoined, context: context, analyticsContext: ordinary)
                case "join-unresolved": presentJoinChannelError(.tooMuchJoined, context: context)
                case "create-nil": AppActions.perform(.featureShowInactiveChannels, context, (.create, nil))
                case "upgrade-ordinary": AppActions.perform(.featureShowInactiveChannels, context, (.upgrade, ordinary))
                default: report("TG6779_INVALID"); return
                }
                func collect(_ tries: Int) {
                    let fresh = LoomModals.controllers(in: runWindow).compactMap { $0 as? LoomScreenModal }.filter {
                        !before.contains(ObjectIdentifier($0)) && $0.screen.screenId == "channel.inactive"
                    }
                    let one = fresh.count == 1 ? fresh.first : nil
                    let state = one?.screen.currentState ?? [:]
                    let reason = state["reason"]?.asString ?? ""
                    if (one == nil || reason.isEmpty) && tries > 0 {
                        DispatchQueue.main.asyncAfter(deadline: .now() + 0.15) { collect(tries - 1) }
                        return
                    }
                    let origin = one?.analyticsContext
                    let result: [String: Any] = [
                        "mode": mode, "registered": present, "newMatchingModalsInInputWindow": fresh.count,
                        "screen": one?.screen.screenId ?? "", "reason": reason, "nonNilOrigin": origin != nil,
                        "matchingOrigins": origin != nil && origin === one?.screen.analyticsContext,
                        "excluded": origin?.isExcluded ?? false, "sampleOriginOrdinary": !ordinary.isExcluded,
                        "submitted": state["submitted"]?.isTruthy ?? true, "leaving": state["leaving"]?.isTruthy ?? true,
                    ]
                    if let data = try? JSONSerialization.data(withJSONObject: result, options: [.sortedKeys]),
                       let json = String(data: data, encoding: .utf8) { report("TG6779_EVIDENCE " + json) }
                }
                collect(40)
            }
            return
        }
        #endif
'''
def unique(source, match, new):
    if source.count(match) != 1: raise RuntimeError("QA overlay anchor not unique: " + repr(match))
    return source.replace(match, new)
def install(root):
    host = root / "packages/TelegramHost"
    start = host / "Sources/TelegramStart/StartApp.swift"
    package = host / "Package.swift"
    code = unique(start.read_text(), "import AppWiring\n", "#if DEBUG && os(Linux)\nimport AppAnalytics\nimport ChatCore\n#endif\nimport AppWiring\n")
    code = unique(code, ANCHOR, ANCHOR + HOOK)
    anchor = 'let linuxStart: [Target.Dependency] = [.product(name: "LinuxServices", package: "LinuxServices")]'
    manifest = unique(package.read_text(), anchor, anchor[:-1] + ', .product(name: "AppAnalytics", package: "AppAnalytics")]')
    start.write_text(code); package.write_text(manifest)
    print("Probe installed only in TelegramHost start and its Linux dependencies")
def check(value, why):
    if not value: raise ValueError(why)
def assess(log, shot, rows, mode, marker):
    check(shot.startswith(b"\x89PNG\r\n\x1a\n") and len(shot) >= 1000 and shot[12:16] == b'IHDR', "not a native PNG")
    w,h = struct.unpack(">II",shot[16:24])
    check(w >= 800 and h >= 580, "unexpectedly small PNG")
    check(isinstance(rows,list) and rows, "missing native element tree")
    visible = [r for r in rows if isinstance(r,dict) and r.get('visible') is not False]
    texts = {str(r.get(k, '')).strip().lower() for r in visible for k in ('text','label','title') if r.get(k)}
    ids = {str(r['id']) for r in visible if r.get('id')}
    sceneids = {i for i in ids if i.startswith('_id_peer_') or i in ('_id_loading','_id_text','_id_premium','nameRow','topicIcon','editor')}
    # Native Elements may expose the document body but not the chrome; distinguish it from the main chat.
    if marker == "channel.inactive":
        matched = sorted(texts & {'limit reached','least active','too many groups and channels'})
        check(matched or sceneids & {'_id_loading','_id_premium','_id_text'}, "no inactive-channel text/element visible in native tree")
    else:
        matched = sorted(texts & {'new topic','edit topic','topic name'})
        check(matched or sceneids & {'topicIcon','nameRow'}, "no forum topic editor marker visible in native tree")
    out = {'pngSize':[w,h],'pngBytes':len(shot),'pngSHA256':hashlib.sha256(shot).hexdigest(),
           'treeRows':len(rows),'visibleRows':len(visible),'matchedLabels':matched,'screenElementIDs':sorted(sceneids)}
    records = [json.loads(line.split(MARK,1)[1]) for line in log.splitlines() if MARK in line]
    if mode:
        reason, excluded = REASONS[mode]
        expected = {'mode':mode,'registered':True,'newMatchingModalsInInputWindow':1,'screen':'channel.inactive','reason':reason,
                    'nonNilOrigin':True,'matchingOrigins':True,'excluded':excluded,'sampleOriginOrdinary':True,
                    'submitted':False,'leaving':False}
        check(len(records)==1 and records[0] == expected, f"production action receipt mismatch: {records!r}; expected {expected}")
        out['productionActionReceipt']=records[0]
    else: check(not records, "expected no instrumented action receipt from stock entry")
    return out

def run(app, out, phase):
    app=app.resolve(); out=out.resolve(); out.mkdir(parents=True,exist_ok=True)
    check(app.is_file() and os.access(app,os.X_OK), "full app binary is not executable")
    check(os.environ.get("DISPLAY"), "run inside a real display or xvfb-run")
    runs=([(None,"channel.inactive",theme) for theme in ("day","night")]
           if phase=="clean" else [(mode,"channel.inactive",theme) for mode,theme in zip(REASONS,("day","night","day","night"))])
    errors=[]
    for mode,page,theme in runs:
        dest=out/(phase+"-"+(mode or page)+"-"+theme); dest.mkdir(exist_ok=True)
        for n in ('native.png','tree.json','pass.json','failed.txt'):
            (dest/n).unlink(missing_ok=True)
        with tempfile.TemporaryDirectory(prefix="tg6779-sample-") as d:
            home=Path(d); sample=home/'synthetic-media'; sample.mkdir()
            env=os.environ.copy(); env.update({'TG_OFFLINE_SEED_ONLINE':'1','TG6779_PROBE':'1' if mode else '0',
                            'HOME':d,'XDG_DATA_HOME':str(home/'data'),'XDG_CONFIG_HOME':str(home/'config'),'XDG_CACHE_HOME':str(home/'cache')})
            env['TG_ISOLATED_PROFILE']='c6779-'+env['ARM'][0]+'-'+os.urandom(8).hex()
            check(re.fullmatch('[a-z0-9-]{1,32}',env['TG_ISOLATED_PROFILE']) and 'TG_RUST_UI_PAGES' not in env, 'isolated app/default renderer required')
            cmd=[str(app),'--root',str(home/'root'),'--sample',str(sample),'--'+theme,'--size','1100x800',
                 '--open',('qa6779-'+mode if mode else page),'--wait','14','--shot',str(dest/'native.png'),'--tree',str(dest/'tree.json')]
            try:
                # The inherited XAUTHORITY was created by xvfb-run outside the isolated HOME.
                p=subprocess.run(cmd,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=185)
                log=p.stdout.decode('utf-8','replace')
                (dest/'app.log').write_text(log.replace(d,'<sample>'))
                check(p.returncode == 0,f'Telegram exit {p.returncode}')
                result=assess(log,(dest/'native.png').read_bytes(),json.loads((dest/'tree.json').read_text()),mode,page)
                result.update(isolatedProfile=env['TG_ISOLATED_PROFILE'],rustPageOverride=None)
                (dest/'pass.json').write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
                print(dest.name, json.dumps(result,sort_keys=True),flush=True)
            except Exception as e:
                msg=f"{dest.name}: {e}"; (dest/'failed.txt').write_text(msg+'\n'); errors.append(msg); print(msg,file=sys.stderr,flush=True)
    if errors: raise SystemExit("\n".join(errors))
if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__); subs=p.add_subparsers(dest='action',required=True)
    i=subs.add_parser("install"); i.add_argument("--root",type=Path,default=Path.cwd())
    t=subs.add_parser("run"); t.add_argument("--phase",choices=('clean','instrumented'),required=True)
    t.add_argument("--app",type=Path,required=True); t.add_argument("--out",type=Path,required=True)
    a=p.parse_args()
    if a.action=="install": install(a.root)
    else: run(a.app,a.out,a.phase)
