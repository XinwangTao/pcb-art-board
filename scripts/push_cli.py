#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 make_geometry.py 的 polys.json 通过嘉立创 EDA 官方 CLI 写进板子。

不依赖任何 EDA 扩展、不开 HTTP 桥，直接调用 lceda-pro.exe 的 invoke。

用法：
  python push_cli.py --json out/polys.json
  python push_cli.py --json out/polys.json --both          # 正反六层
  python push_cli.py --json out/polys.json --new-project "艺术板"
  python push_cli.py --json out/polys.json --snap out/eda_snap.png
  python push_cli.py --json out/polys.json --keep          # 不清空旧图元

前置：
  1. 嘉立创 EDA 专业版已打开，且有一个**可见**的窗口（不要用 --headless 启动）
  2. CLI 可用：lceda-pro.exe session list 能列出 alive 的会话
"""
import argparse
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile

MIL = 1 / 0.0254
PAD_MM = 2.0

# 正/背面层号
L = {
    "cu_top": 1, "cu_bot": 2,
    "silk_top": 3, "silk_bot": 4,
    "mask_top": 5, "mask_bot": 6,
    "board": 11,
}

EXE_CANDIDATES = [
    os.environ.get("LCEDA_PRO_EXE", ""),
    r"C:\Users\%s\AppData\Local\Programs\lceda-pro\lceda-pro.exe" % os.environ.get("USERNAME", ""),
    r"C:\Program Files\lceda-pro\lceda-pro.exe",
    r"C:\Program Files (x86)\lceda-pro\lceda-pro.exe",
]


def log(*a):
    print(*a, flush=True)


def find_exe(override):
    if override:
        if not os.path.isfile(override):
            raise SystemExit("找不到可执行文件: %s" % override)
        return override
    for c in EXE_CANDIDATES:
        if c and os.path.isfile(c):
            return c
    w = shutil.which("lceda-pro")
    if w:
        return w
    raise SystemExit(
        "找不到 lceda-pro.exe。请用 --exe 指定，或设置环境变量 LCEDA_PRO_EXE。\n"
        "默认查找位置：%LOCALAPPDATA%\\Programs\\lceda-pro\\lceda-pro.exe"
    )


def run(exe, args, timeout):
    p = subprocess.run([exe] + args, capture_output=True, timeout=timeout)
    out = p.stdout.decode("utf-8", "replace")
    err = p.stderr.decode("utf-8", "replace")
    return out, err, p.returncode


def parse_json(s):
    s = (s or "").strip()
    if not s:
        return None
    try:
        return json.loads(s)
    except Exception:
        pass
    i = s.find("{")
    while i != -1:
        try:
            return json.loads(s[i:])
        except Exception:
            i = s.find("{", i + 1)
    return None


def invoke(exe, session, code, timeout):
    fd, path = tempfile.mkstemp(suffix=".js", prefix="eda_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(code)
        out, err, rc = run(exe, ["invoke", "--session", session,
                                "--code-file", path, "--timeout", str(timeout * 1000)],
                           timeout + 30)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    d = parse_json(out)
    if not d:
        raise RuntimeError("CLI 没有返回可解析的 JSON。\nstdout: %s\nstderr: %s"
                           % (out[:400], err[:400]))
    if not d.get("ok"):
        raise RuntimeError("invoke 失败: %s" % json.dumps(d.get("error"), ensure_ascii=False)[:400])
    return d.get("value")


def auto_open(exe, timeout):
    """lceda-pro open：拉起一个可见编辑器窗口并返回 session id。"""
    out, err, rc = run(exe, ["open"], timeout)
    d = parse_json(out)
    if d and d.get("ok") and isinstance(d.get("value"), dict):
        sid = d["value"].get("sessionId")
        if sid:
            log("  自动拉起 EDA 窗口（lceda-pro open）: %s" % sid)
            return sid
    return None


def pick_session(exe, want, auto=True):
    out, err, rc = run(exe, ["session", "list"], 30)
    d = parse_json(out)
    if not d or not d.get("ok"):
        raise SystemExit("session list 失败: %s" % (out[:300] or err[:300]))
    alive = [s for s in d["value"] if s.get("status") == "alive"]
    visible = [s for s in alive if not s.get("headless")]
    if not alive and auto:
        import time
        sid = auto_open(exe, 90)
        if sid:
            for _ in range(10):
                time.sleep(1)
                out2, _, _ = run(exe, ["session", "list"], 30)
                d2 = parse_json(out2)
                if d2 and d2.get("ok"):
                    hit = [s for s in d2["value"]
                           if s.get("sessionId") == sid and s.get("status") == "alive"]
                    if hit:
                        log("  会话: %s  (%s)" % (sid, hit[0].get("title") or "无标题"))
                        return sid
        raise SystemExit("自动拉起失败，也没有存活会话。请手动打开嘉立创 EDA 专业版。")
    if not alive:
        raise SystemExit(
            "没有任何存活的 EDA 会话。请先手动打开嘉立创 EDA 专业版（不要用 --headless）。")
    if want:
        hit = [s for s in alive if s["sessionId"] == want]
        if not hit:
            raise SystemExit("指定的会话 %s 不在存活列表里" % want)
        cand = hit[0]
    elif visible:
        cand = [s for s in visible if s.get("origin") == "user"][0] if any(
            s.get("origin") == "user" for s in visible) else visible[0]
    else:
        raise SystemExit(
            "只找到 headless 会话，没有可见窗口。\n"
            "已知坑：headless 会话里 pcb_* 写图元会失败，必须用用户可见的那个窗口。\n"
            "会话列表：%s" % json.dumps(alive, ensure_ascii=False)[:400])
    log("  会话: %s  (%s)" % (cand["sessionId"], cand.get("title") or "无标题"))
    return cand["sessionId"]


def flat(pts):
    """[[x,y],...] (mil) -> [x0,y0,'L',x1,y1,...] 并闭合。"""
    f = [round(pts[0][0], 3), round(pts[0][1], 3), "L"]
    for x, y in pts[1:]:
        f += [round(x, 3), round(y, 3)]
    f += [round(pts[0][0], 3), round(pts[0][1], 3)]
    return f


def to_mil(D, both):
    """mm(中心原点) -> mil(左下角留 PAD)。返回 (board_pts, tasks)。"""
    b = D["board"][0]
    xs = [p[0] for p in b]
    ys = [p[1] for p in b]
    minx, miny = min(xs), min(ys)

    def cv(poly):
        return [((x - minx + PAD_MM) * MIL, (y - miny + PAD_MM) * MIL) for x, y in poly]

    board = cv(b)
    tasks = []
    for poly in D.get("copper", []):
        tasks.append((L["cu_top"], cv(poly)))
    for poly in D.get("white", []):
        tasks.append((L["silk_top"], cv(poly)))
    for poly in D.get("gold", []):
        tasks.append((L["mask_top"], cv(poly)))
    if both:
        cb = D.get("copper_b") or D.get("copper")
        wb = D.get("white_b") or D.get("white")
        gb = D.get("gold_b") or D.get("gold")
        for poly in cb:
            tasks.append((L["cu_bot"], cv(poly)))
        for poly in wb:
            tasks.append((L["silk_bot"], cv(poly)))
        for poly in gb:
            tasks.append((L["mask_bot"], cv(poly)))
    return board, tasks, (max(xs) - minx, max(ys) - miny)


def merge_tasks(tasks, merge):
    """同层多边形每 merge 个拼成一个 ComplexPolygon（多环数组）。

    背景：EDA 客户端累计 240~320 个图元就会崩，密集板 500+ 独立 Fill 必炸。
    合并后一个 Fill 图元内多环用 evenodd 填充，外环+孔正确挖空。
    merge<=1 时不合并（旧行为）。返回 [(layer, [ring_flat, ...]), ...]。
    """
    if merge <= 1:
        return [(l, [flat(p)]) for l, p in tasks]
    by_layer, order = {}, []
    for l, p in tasks:
        if l not in by_layer:
            by_layer[l] = []
            order.append(l)
        by_layer[l].append(p)
    out = []
    for l in order:
        polys = by_layer[l]
        for i in range(0, len(polys), merge):
            out.append((l, [flat(p) for p in polys[i:i + merge]]))
    return out


def chunk_by_bytes(tasks, chunk, max_bytes):
    """按「个数」+「序列化字节数」双约束分批。

    官方 CLI 单次 invoke 代码上限 1MB（CODE_TOO_LARGE），只按个数分批会超。
    默认每批 ≤900KB 且 ≤chunk 个图元。
    """
    batches, cur, cur_bytes = [], [], 0
    for t in tasks:
        b = len(json.dumps({"l": t[0], "rings": t[1]}).encode("utf-8"))
        if cur and (len(cur) >= chunk or cur_bytes + b > max_bytes):
            batches.append(cur)
            cur, cur_bytes = [], 0
        cur.append(t)
        cur_bytes += b
    if cur:
        batches.append(cur)
    return batches


JS_BOARD = """
const g = %s;
const p = eda.pcb_MathPolygon.createPolygon(g);
if (!p) return {ok:false, why:'createPolygon 返回 undefined'};
const r = await eda.pcb_PrimitivePolyline.create('', 11, p, 1, false);
let id = null; try { id = r.getState_PrimitiveId(); } catch (e) {}
return {ok: !!r, id: id};
"""

JS_BATCH = """
const list = %s;
let ok = 0; const bad = [];
for (const it of list) {
  try {
    const g = it.rings.length === 1 ? it.rings[0] : it.rings;
    const cp = eda.pcb_MathPolygon.createComplexPolygon(g);
    if (!cp) { bad.push(it.l + ':poly-null'); continue; }
    const f = await eda.pcb_PrimitiveFill.create(it.l, cp, '', 0, 0, false);
    if (f) ok++; else bad.push(it.l + ':fill-null');
  } catch (e) { bad.push(it.l + ':' + String(e).slice(0, 40)); }
}
return {ok: ok, n: list.length, bad: bad.slice(0, 6)};
"""

JS_CLEAR = """
const f = await eda.pcb_PrimitiveFill.getAll();
if (f.length) await eda.pcb_PrimitiveFill.delete(f.map(x => x.primitiveId));
const p = await eda.pcb_PrimitivePolyline.getAll();
if (p.length) await eda.pcb_PrimitivePolyline.delete(p.map(x => x.primitiveId));
return {cleared: f.length + p.length};
"""

JS_NEW_PROJECT = """
const uuid = await eda.dmt_Project.createProject(
  %s, undefined, undefined, undefined, %s, undefined, EDMT_ProjectFileFormat.EPRJ3);
