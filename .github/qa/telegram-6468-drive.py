#!/usr/bin/env python3
"""Fork-only native preflight. Run with an isolated Xvfb and fresh sample roots.
Uses telegram-6468-qa.py beside this file; no repository/PR mutations.
Outputs raw evidence even when no valid geometry or reproduction can be found.
"""
import argparse, importlib.util, json, os, re, signal, subprocess, sys, tempfile, time
from pathlib import Path
from PIL import Image

QA=Path(__file__).with_name("telegram-6468-qa.py").resolve()
spec=importlib.util.spec_from_file_location("tg6468qa",QA)
qa=importlib.util.module_from_spec(spec);spec.loader.exec_module(qa)
PY=sys.executable
class Inconclusive(Exception):pass

def jsonfile(path,obj):
    path.write_text(json.dumps(obj,indent=2,sort_keys=True)+"\n")

def call(cmd,log,env=None,timeout=100,cwd=None,check=True):
    with log.open("w") as f:
        p=subprocess.Popen([str(x) for x in cmd],stdout=f,stderr=subprocess.STDOUT,env=env,cwd=cwd,start_new_session=True)
        try: rc=p.wait(timeout)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid,signal.SIGKILL);p.wait()
            rc=124
    if check and rc: raise Inconclusive(f"exit {rc}: {log.name}")
    return rc

def qa_call(args,log,timeout=90,check=True):
    return call([PY,"-B",QA,*args],log,timeout=timeout,check=check)

def env_for(marked=False):
    env=os.environ.copy()
    env.update(TG_OFFLINE_SEED_ONLINE="1",TG_RUST_UI_PAGES="0",LOOM_GPUI_DAMAGE="1" if marked else "0",
               LC_ALL="C.UTF-8")
    if marked: env["LOOM_QA_DAMAGE_LOG"]="1"
    else: env.pop("LOOM_QA_DAMAGE_LOG",None)
    return env

def app_args(args,sample,root,w,h):
    root.parent.mkdir(parents=True,exist_ok=True)
    return [args.app,"--root",root,"--sample",sample,"--open","chat.screen","--peer","7770002",
            "--size",f"{w}x{h}","--scale","1","--day"]

def sticker(rows):
    # Source-confirmed family name. No guessed ids or coordinates.
    matches=[]
    for i,r in enumerate(rows):
        if r.get("visible") is not True or str(r.get("kind","")).lower()!="media":continue
        if not any(str(n).split("@",1)[0]=="StickerFrame" for n in r.get("components",[])):continue
        if r.get("clippedBy"): continue
        if not r.get("source"):continue
        fr=r["qaWindowFrame"]
        if fr[2]<30 or fr[3]<30:continue
        matches.append((i,r))
    if len(matches)!=1:
        raise Inconclusive(f"need exactly one visible unclipped, source-identified StickerFrame media; found {len(matches)}")
    return matches[0]

def subtract(a,b):
    if not qa.intersects(a,b):return [a]
    x,y,w,h=a;X,Y,W,H=b
    i,j,k,l=max(x,X),max(y,Y),min(x+w,X+W),min(y+h,Y+H)
    return [r for r in ([x,y,w,j-y],[x,l,w,y+h-l],[x,j,i-x,l-j],[k,j,x+w-k,l-j]) if r[2]>0 and r[3]>0]

def exposed_region(media,cards):
    pieces=[media]
    for card in cards:
        pieces=[p for r in pieces for p in subtract(r,qa.inset(card,-2))]
    pieces=[qa.inset(r,1) for r in pieces]
    pieces=[r for r in pieces if r[2]>=5 and r[3]>=5 and r[2]*r[3]>=80]
    if not pieces:return None
    return max(pieces,key=lambda r:r[2]*r[3])

