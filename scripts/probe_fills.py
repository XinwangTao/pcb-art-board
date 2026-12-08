#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""复核 EDA 板上已有的填充图元：层内数量、环数、可读面积，并与 polys.json 对账。

用途：push_cli.py 写完板之后的第 4 道自检（SKILL.md §0.5 自检顺序第 4 条）。
**只读不写**，不会改动板子。

用法：
  python probe_fills.py                          # 统计层内数量与可读面积
  python probe_fills.py --json out/polys.json    # 与写板时的几何对账（推荐）
  python probe_fills.py --json out/polys.json --both   # 双面工程，按六层对账
  python probe_fills.py --no-geometry            # 只数图元，不取几何（快，数据量大时用）
  python probe_fills.py --session <id>           # 指定会话，默认选可见窗口

判据（与 SKILL.md §0.5 一致）：
  单面：有填充的层只应是 {1,3,5}；双面：{1,2,3,4,5,6}
  数量：某层填充数 == ceil(该层多边形数 / merge)，与 polys.json 比对
  面积：该层填充未合并时，可读面积应与 polys.json 面积差 < 5%

⚠️ 实测限制（2026-12-08，4.1.126）：
  `getState_ComplexPolygon().getSource()` 只返回复杂多边形的**第一个环**；
  `discretize()` 报 Not implemented，`pcb_MathPolygon.splitPolygon()` 返回空数组。
  因此**合并写入（merge>1）的填充，读回面积只有首环**，会明显偏小。
  这不代表写坏了——脚本会自动识别"该层填充数 < 多边形数"，标注为合并填充、
  面积不可直接对账，只对数量与层分布下判据，不会误报失败。
