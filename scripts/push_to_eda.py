# -*- coding: utf-8 -*-
"""把 make_geometry.py 产出的 polys.json 写进嘉立创 EDA（走 Run API Gateway 本地桥）。

前置：EDA 开着、目标 PCB 打开、bridge-server 在跑（见 SKILL.md §3）。

用法：
  python push_to_eda.py --json out/polys.json
  python push_to_eda.py --json out/polys.json --snap         # 写完截一张画布图
  python push_to_eda.py --json out/polys.json --keep         # 不清空，追加
"""
import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.request

MIL = 1 / 0.0254
LAYER_COPPER, LAYER_SILK, LAYER_MASK, LAYER_BOARD = 1, 3, 5, 11
BATCH = 16


def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--json", required=True)
    p.add_argument("--bridge", default="auto",
                   help="桥地址；默认 auto 会在 127.0.0.1:49620-49629 自动探测")
    p.add_argument("--keep", action="store_true", help="不清空现有图元")
    p.add_argument("--snap", action="store_true", help="写完后截图到 JSON 同目录")
    p.add_argument("--timeout", type=int, default=600)
    return p.parse_args()


def make_post(bridge, timeout):
    url = bridge.rstrip("/") + "/execute"

    def post(code):
        rq = urllib.request.Request(url, data=json.dumps({"code": code}).encode("utf-8"),
                                    headers={"Content-Type": "application/json"})
        try:
            return json.loads(urllib.request.urlopen(rq, timeout=timeout).read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return {"success": False, "error": e.read().decode("utf-8")[:200]}
        except Exception as e:  # noqa: BLE001
            return {"success": False, "error": str(e)}

    return post


def src(mm):
    """mm 点列 -> EDA 扁平多边形数组（只有第一组带 'L'）"""
    arr = []
    for x, y in mm:
        arr += [round(float(x) * MIL, 3), round(float(y) * MIL, 3)]
    return [arr[0], arr[1], "L"] + arr[2:] + [arr[0], arr[1]]


def find_bridge(pref):
    """桥端口在 49620-49629 之间自动漂移，这里逐个探活。"""
    if pref and pref != "auto":
        try:
            r = urllib.request.urlopen(pref.rstrip("/") + "/health", timeout=3).read().decode()
            return pref.rstrip("/"), r
        except Exception:
            return None, None
    for port in range(49620, 49630):
        u = "http://127.0.0.1:%d" % port
        try:
            r = urllib.request.urlopen(u + "/health", timeout=1.5).read().decode()
            if '"edaConnected"' in r:
                return u, r
        except Exception:
            continue
    return None, None


def main():
    a = parse_args()
    D = json.load(open(a.json, encoding="utf-8"))

    print("探测桥...")
    bridge, health = find_bridge(a.bridge)
    if not bridge:
        print("  ✗ 49620-49629 上没有桥。先启动：")
        print("    cd <easyeda-bridge 目录>")
        print("    npm install")
        print("    node scripts/bridge-server.mjs")
        return 1
    print("  ", bridge, health[:120])
    post = make_post(bridge, a.timeout)

    info = post("const i=await eda.dmt_Pcb.getCurrentPcbInfo();return {name:i&&i.name};").get("result")
    if not info or not info.get("name"):
        print("✗ 当前没有激活的 PCB 文档，先在 EDA 里打开目标 PCB")
        return 1
    print("  目标 PCB:", info["name"])

    if not a.keep:
        r = post("const f=await eda.pcb_PrimitiveFill.getAll();"
                 "if(f.length) await eda.pcb_PrimitiveFill.delete(f.map(x=>x.primitiveId));"
                 "const p=await eda.pcb_PrimitivePolyline.getAll();"
                 "if(p.length) await eda.pcb_PrimitivePolyline.delete(p.map(x=>x.primitiveId));"
                 "return {f:(await eda.pcb_PrimitiveFill.getAll()).length};").get("result")
        print("  清空:", r)

    if D.get("board"):
        code = ("const g=%s;const p=eda.pcb_MathPolygon.createPolygon(g);"
                "const r=await eda.pcb_PrimitivePolyline.create('',11,p,3.937,false);return {ok:!!r};"
                % json.dumps(src(D["board"][0])))
        print("  板框:", post(code).get("result"))

    tasks = ([(LAYER_COPPER, src(p)) for p in D.get("copper", [])] +
             [(LAYER_SILK, src(p)) for p in D.get("white", [])] +
             [(LAYER_MASK, src(p)) for p in D.get("gold", [])])
    ok, errs = 0, []
    for s0 in range(0, len(tasks), BATCH):
        items = ",\n".join("{layer:%d,g:%s}" % (l, g) for l, g in tasks[s0:s0 + BATCH])
        code = ("const out={ok:0,fail:0,errs:[]};\nconst list=[" + items + "];\n"
                "for (const it of list) { try {\n"
                "  const cp=eda.pcb_MathPolygon.createComplexPolygon(it.g);\n"
                "  const f=await eda.pcb_PrimitiveFill.create(it.layer,cp,'',0,0,false);\n"
                "  f?out.ok++:(out.fail++,out.errs.push('null'));\n"
                " } catch(e){ out.fail++; out.errs.push(String(e).slice(0,60)); } }\nreturn out;")
        r = post(code).get("result") or {}
        ok += r.get("ok", 0)
        errs += r.get("errs", [])
        print("    进度 %d/%d" % (min(s0 + BATCH, len(tasks)), len(tasks)), end="\r")
    print("\n  填充成功 %d / %d" % (ok, len(tasks)))
    for m in errs[:5]:
        print("    fail:", m)

    r = post("const f=await eda.pcb_PrimitiveFill.getAll();const by={};"
             "for(const x of f) by[x.layer]=(by[x.layer]||0)+1;"
             "const d=await eda.pcb_Drc.check(true,true,true);"
             "const c=Array.isArray(d)?d.reduce((s,b)=>s+(b.count||0),0):-1;"
             "return {fills:f.length,by:JSON.stringify(by),drc:c};").get("result") or {}
    print("  最终:", r)

    if a.snap:
        CODE = ("const b=await eda.dmt_EditorControl.getCurrentRenderedAreaImage();"
                "const u=new Uint8Array(await b.arrayBuffer());let s='';"
                "for(let i=0;i<u.length;i+=0x8000){s+=String.fromCharCode.apply(null,u.subarray(i,i+0x8000));}"
                "return {b64:btoa(s)};")
        res = post(CODE).get("result") or {}
        if res.get("b64"):
            out = os.path.join(os.path.dirname(os.path.abspath(a.json)), "eda_snap.png")
            open(out, "wb").write(base64.b64decode(res["b64"]))
            print("  截图:", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