def capture(args,sample,work,out,w,h):
    out.mkdir(parents=True,exist_ok=True)
    env=env_for()
    before=out/"before.json";held=out/"held.json"
    call([*app_args(args,sample,work/"before",w,h),"--wait","2","--wait","2","--wait","2",
          "--shot",out/"before.png","--tree",before],out/"before.log",env=env,timeout=args.capture_timeout)
    qa_call(["catalog",before],out/"before-catalog.jsonl")
    qa_call(["catalog",before,"--all"],out/"before-all.jsonl")
    qa_call(["target",before],out/"target.json")
    rows=qa.load_tree(before)
    i,row=sticker(rows)
    point=json.loads((out/"target.json").read_text())["point"]
    xy=",".join(map(str,point))
    call([*app_args(args,sample,work/"held",w,h),"--wait","2","--wait","2","--wait","2",
          "--drag",f"{xy},{sample/'animation.mp4'}","--wait","1","--wait","1",
          "--shot",out/"held.png","--tree",held],out/"held.log",env=env,timeout=args.capture_timeout)
    qa_call(["catalog",held],out/"held-catalog.jsonl")
    qa_call(["catalog",held,"--all"],out/"held-all.jsonl")
    # Actual card IDs from declared application template, checked for unique appearance.
    hold=qa.load_tree(held)
    cards=[k for k in ("drop.file","drop.media") if sum(r.get("id")==k and r.get("visible") is True for r in hold)==1]
    if set(cards)!={"drop.file","drop.media"}:raise Inconclusive("both real media/file drop cards not present exactly once")
    media="row:"+str(i)
    geomargs=["geometry","--baseline",before,"--held",held,"--viewport",w,h,"--media",media]
    for c in cards:geomargs.extend(["--cards",c])
    geom=out/"geometry.json"
    qa_call(geomargs,geom)
    plan=json.loads(geom.read_text())
    if not all(plan["card_declared_opaque"].values()):
        raise Inconclusive("inspected drop card color/opacity not explicitly opaque")
    for image in (out/"before.png",out/"held.png"):
        with Image.open(image) as im:
            if list(im.size)!=[w,h]:raise Inconclusive("captured screenshot extent != selected viewport")
    fr=plan["media"][media]; cardrects=list(plan["cards"].values())
    if not qa.contains([0,0,w,h],fr):raise Inconclusive("media frame outside viewport")
    full=any(qa.contains(qa.inset(c,21),fr) for c in cardrects)
    exposure=exposed_region(fr,cardrects)
    item={"out":str(out),"geometry":str(geom),"media":media,"width":w,"height":h,
          "full":full,"exposed":exposure,"source":row.get("source"),"components":row["components"],"path":row["path"]}
    jsonfile(out/"classification.json",item)
    return item

def xwindows(d):
    from Xlib import X
    atom=d.intern_atom("XdndAware")
    candidates=[];pending=[d.screen().root]
    while pending:
        parent=pending.pop()
        try:children=parent.query_tree().children
        except Exception:continue
        for win in children:
            pending.append(win)
            try:
                aware=win.get_full_property(atom,X.AnyPropertyType)
                if aware and len(aware.value) and int(aware.value[0])>=3:
                    geo=win.get_geometry()
                    pidprop=win.get_full_property(d.intern_atom("_NET_WM_PID"),X.AnyPropertyType)
                    pid=int(pidprop.value[0]) if pidprop and len(pidprop.value) else None
                    candidates.append((win.id,geo.width,geo.height,pid,str(win.get_wm_name() or "")))
            except Exception:continue
    return candidates