"""
import argparse
import json
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import push_cli as pc  # 复用 find_exe / pick_session / invoke

MM2_PER_MIL2 = 0.0254 * 0.0254

LAYER_NAME = {
    1: "顶层铜", 2: "底层铜",
    3: "顶层丝印", 4: "底层丝印",
    5: "顶层阻焊开窗", 6: "底层阻焊开窗",
    11: "板框",
}

JS_COUNT = """
const f = await eda.pcb_PrimitiveFill.getAll();
const by = {};
for (const x of f) by[x.layer] = (by[x.layer] || 0) + 1;
return {fills: f.length, byLayer: by};
"""

JS_DUMP = """
const f = await eda.pcb_PrimitiveFill.getAll();
const out = [];
for (const x of f) {
  let rings = [];
  try {
    const cp = x.getState_ComplexPolygon();
    const s = cp ? cp.getSource() : null;
    if (s) rings = Array.isArray(s[0]) ? s : [s];
  } catch (e) { rings = []; }
  out.push({l: x.layer, id: x.primitiveId, rings: rings});
}
return out;
"""


def shoelace(pts):
    """多边形面积（单位²），取绝对值。"""
    if len(pts) < 3:
        return 0.0
    s = 0.0
    for i, (x1, y1) in enumerate(pts):
        x2, y2 = pts[(i + 1) % len(pts)]
        s += x1 * y2 - x2 * y1
    return abs(s) / 2.0


def _rot(pts, deg, ox, oy):
    r = math.radians(deg)
    c, sn = math.cos(r), math.sin(r)
    return [(ox + px * c - py * sn, oy + px * sn + py * c) for px, py in pts]


def _cubic(p0, p1, p2, p3, t):
    u = 1 - t
    return (u * u * u * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t * t * t * p3[0],
            u * u * u * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t * t * t * p3[1])


def _arc_points(p0, p1, angle_deg, steps=12):
    """用弦 + 圆心角推圆心，再采样圆弧；推不出来就退化成弦。"""
    ax, ay = p0
    bx, by = p1
    chord = math.hypot(bx - ax, by - ay)
    ang = math.radians(abs(angle_deg)) if angle_deg else 0.0
    if chord < 1e-9 or ang < 1e-6 or abs(math.sin(ang / 2)) < 1e-9:
        return [p1]
    r = chord / (2 * math.sin(ang / 2))
    # 圆心在弦中点法线方向上，偏移量 h
    h = math.sqrt(max(r * r - (chord / 2) ** 2, 0.0))
    mx, my = (ax + bx) / 2.0, (ay + by) / 2.0
    nx, ny = -(by - ay) / chord, (bx - ax) / chord
    sign = 1 if (angle_deg or 0) > 0 else -1
    cx, cy = mx + sign * h * nx, my + sign * h * ny
    a0 = math.atan2(ay - cy, ax - cx)
    a1 = math.atan2(by - cy, bx - cx)
    sweep = math.radians(abs(angle_deg))
    # 按角度方向取样
    d = 1 if (angle_deg or 0) > 0 else -1
    a1 = a0 + d * sweep
    return [(cx + r * math.cos(a0 + d * sweep * k / steps),
             cy + r * math.sin(a0 + d * sweep * k / steps)) for k in range(1, steps + 1)]


def ring_points(src):
    """TPCB_PolygonSourceArray -> [(x, y), ...]（原始单位，通常是 mil）。

    支持 L / C（三阶贝塞尔，8 段采样）/ R（矩形，含旋转，圆角忽略）/ CIRCLE，
    以及 ARC / CARC（圆弧，12 段采样）；解析失败不抛错，返回已解析到的点。
    """
    if not src:
        return []
    if isinstance(src[0], str):
        m = src[0]
        if m == "CIRCLE" and len(src) >= 4:
            cx, cy, r = float(src[1]), float(src[2]), float(src[3])
            return [(cx + r * math.cos(2 * math.pi * k / 72),
                     cy + r * math.sin(2 * math.pi * k / 72)) for k in range(72)]
        if m == "R" and len(src) >= 5:
            x, y, w, h = (float(v) for v in src[1:5])
            rot = float(src[5]) if len(src) > 5 else 0.0
            pts = [(0.0, 0.0), (w, 0.0), (w, h), (0.0, h)]
            pts = _rot(pts, rot, 0.0, 0.0)
            return [(px + x, py + y) for px, py in pts]
        return []

    pts = [(float(src[0]), float(src[1]))]
    i, mode = 2, None
    n = len(src)
    while i < n:
        t = src[i]
        if isinstance(t, str):
            mode = t
            i += 1
            continue
        try:
            if mode in (None, "L"):
                pts.append((float(src[i]), float(src[i + 1])))
                i += 2
            elif mode == "C":
                if i + 5 >= n:
                    break
                p1 = (float(src[i]), float(src[i + 1]))
                p2 = (float(src[i + 2]), float(src[i + 3]))
                p3 = (float(src[i + 4]), float(src[i + 5]))
                p0 = pts[-1]
                for k in range(1, 9):
                    pts.append(_cubic(p0, p1, p2, p3, k / 8.0))
                i += 6
            elif mode in ("ARC", "CARC"):
                if i + 2 >= n:
                    break
                ang = float(src[i])
                endp = (float(src[i + 1]), float(src[i + 2]))
                pts.extend(_arc_points(pts[-1], endp, ang))
                i += 3
            else:
                i += 2
        except (ValueError, IndexError):
            break
    return pts


def expected_from_json(path, both):
    """polys.json -> {layer: (多边形数, 面积 mm2)}，口径与 push_cli.to_mil 一致。"""
    with open(path, "r", encoding="utf-8") as fh:
        d = json.load(fh)
    _, tasks, _ = pc.to_mil(d, both)
    exp = {}
    for layer, poly in tasks:
        # to_mil 出来的是 mil 坐标，鞋带得到 mil²，换算成 mm²
        a = shoelace([(float(x), float(y)) for x, y in poly]) * MM2_PER_MIL2
        cnt, area = exp.get(layer, (0, 0.0))
        exp[layer] = (cnt + 1, area + a)
    return exp


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--exe", default=None, help="lceda-pro.exe 路径，默认自动探测")
    ap.add_argument("--session", default=None, help="指定会话 id，默认选可见窗口")
    ap.add_argument("--json", default=None, help="make_geometry.py 产出的 polys.json，用于对账")
    ap.add_argument("--both", dest="both", action="store_true",
                    help="双面工程，按六层 1..6 对账。这是默认值")
    ap.add_argument("--single", dest="both", action="store_false",
                    help="单面工程，只按 1/3/5 对账")
    ap.set_defaults(both=True)
    ap.add_argument("--no-geometry", action="store_true", help="只数填充图元，不取多边形几何")
    ap.add_argument("--merge", type=int, default=15, help="push_cli 用的合并值，默认 15")
    ap.add_argument("--tol", type=float, default=5.0, help="面积容差百分比，默认 5")
    ap.add_argument("--timeout", type=int, default=300, help="单条 invoke 超时秒数")
    a = ap.parse_args()

    exe = pc.find_exe(a.exe)
    pc.log("CLI: %s" % exe)
    sid = pc.pick_session(exe, a.session, auto=True)

    if a.no_geometry:
        r = pc.invoke(exe, sid, JS_COUNT, a.timeout)
        fills = r.get("fills", 0)
        by_layer = {int(k): v for k, v in (r.get("byLayer") or {}).items()}
        geo = {}
        pc.log("\n填充图元 %d 个" % fills)
        pc.log("按层数量: %s" % json.dumps({str(k): v for k, v in sorted(by_layer.items())},
                                          ensure_ascii=False))
    else:
        raw = pc.invoke(exe, sid, JS_DUMP, a.timeout) or []
        by_layer, geo = {}, {}
        for item in raw:
            layer = int(item.get("l"))
            by_layer[layer] = by_layer.get(layer, 0) + 1
            rings = []
            for src in item.get("rings") or []:
                pts = ring_points(src)
                if pts:
                    rings.append((len(pts), shoelace(pts) * MM2_PER_MIL2))
            geo[layer] = geo.get(layer, []) + rings
        fills = len(raw)
        pc.log("\n填充图元 %d 个" % fills)
        pc.log("按层数量: %s" % json.dumps({str(k): v for k, v in sorted(by_layer.items())},
                                          ensure_ascii=False))
        area_by_layer = {l: sum(x[1] for x in rings) for l, rings in geo.items()}
        pc.log("按层可读面积(mm²): %s"
               % json.dumps({str(k): round(v, 1) for k, v in sorted(area_by_layer.items())},
                            ensure_ascii=False))
        for layer, rings in sorted(geo.items()):
            pc.log("  层 %s(%s) 环: %s"
                   % (layer, LAYER_NAME.get(layer, "?"),
                      ", ".join("%d点/%.1fmm²" % (n, ar) for n, ar in rings)))

    # ---- 判据 1：该出现的层
    want = {1, 2, 3, 4, 5, 6} if a.both else {1, 3, 5}
    extra = sorted(set(by_layer) - want)
    missing = sorted(want - set(by_layer))
    ok_layer = not extra and not missing
    pc.log("\n判据1 层分布（%s）: %s" % ("双面 {1..6}" if a.both else "单面 {1,3,5}",
                                     "通过" if ok_layer else "不通过"))
    if extra:
        pc.log("  多出层: %s" % extra)
    if missing:
        pc.log("  缺少层: %s" % missing)

    # ---- 判据 2/3：与 polys.json 对账
    ok_area_global = True
    if a.json:
        exp = expected_from_json(a.json, a.both)
        pc.log("\n对账 %s:" % os.path.basename(a.json))
        pc.log("  层    期望多边形  实测填充  期望面积  可读面积  偏差     说明")
        for layer in sorted(set(exp) | set(by_layer)):
            n_exp, a_exp = exp.get(layer, (0, 0.0))
            n_got = by_layer.get(layer, 0)
            a_got = area_by_layer.get(layer, 0.0) if not a.no_geometry else float("nan")
            merged = n_exp > n_got > 0
            dev = float("nan") if a.no_geometry or a_exp <= 0 else (a_got - a_exp) / a_exp * 100.0
            note = ""
            if n_exp == 0 and n_got > 0:
                note = "板上多出该层，不在 polys.json"
                ok_area_global = False
            elif n_got == 0 and n_exp > 0:
                note = "该层没写进去"
                ok_area_global = False
            elif merged:
                note = "合并填充（%d 环并成 %d 个），读取只返回首环，面积不可直接对账" % (n_exp, n_got)
            elif not a.no_geometry and abs(dev) > a.tol:
                note = "面积偏差超过 %.0f%%" % a.tol
                ok_area_global = False
            pc.log("  %-4d  %-10d  %-8d  %-9.1f  %-9s  %-8s  %s"
                   % (layer, n_exp, n_got, a_exp,
                      "—" if a.no_geometry else "%.1f" % a_got,
                      "—" if a.no_geometry or dev != dev else "%+.1f%%" % dev,
                      note))

        # 数量判据：非合并层应完全一致；合并层应等于 ceil(n_exp/merge)
        ok_cnt = True
        for layer in sorted(set(exp) | set(by_layer)):
            n_exp, _ = exp.get(layer, (0, 0.0))
            n_got = by_layer.get(layer, 0)
            if n_exp == 0:
                continue
            if n_got < n_exp:
                if n_got != int(math.ceil(n_exp / float(max(a.merge, 1)))):
                    ok_cnt = False
                    pc.log("  ⚠ 层 %d 填充数 %d 与合并预期 %d 不符"
                           % (layer, n_got, int(math.ceil(n_exp / float(max(a.merge, 1))))))
            elif n_got != n_exp:
                ok_cnt = False
                pc.log("  ⚠ 层 %d 填充数 %d 与期望 %d 不符" % (layer, n_got, n_exp))
        pc.log("\n判据2 数量对账: %s" % ("通过" if ok_cnt else "不通过"))

        if not a.no_geometry:
            note_merge = any(exp.get(l, (0, 0))[0] > by_layer.get(l, 0) > 0
                             for l in set(exp) | set(by_layer))
            pc.log("判据3 面积对账: %s%s"
                   % ("通过" if ok_area_global else "不通过",
                      "（含合并填充，面积一项按说明跳过）" if note_merge else ""))

        ok = ok_layer and ok_cnt and ok_area_global
    else:
        ok = ok_layer

    pc.log("\n结果: %s" % ("自检通过" if ok else "自检未通过"))
    return 0 if ok else 3


if __name__ == "__main__":
    sys.exit(main())
