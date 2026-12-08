# -*- coding: utf-8 -*-
"""艺术 PCB 几何生成：一张四色平涂图 -> 可直接写进 EDA 的多边形 JSON。

用法：
  python make_geometry.py --src maid.png --out ./out --height 90
  python make_geometry.py --src maid.png --out ./out --colors "gold:#B38E5D,navy:#243053,lblue:#75A1CE,white:#FFFFFF"
  python make_geometry.py --src cat.png  --out ./out --height 60 --single-blue

产物（都在 --out 目录）：
  polys.json     board / copper / gold / white 四组多边形（单位 mm，中心为原点）
  preview.png    成品色模拟
  compare.png    源图 | 成品模拟 并排
"""
import argparse
import json
import os

import cv2
import numpy as np

ROLES = ("gold", "navy", "lblue", "white")


def parse_args():
    p = argparse.ArgumentParser()
    p.add_argument("--src", required=True, help="四色平涂源图")
    p.add_argument("--out", default="out", help="输出目录")
    p.add_argument("--height", type=float, default=90.0, help="成品主体高度 mm（不含板边余量）")
    p.add_argument("--margin", type=float, default=0.42, help="板边余量 mm")
    p.add_argument("--copper-in", type=float, default=0.42, help="铜内缩 mm")
    p.add_argument("--up", type=int, default=4, help="描边前上采样倍数")
    p.add_argument("--colors", default=None, help="手动指定四色，如 gold:#B38E5D,navy:#243053,lblue:#75A1CE,white:#FFFFFF")
    p.add_argument("--single-blue", dest="two_blue", action="store_false",
                   help="单蓝模式：铜=整个剪影，不做明暗两档（最干净，无细缝）")
    p.add_argument("--ppm", type=float, default=12.0, help="预览分辨率 px/mm")
    return p.parse_args()


def hex2bgr(s):
    s = s.strip().lstrip("#")
    r, g, b = int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    return (b, g, r)


def build_palette(img, subj, manual):
    """返回 {角色: BGR 主色}。manual 优先；否则 k-means(k=4) + 自动分角色。"""
    if manual:
        pal = {}
        for item in manual.split(","):
            k, v = item.split(":")
            pal[k.strip()] = hex2bgr(v)
        missing = [r for r in ROLES if r not in pal]
        if missing:
            raise SystemExit("--colors 缺少角色: %s" % ",".join(missing))
        return pal, "manual"

    px = img[subj == 1].reshape(-1, 3).astype(np.float32)
    sel = px[np.random.RandomState(0).choice(len(px), min(80000, len(px)), replace=False)]
    crit = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.5)
    _, _, cen = cv2.kmeans(sel, 4, None, crit, 8, cv2.KMEANS_PP_CENTERS)

    lab = cv2.cvtColor(np.uint8([cen]), cv2.COLOR_BGR2LAB)[0].astype(np.float32)
    order = np.argsort(-lab[:, 0])           # 亮 -> 暗
    pal = {}

    pal["white"] = tuple(int(v) for v in cen[order[0]])
    pal["navy"] = tuple(int(v) for v in cen[order[-1]])
    mid = list(order[1:3])
    # 剩下两簇：b* 更大（偏黄）的那个当金线
    if lab[mid[0], 2] >= lab[mid[1], 2]:
        pal["gold"], pal["lblue"] = tuple(int(v) for v in cen[mid[0]]), tuple(int(v) for v in cen[mid[1]])
    else:
        pal["gold"], pal["lblue"] = tuple(int(v) for v in cen[mid[1]]), tuple(int(v) for v in cen[mid[0]])
    return pal, "auto(k=4)"


def anchors(pal):
    """每个主色生成 3 档明暗锚点，用来吸收源图的阴影与高光。"""
    out = []
    for role in ROLES:
        base = np.array(pal[role], np.float32)
        for f in (0.6, 0.8, 1.0, 1.2):
            c = np.clip(base * f, 0, 255).astype(np.uint8)
            out.append((role, c))
    return out