def card_picture_match(directory,geom,reference):
    plan=json.loads(geom.read_text())
    tests=[]
    with Image.open(reference) as expected:
        ref=expected.convert("RGB")
        actual=[]
        for i in range(2):
            with Image.open(directory/f"held-{i}.png") as im:
                shot=im.convert("RGB")
                if shot.size!=ref.size:raise Inconclusive("live screenshot size differs from full-app reference")
                actual.append(shot)
        # Compare inner patches well away from text/rounded corners. Require the exact
        # declared flat color in the reference and tolerance <= 3 RGB in two live samples.
        for key,box in plan["cards"].items():
            style=plan["card_styles"][key];bg=style["background"]
            want=tuple(int(bg[i:i+2],16) for i in (1,3,5))
            x,y,w,h=box
            places=[(int(x+24),int(y+24)),(int(x+w-24),int(y+24)),
                    (int(x+24),int(y+h-24)),(int(x+w-24),int(y+h-24))]
            checked=0;ok=0
            def close(px):return max(abs(a-b) for a,b in zip(px,want))<=3
            for point in places:
                if close(ref.getpixel(point)):
                    checked+=1
                    if all(close(im.getpixel(point)) for im in actual):ok+=1
            tests.append({"card":key,"tested_points":checked,"matching_live_points":ok,"declared_rgb":want})
    return {"tests":tests,"supports":all(t["matching_live_points"]>=2 and t["tested_points"]>=2 for t in tests)}

