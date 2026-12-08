# -*- coding: utf-8 -*-
"""把多套配色 / 多档尺寸拼成一张对比图，供用户一次性拍板（§2.1）。

用法：
  python compose.py --src dog.jpg --out ./cmp
  python compose.py --src dog.jpg --out ./cmp --styles navy,black,white,green --sizes 60,75,90
  python compose.py --src dog.jpg --out ./cmp --mode flat      # 平涂图，走 make_geometry.py

输出（都在 --out 目录下）：
  simplified.png  原图 | 配色简化稿（§2.0b 必须先过的这一关）
  schemes.png     多套配色并排（同一图案、同一比例尺）
  sizes.png       多档尺寸并排（同一配色、同一比例尺 + 参照线）
"""
import argparse
import os
import subprocess
import sys

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
FONT_CANDIDATES = [r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf",
                   "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]


def font(size):
    for p in FONT_CANDIDATES:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                continue
    return ImageFont.load_default()


STYLE_LABEL = {
    "navy": ("哑蓝 + 沉金", "最常见，二次元感"),
    "black": ("哑黑 + 沉金", "金最亮，周边感"),
    "white": ("白阻焊 + 沉金", "丝印自动转黑，线照样清楚"),
    "green": ("绿板 + 喷锡", "最便宜，金属偏银灰"),
    "gold": ("金板 + 沉金", "同色叠色，层次最薄"),
}


def args():
    p = argparse.ArgumentParser()
    p.add_argument("--src", required=True, help="源图")
    p.add_argument("--out", required=True, help="输出目录（放中间产物与三张对比图）")
    p.add_argument("--mode", default="lineart", choices=["lineart", "flat"],
                   help="lineart=线描图走 make_lineart.py；flat=平涂图走 make_geometry.py")
    p.add_argument("--styles", default="navy,black,white,green")
    p.add_argument("--sizes", default="60,75,90")
    p.add_argument("--base-height", type=float, default=80.0, help="配色对比用的主体高度 mm")
    p.add_argument("--ref-mm", type=float, default=75.0, help="尺寸图的参照线长度 mm")
    p.add_argument("--ppm", type=float, default=8.0, help="尺寸图比例尺 像素/mm")
    return p.parse_args()


def gen(a, out, height, style):
    d = os.path.join(a.out, out)
    if os.path.exists(os.path.join(d, "preview.png")):
        return os.path.join(d, "preview.png")
    script = "make_lineart.py" if a.mode == "lineart" else "make_geometry.py"
    cmd = [sys.executable, os.path.join(HERE, script),
           "--src", a.src, "--out", d, "--height", str(height)]
    if a.mode == "lineart":
        cmd += ["--style", style]
    r = subprocess.run(cmd, cwd=HERE, capture_output=True, text=True)
    if r.returncode != 0:
        raise SystemExit(r.stdout + r.stderr)
    return os.path.join(d, "preview.png")


def strip(items, title, dst, note=None, ref_mm=None, ppm=8.0, mm_list=None):
    """同一比例尺排版：每档按真实 mm 等比缩放（mm_list 给定时逐档按 mm×ppm 定高），
    能直接看出大小差。"""
    ims = [Image.open(p).convert("RGB") for p, _, _ in items]
    if mm_list:
        hts = [int(m * ppm) for m in mm_list]
        wid = [max(1, int(i.width * (hh / i.height))) for i, hh in zip(ims, hts)]
        h = max(hts)
    elif ref_mm:
        h = int(ref_mm * ppm)
        wid = [max(1, int(i.width * (h / i.height))) for i in ims]
        hts = [h for _ in ims]
    else:
        h = max(i.height for i in ims)
        wid = [int(i.width * (h / i.height)) for i in ims]
        hts = [h for _ in ims]
    pad, top, bottom = 26, 84, 140
    W = sum(wid) + pad * (len(ims) + 1)
    canvas = Image.new("RGB", (W, h + top + bottom), (255, 255, 255))
    d = ImageDraw.Draw(canvas)
    d.text((pad, 16), title, fill=(24, 24, 24), font=font(40))
    x = pad
    for im, w, hh, (_, t, s) in zip(ims, wid, hts, items):
        canvas.paste(im.resize((w, hh), Image.LANCZOS), (x, top + (h - hh)))
        d.text((x, top + h + 12), t, fill=(24, 24, 24), font=font(26))
        d.text((x, top + h + 48), s, fill=(110, 110, 110), font=font(26))
        x += w + pad
    if ref_mm:
        x0 = int(d.textlength(title, font=font(40))) + pad + 40
        d.line([(x0, 26), (x0 + int(ref_mm * ppm), 26)], fill=(150, 150, 150), width=3)
        d.text((x0, 40), "参照线 %.0fmm · 各档同一比例尺" % ref_mm, fill=(150, 150, 150), font=font(24))
    if note:
        d.text((pad, top + h + 92), note, fill=(130, 130, 130), font=font(21))
    canvas.save(dst)
    print("已输出", dst, canvas.size)


def main():
    a = args()
    os.makedirs(a.out, exist_ok=True)
    styles = [s.strip() for s in a.styles.split(",") if s.strip()]
    sizes = [float(s) for s in a.sizes.split(",") if s.strip()]

    # 1) 配色对比
    items = []
    for i, st in enumerate(styles):
        lab = STYLE_LABEL.get(st, (st, ""))
        items.append((gen(a, "s_" + st, a.base_height, st), "%s %s" % (chr(0x2460 + i), lab[0]), lab[1]))
    strip(items, "配色样例（同一图案，主体高 %.0fmm）" % a.base_height,
          os.path.join(a.out, "schemes.png"),
          "丝印色跟阻焊走：白油板丝印转黑（唯一特例），其余板一律白丝印。")

    # 2) 尺寸对比（用第一套配色）
    base = styles[0]
    items = []
    for i, mm in enumerate(sizes):
        items.append((gen(a, "z%g" % mm, mm, base), "%s 主体高 %.0fmm" % (chr(0x2460 + i), mm), ""))
    strip(items, "尺寸档位（同一配色 %s，同一比例尺）" % STYLE_LABEL.get(base, (base,))[0],
          os.path.join(a.out, "sizes.png"),
          "最细线宽 = 源图像素宽 × 成品高 / 源图高；低于 0.15mm 的档位不要给用户。",
          ref_mm=a.ref_mm, ppm=a.ppm, mm_list=sizes)

    # 3) 配色简化稿：原图 | 成品三色平涂（平涂模式没有 flat.png，跳过）
    flat = os.path.join(a.out, "s_" + base, "flat.png")
    if not os.path.exists(flat):
        print("⚠️ 没找到 flat.png（平涂模式不含此项），简化稿跳过；§2.0b 仍要出简化稿")
    else:
        src_im = Image.open(a.src).convert("RGB")
        sim = Image.open(flat).convert("RGB")
        hh = 900
        x1 = src_im.resize((int(src_im.width * hh / src_im.height), hh), Image.LANCZOS)
        x2 = sim.resize((int(sim.width * hh / sim.height), hh), Image.LANCZOS)
        pad, top, bottom = 26, 84, 170
        W = x1.width + x2.width + pad * 3
        canvas = Image.new("RGB", (W, hh + top + bottom), (255, 255, 255))
        d = ImageDraw.Draw(canvas)
        d.text((pad, 16), "配色简化稿：原图会被压成这 3 块色，先确认形体还像不像",
               fill=(24, 24, 24), font=font(40))
        canvas.paste(x1, (pad, top))
        canvas.paste(x2, (pad * 2 + x1.width, top))
        d.text((pad, top + hh + 14), "你的原图", fill=(130, 130, 130), font=font(26))
        d.text((pad * 2 + x1.width, top + hh + 14),
               "深灰 = 丝印 / 青 = 沉金 / 浅灰 = 阻焊盖住的铜面", fill=(130, 130, 130), font=font(26))
        d.text((pad, top + hh + 92),
               "说明：原图的白底不做白色，它是「板面被阻焊盖住」，成品上显示为你选的阻焊色（哑蓝那套就是深蓝）；断开的外圈已由脚本自行封成闭合轮廓。",
               fill=(130, 130, 130), font=font(23))
        canvas.save(os.path.join(a.out, "simplified.png"))
        print("已输出", os.path.join(a.out, "simplified.png"), canvas.size)

    # 4) 过程拼图：让用户看到「我是怎么把这张图分成三层的」，而不是只看最终成品
    stages(a, base)


def stages(a, base):
    d0 = os.path.join(a.out, "s_" + base)
    cells = [
        (a.src, "① 你的原图", "输入"),
        (os.path.join(d0, "mask_ink.png"), "② 墨线抓取", "看着黑、实测偏灰的线也要抓进来"),
        (os.path.join(d0, "mask_gold.png"), "③ 彩色块", "爱心/舌头 → 开窗沉金"),
        (os.path.join(d0, "silhouette.png"), "④ 封口后的板形", "断口已自行连上，板必须是一整块"),
        (os.path.join(d0, "mask_silk.png"), "⑤ 丝印层", "最终落到 TopSilk 的像素"),
        (os.path.join(d0, "preview.png"), "⑥ 成品模拟", "①~⑤ 叠起来的观感"),
    ]
    missing = [p for p, _, _ in cells if not os.path.exists(p)]
    if missing:
        print("⚠️ 过程拼图缺文件，已跳过:", [os.path.basename(p) for p in missing])
        return
    hh = 640
    ims = []
    for p, _, _ in cells:
        im = Image.open(p).convert("RGB")
        ims.append(im.resize((int(im.width * hh / im.height), hh), Image.LANCZOS))
    pad, top, bottom = 24, 86, 150
    W = sum(i.width for i in ims) + pad * (len(ims) + 1)
    canvas = Image.new("RGB", (W, hh + top + bottom), (255, 255, 255))
    d = ImageDraw.Draw(canvas)
    d.text((pad, 16), "分色过程：① → ⑥ 每一步都在这，哪步分错了现在就说", fill=(24, 24, 24), font=font(36))
    x = pad
    f1, f2 = font(24), font(20)
    for im, (_, t, s) in zip(ims, cells):
        canvas.paste(im, (x, top))
        d.text((x, top + hh + 12), t, fill=(24, 24, 24), font=f1)
        d.text((x, top + hh + 44), s, fill=(120, 120, 120), font=f2)
        x += im.width + pad
    canvas.save(os.path.join(a.out, "stages.png"))
    print("已输出", os.path.join(a.out, "stages.png"), canvas.size)


if __name__ == "__main__":
    main()