def subject_mask(img):
    H, W = img.shape[:2]
    near_white = (img.min(axis=2) > 232).astype(np.uint8)
    bg = near_white.copy()
    ff = np.zeros((H + 2, W + 2), np.uint8)
    for s in [(0, 0), (W - 1, 0), (0, H - 1), (W - 1, H - 1)]:
        if bg[s[1], s[0]]:
            cv2.floodFill(bg, ff, s, 2)
    bg = cv2.dilate((bg == 2).astype(np.uint8), np.ones((3, 3), np.uint8))
    subj = (1 - bg).astype(np.uint8)
    n, lb, st, _ = cv2.connectedComponentsWithStats(subj, 8)
    if n <= 1:
        raise SystemExit("没找到主体，确认背景是纯白且与主体分离")
    subj = (lb == 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))).astype(np.uint8)
    subj = cv2.morphologyEx(subj, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    inv = (1 - subj).astype(np.uint8)
    t = inv.copy()
    ff = np.zeros((H + 2, W + 2), np.uint8)
    cv2.floodFill(t, ff, (0, 0), 2)
    return subj | ((inv == 1) & (t != 2)).astype(np.uint8)


def polys(mask, scale, up, eps_mm, passes, lam, min_mm2, cx, cy):
    """轮廓 -> 单路径 keyhole 多边形（mm）。孔保持 findContours 的绕向。"""
    big = cv2.resize(mask * 255, None, fx=up, fy=up, interpolation=cv2.INTER_LINEAR)
    big = cv2.GaussianBlur(big, (0, 0), 1.0)
    big = (big > 127).astype(np.uint8)
    cnts, hier = cv2.findContours(big, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
    if hier is None:
        return []
    hier = hier[0]
    s = scale / up
    delta = 0.0

    def simp(c):
        # 先平滑「稠密」轮廓、再简化。顺序反过来会出事：approxPolyDP 把长直边
        # 压成两个角点后，平滑每 pass 都把这俩角点朝邻边平均，4 pass 能把整条
        # 底边吃掉 5~7mm，导致板框内缩、铜层露到框外、DRC 报 Board Outline to Fill。
        dense = c.reshape(-1, 2).astype(np.float64)
        if len(dense) > 500:
            dense = dense[::max(1, len(dense) // 500)]
        for _ in range(passes):
            dense = (1 - lam) * dense + lam * (np.roll(dense, 1, 0) + np.roll(dense, -1, 0)) / 2
        ap = cv2.approxPolyDP(dense.astype(np.float32).reshape(-1, 1, 2), eps_mm / s, True)
        ap = ap.reshape(-1, 2).astype(np.float64)
        if len(ap) < 3:
            return None
        return ap

    out = []
    for i, c in enumerate(cnts):
        if hier[i][3] != -1:
            continue
        if cv2.contourArea(c) * s * s < min_mm2:
            continue
        merged = simp(c)
        if merged is None:
            continue
        for j in range(len(cnts)):
            if hier[j][3] != i or cv2.contourArea(cnts[j]) * s * s < min_mm2 * 0.4:
                continue
            h = simp(cnts[j])
            if h is None:
                continue
            k = int(np.argmin(((merged - h[0]) ** 2).sum(1)))
            merged = np.vstack([merged[:k + 1], h, h[:1] + [delta, delta],
                                merged[k:k + 1] + [delta, delta], merged[k + 1:]])
        out.append(np.stack([(merged[:, 0] / up - cx) * scale,
                             -(merged[:, 1] / up - cy) * scale], axis=1))
    return out


def shoelace_mm2(p):
    q = np.asarray(p)
    x, y = q[:, 0], q[:, 1]
    return abs(float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y)) / 2)


def main():
    a = parse_args()
    os.makedirs(a.out, exist_ok=True)
    img = cv2.imread(a.src)
    if img is None:
        raise SystemExit("读不到图片: %s" % a.src)
    H, W = img.shape[:2]
    lab_img = cv2.cvtColor(img, cv2.COLOR_BGR2LAB).astype(np.float32)

    subj = subject_mask(img)
    ys, xs = np.where(subj == 1)
    x0, x1, y0, y1 = xs.min(), xs.max(), ys.min(), ys.max()
    scale = a.height / max(x1 - x0 + 1, y1 - y0 + 1)      # mm/px
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    print("主体 %dx%d px，%.4f mm/px，成品约 %.1f x %.1f mm" % (
        x1 - x0 + 1, y1 - y0 + 1, scale, (x1 - x0 + 1) * scale, (y1 - y0 + 1) * scale))

    pal, how = build_palette(img, subj, a.colors)
    print("调色板(%s): %s" % (how, {k: "#%02X%02X%02X" % (v[2], v[1], v[0]) for k, v in pal.items()}))

    anch = anchors(pal)
    anch_lab = np.array([cv2.cvtColor(np.uint8([[c]]), cv2.COLOR_BGR2LAB)[0, 0] for _, c in anch], np.float32)
    anch_role = np.array([ROLES.index(r) for r, _ in anch], np.int32)
    flat = lab_img.reshape(-1, 3)
    d = ((flat[:, None, :] - anch_lab[None, :, :]) ** 2).sum(axis=2)
    cls = anch_role[d.argmin(axis=1)].reshape(H, W).astype(np.uint8)
    cls = cv2.medianBlur(cls, 3)
    cls[subj == 0] = 0
    masks = {r: ((cls == i) & (subj == 1)).astype(np.uint8) for i, r in enumerate(ROLES)}

    def clean(m, min_mm2=0.02):
        m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
        n2, l2, s2, _ = cv2.connectedComponentsWithStats(m, 8)
        o = np.zeros_like(m)
        for i in range(1, n2):
            if s2[i, cv2.CC_STAT_AREA] * scale ** 2 >= min_mm2:
                o[l2 == i] = 1
        return o

    for r in masks:
        masks[r] = clean(masks[r])
    print("四色面积 mm2:", {k: round(float(v.sum()) * scale ** 2, 1) for k, v in masks.items()})

    od = max(1, int(round(a.margin / scale)))
    ic = max(1, int(round(a.copper_in / scale)))
    board_mask = cv2.dilate(subj, np.ones((od * 2 + 1,) * 2, np.uint8))
    if a.two_blue:
        copper_mask = cv2.erode(subj, np.ones((ic * 2 + 1,) * 2, np.uint8))
        copper_mask[masks["navy"] == 1] = 0        # 深蓝 = 无铜
    else:
        copper_mask = cv2.erode(subj, np.ones((ic * 2 + 1,) * 2, np.uint8))

    kw = dict(scale=scale, up=a.up, cx=cx, cy=cy)
    board_p = polys(board_mask, eps_mm=0.05, passes=4, lam=0.3, min_mm2=1.0, **kw)
    copper_p = polys(copper_mask, eps_mm=0.02, passes=2, lam=0.25, min_mm2=0.15, **kw)
    gold_p = polys(masks["gold"], eps_mm=0.012, passes=1, lam=0.2, min_mm2=0.02, **kw)
    white_p = polys(masks["white"], eps_mm=0.015, passes=1, lam=0.2, min_mm2=0.02, **kw)
    print("多边形数量: 板框 %d / 铜 %d / 金 %d / 白 %d" % (
        len(board_p), len(copper_p), len(gold_p), len(white_p)))

    for name, ps, ref in (("copper", copper_p, int(copper_mask.sum()) * scale ** 2),
                          ("gold", gold_p, masks["gold"].sum() * scale ** 2),
                          ("white", white_p, masks["white"].sum() * scale ** 2)):
        got = sum(shoelace_mm2(p) for p in ps)
        if ref > 1:
            print("  面积对账 %-6s 矢量 %.1f / 掩膜 %.1f mm2 （%.1f%%）" % (name, got, ref, 100 * got / ref))

    json.dump({"board": [p.tolist() for p in board_p], "copper": [p.tolist() for p in copper_p],
               "gold": [p.tolist() for p in gold_p], "white": [p.tolist() for p in white_p],
               "meta": {"src": a.src, "mm_per_px": scale, "height_mm": a.height,
                        "two_blue": a.two_blue, "palette": {k: [int(x) for x in v] for k, v in pal.items()}}},
              open(os.path.join(a.out, "polys.json"), "w"), default=float)

    ppm = a.ppm
    allp = np.concatenate(board_p)
    axmin, axmax = allp[:, 0].min() - 1.5, allp[:, 0].max() + 1.5
    aymin, aymax = allp[:, 1].min() - 1.5, allp[:, 1].max() + 1.5
    Wd, Hd = int((axmax - axmin) * ppm), int((aymax - aymin) * ppm)

    def td(ps):
        return [np.array([(int(round((x - axmin) * ppm)), int(round((aymax - y) * ppm))) for x, y in p],
                         np.int32) for p in ps]

    im = np.full((Hd, Wd, 3), 246, np.uint8)
    cv2.fillPoly(im, td(board_p), (82, 47, 28))
    cv2.fillPoly(im, td(copper_p), (150, 92, 46))
    cv2.fillPoly(im, td(white_p), (250, 248, 244))
    cv2.fillPoly(im, td(gold_p), (76, 164, 201))
    cv2.imwrite(os.path.join(a.out, "preview.png"), im)

    ref = cv2.resize(img, (Wd, Hd), interpolation=cv2.INTER_AREA)
    cv2.imwrite(os.path.join(a.out, "compare.png"),
                np.hstack([ref, np.full((Hd, 8, 3), 255, np.uint8), im]))
    print("已输出 %s 与 %s" % (os.path.join(a.out, "preview.png"), os.path.join(a.out, "compare.png")))


if __name__ == "__main__":
    main()