def live(args,sample,work,item,marked):
    from Xlib import display
    out=Path(item["out"])/("live-marked" if marked else "live-unmarked")
    out.mkdir(exist_ok=True)
    d=display.Display()
    existing={x[0] for x in xwindows(d)}
    log=out/"app.log"
    with log.open("w") as f:
        p=subprocess.Popen([str(x) for x in app_args(args,sample,work,item["width"],item["height"])],
                           stdout=f,stderr=subprocess.STDOUT,env=env_for(marked),start_new_session=True)
        try:
            deadline=time.monotonic()+args.launch_timeout; selected=None
            while time.monotonic()<deadline:
                if p.poll() is not None:raise Inconclusive(f"native app exited {p.returncode}")
                seeded="switched to the offline account" in log.read_text(errors="replace")
                found=[x for x in xwindows(d) if x[0] not in existing and x[1:3]==(item["width"],item["height"]) and
                       (x[3]==p.pid or (x[3] is None and "telegram" in x[4].lower()))]
                if len(found)>1:raise Inconclusive("ambiguous newly created XDND windows")
                if seeded and found:selected=found[0];break
                time.sleep(.25)
            if selected is None:raise Inconclusive("did not find uniquely identified sample-account XDND client")
            time.sleep(3)
            jsonfile(out/"window.json",{"window":selected,"pid":p.pid,"existing_before":list(existing)})
            phases=out/"phases.jsonl";shots=out/"shots"
            qa_call(["drag","--window",hex(selected[0]),"--file",sample/"animation.mp4","--geometry",item["geometry"],
                     "--seconds","6","--shots",shots],phases,timeout=70)
            if marked:
                qa_call(["analyze","--geometry",item["geometry"],"--phases",phases,"--damage",log],out/"analysis.json")
                return json.loads((out/"analysis.json").read_text())
            else:
                # Cover is established in the actual native unmarked screenshots,
                # not just the headless supplemental geometry capture.
                cards=card_picture_match(shots,Path(item["geometry"]),Path(item["out"])/"held.png")
                jsonfile(out/"card-picture-check.json",cards)
                if not cards["supports"]:raise Inconclusive("native held screenshots do not prove expected actual card color/geometry")
                cmd=["pixels","--geometry",item["geometry"],"--shots",shots,"--media",item["media"]]
                if not item["full"]:cmd.extend(["--exposed",*item["exposed"]])
                qa_call(cmd,out/"pixels.json")
                evidence=json.loads((out/"pixels.json").read_text())
                if not evidence["supports_hypothesis"]:raise Inconclusive("native media crop hashes lack required motion/occlusion control")
                return evidence
        finally:
            d.close()
            if p.poll() is None:
                os.killpg(p.pid,signal.SIGTERM)
                try:p.wait(6)
                except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait()

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--app",type=Path,required=True);p.add_argument("--repo",type=Path,required=True);p.add_argument("--out",type=Path,required=True)
    p.add_argument("--width",type=int,default=1100);p.add_argument("--heights",type=int,nargs="+",default=[800,720,640,600,550,900,1000])
    p.add_argument("--capture-timeout",type=int,default=90);p.add_argument("--launch-timeout",type=int,default=45)
    p.add_argument("--drive-report",type=Path,help="Existing official screen-driver output; paired with explicit --drive-exit")
    p.add_argument("--drive-exit",type=int)
    args=p.parse_args()
    args.app=args.app.resolve(strict=True);args.repo=args.repo.resolve(strict=True);args.out=args.out.resolve()
    args.out.mkdir(parents=True,exist_ok=True)
    report={"status":"INCONCLUSIVE","cases":[],"claims_or_PRs_opened":False,"limits":"Release before/after speedup not established. No Mac/Windows results."}
    rc=3
    try:
        # Official mandatory driver before screenshots. Preserve exact result and do not claim if failed.
        if args.drive_report:
            if args.drive_exit is None:raise Inconclusive("existing official drive file requires the real exit status")
            report["driver_exit"]=args.drive_exit
            (args.out/"official-drive.log").write_bytes(args.drive_report.read_bytes())
        else:
            report["driver_exit"]=call([args.repo/"tools/loom/loom","drive","chat.screen","--json"],
                    args.out/"official-drive.log",cwd=args.repo,timeout=150,check=False)
        if report["driver_exit"]!=0:raise Inconclusive("official screen driver failed")
        with tempfile.TemporaryDirectory(prefix="telegram-6468-native-") as tmp:
            work=Path(tmp);sample=work/"sample"
            qa_call(["fixtures",sample],args.out/"fixtures.json",timeout=60)
            full=[];partial=[]
            for h in args.heights:
                case=args.out/f"{args.width}x{h}"
                case.mkdir(exist_ok=True)
                try:
                    item=capture(args,sample,work/f"c{h}",case,args.width,h)
                    report["cases"].append(item)
                    if item["full"]: full.append(item)
                    elif item["exposed"]:partial.append(item)
                except (Inconclusive,ValueError,KeyError,OSError) as exc:
                    report["cases"].append({"height":h,"error":str(exc),"raw_evidence":str(case)})
                if full and partial:break
            if not full or not partial:raise Inconclusive("no uniquely verified full plus exposed geometry; keep raw evidence, do not claim")
            full_item,part_item=full[0],partial[0]
            report["full_case"]=full_item;report["exposed_case"]=part_item
            report["full_visual"]=live(args,sample,work/"full-visual",full_item,False)
            report["exposed_visual"]=live(args,sample,work/"exposed-visual",part_item,False)
            report["full_damage"]=live(args,sample,work/"full-damage",full_item,True)
            report["exposed_damage"]=live(args,sample,work/"exposed-damage",part_item,True)
            # Conservative: localized marks entirely contained in the sticker's previously
            # confirmed fully-covered viewport. Whole-window marks never pass this threshold.
            m=report["full_damage"]["measurements"]; key=full_item["media"]
            if m["held"]["media_mark_near_and_inside_card_frames"][key]<3:
                raise Inconclusive("less than three localized redrawn frames inside the opaque card inset and within sticker + 3px diagnostic mark margin; no bug reproduced")
            report["status"]="REPRODUCTION_CANDIDATE"
            report["note"]="Real XDND hover/leave, unmarked visible animation outside cover, full-covered crop stable, exposed crop moves, at least three partial marks near covered sticker and inside opaque card inset. Manual raw-evidence review and Release verification still required before claim or PR."
            rc=0
    except Exception as exc:
        report["error"]=f"{type(exc).__name__}: {exc}"
    finally:
        jsonfile(args.out/"report.json",report)
        print(json.dumps({"status":report["status"],"error":report.get("error"),"report":str(args.out/"report.json")}),flush=True)
    sys.exit(rc)
if __name__=="__main__":main()