if (!uuid) throw new Error('createProject 返回 undefined：第 1/5/7 参是否给全？');
await eda.dmt_Project.openProject(uuid);
for (let i = 0; i < 20; i++) { if (await eda.dmt_Project.waitForReady()) break; await new Promise(r => setTimeout(r, 800)); }
const sch = await eda.dmt_Schematic.createSchematic();
await eda.dmt_Schematic.createSchematicPage(sch);
const pcb = await eda.dmt_Pcb.createPcb();
await eda.dmt_Board.createBoard(sch, pcb);
await eda.dmt_Project.waitForReady();
return {projectUuid: uuid, pcbUuid: pcb};
"""

JS_OPEN_PCB = """
const tab = await eda.dmt_EditorControl.openDocument(%s);
if (tab) await eda.dmt_EditorControl.waitForDocumentReady(tab);
const i = await eda.dmt_Pcb.getCurrentPcbInfo();
return {tab: tab, name: i && i.name};
"""

JS_REPORT = """
await eda.pcb_Document.save();
const f = await eda.pcb_PrimitiveFill.getAll();
const by = {};
for (const x of f) by[x.layer] = (by[x.layer] || 0) + 1;
let drc = null;
try {
  const d = await eda.pcb_Drc.check(true, true, true);
  drc = Array.isArray(d) ? d.reduce((s, b) => s + (b.count || 0), 0) : -1;
} catch (e) { drc = 'error'; }
const p = await eda.pcb_PrimitivePolyline.getAll();
return {fills: f.length, byLayer: by, polylines: p.length, drc: drc};
"""

JS_SNAP = """
try { await eda.pcb_Document.zoomToBoardOutline(); } catch (e) {}
await new Promise(r => setTimeout(r, 900));
const b = %s;
if (!b) return {b64: null, why: '截图返回空'};
const u = new Uint8Array(await b.arrayBuffer());
let s = '';
for (let i = 0; i < u.length; i += 0x8000) { s += String.fromCharCode.apply(null, u.subarray(i, i + 0x8000)); }
return {b64: btoa(s), size: u.length};
"""


def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--json", required=True, help="make_geometry.py 产出的 polys.json")
    p.add_argument("--exe", default=None, help="lceda-pro.exe 路径，默认自动探测")
    p.add_argument("--session", default=None, help="指定会话 id，默认选可见窗口")
    p.add_argument("--new-project", default=None, help="新建工程并画进去（给工程名）")
    p.add_argument("--both", dest="both", action="store_true",
                   help="正反六层（1/2/3/4/5/6）。这是默认值，显式写上也不会出错")
    p.add_argument("--single", dest="both", action="store_false",
                   help="只写顶层 1/3/5。仅当用户明确说'只要一面'时才用")
    p.set_defaults(both=True)
    p.add_argument("--keep", action="store_true", help="不清空旧图元")
    p.add_argument("--chunk", type=int, default=40, help="每批填充图元数上限，默认 40")
    p.add_argument("--merge", type=int, default=15,
                   help="同层每 N 个多边形合并成 1 个图元，避开 EDA 240~320 图元崩溃线；"
                        "1 或 0 表示不合并。默认 15")
    p.add_argument("--batch-bytes", type=int, default=900 * 1024,
                   help="每批 invoke 代码字节上限（官方 1MB 硬限），默认 921600")
    p.add_argument("--no-auto-open", action="store_true",
                   help="无存活会话时不自动拉起 EDA 窗口")
    p.add_argument("--snap", default=None, help="截图保存路径；不给则不截图")
    p.add_argument("--timeout", type=int, default=300, help="单条 invoke 超时秒数")
    return p.parse_args()


def main():
    a = parse_args()
    if sys.platform != "win32":
        raise SystemExit(
            "写板需要嘉立创 EDA 专业版的官方 CLI，目前只有 Windows 桌面客户端。\n"
            "macOS/Linux 可选路径：\n"
            "  ① 云 Windows / 远程 Windows 机器装嘉立创 EDA，把 polys.json 传过去跑本脚本；\n"
            "  ② 本地 Windows 虚拟机；\n"
            "  ③ 只跑到 polys.json + preview.png（本机纯 Python 可用），\n"
            "     几何导出 DXF/Gerber 后人工导入嘉立创网页版编辑器。\n"
            "详见 README「macOS / Linux 支持」。")
    if not os.path.isfile(a.json):
        raise SystemExit("读不到 %s" % a.json)
    D = json.load(open(a.json, encoding="utf-8"))
    if not D.get("board"):
        raise SystemExit("polys.json 里没有 board，重跑 make_geometry.py")

    exe = find_exe(a.exe)
    log("CLI:", exe)

    log("[1/6] 找会话")
    sid = pick_session(exe, a.session, auto=not a.no_auto_open)

    pcb = None
    if a.new_project:
        log("[2/6] 新建工程: %s" % a.new_project)
        r = invoke(exe, sid, JS_NEW_PROJECT % (json.dumps(a.new_project, ensure_ascii=False),
                                              json.dumps("艺术板 · CLI 直推", ensure_ascii=False)),
                   a.timeout)
        pcb = r["pcbUuid"]
        log("      projectUuid=%s  pcbUuid=%s" % (r["projectUuid"], pcb))
    else:
        log("[2/6] 用当前工程")

    log("[3/6] 激活 PCB 文档")
    if not pcb:
        r = invoke(exe, sid,
                   "const i=await eda.dmt_Pcb.getCurrentPcbInfo();"
                   "return {uuid: i && i.uuid, name: i && i.name};", a.timeout)
        if not r or not r.get("uuid"):
            raise SystemExit(
                "当前没有激活的 PCB 文档。\n"
                "两种办法：① 在 EDA 里手动打开一个 PCB；② 加 --new-project \"板子名\" 让脚本自己建。")
        pcb = r["uuid"]
        log("      当前: %s" % r.get("name"))
    info = invoke(exe, sid, JS_OPEN_PCB % json.dumps(pcb), a.timeout)
    tab = info.get("tab")
    log("      PCB: %s   tab: %s" % (info.get("name"), tab))

    if not a.keep:
        log("[4/6] 清空旧图元")
        r = invoke(exe, sid, JS_CLEAR, a.timeout)
        log("      清掉 %s 个" % r.get("cleared"))

    board, tasks_raw, (W, H) = to_mil(D, a.both)
    tasks = merge_tasks(tasks_raw, a.merge)
    log("[5/6] 写图元  板 %.1f x %.1f mm，原多边形 %d 个，合并后图元 %d 个%s"
        % (W, H, len(tasks_raw), len(tasks), "（双面）" if a.both else ""))

    r = invoke(exe, sid, JS_BOARD % json.dumps(flat(board)), a.timeout)
    if not r.get("ok"):
        raise SystemExit("板框写入失败: %s" % r)
    log("      板框 ok  折点 %d  id=%s" % (len(board), r.get("id")))

    batches = chunk_by_bytes(tasks, a.chunk, a.batch_bytes)
    done, fail, bad_all = 0, 0, []
    for bi, part in enumerate(batches):
        code = JS_BATCH % json.dumps([{"l": l, "rings": rings} for l, rings in part])
        r = invoke(exe, sid, code, a.timeout)
        done += r.get("ok", 0)
        fail += len(r.get("bad") or [])
        bad_all += (r.get("bad") or [])
        log("      批 %d/%d：+%d 图元" % (bi + 1, len(batches), len(part)))

    log("[6/6] 保存并校验")
    r = invoke(exe, sid, JS_REPORT, a.timeout)
    log("      填充 %s 个，按层 %s，折线 %s 条，DRC 问题 %s 条"
        % (r.get("fills"), json.dumps(r.get("byLayer"), ensure_ascii=False),
           r.get("polylines"), r.get("drc")))
    log("      本次写入成功 %d / %d" % (done, len(tasks)))
    if bad_all:
        log("      失败样本: %s" % bad_all[:6])

    if a.snap:
        path = os.path.abspath(a.snap)
        expr = ("await eda.dmt_EditorControl.getCurrentRenderedAreaImage(%s)" % json.dumps(tab)
                if tab else "await eda.dmt_EditorControl.getCurrentRenderedAreaImage()")
        try:
            r = invoke(exe, sid, JS_SNAP % expr, a.timeout)
            b64 = r.get("b64") if isinstance(r, dict) else None
            if b64:
                with open(path, "wb") as fh:
                    fh.write(base64.b64decode(b64))
                log("      截图: %s  (%d KB)" % (path, os.path.getsize(path) // 1024))
            else:
                log("      截图未拿到: %s" % (r.get("why") if isinstance(r, dict) else r))
        except Exception as e:
            log("      截图失败（不影响画板）: %s" % str(e)[:120])

    ok = (done == len(tasks))
    log("\n结果: %s" % ("全部写入成功" if ok else "有 %d 个图元没写进去" % fail))
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
