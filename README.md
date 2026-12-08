# pcb-art-board — 艺术 PCB 自动制板 Skill

> 用户发一张图片，AI 自己动手：测色 → 配色降维 → 分色矢量化 → 调用**嘉立创 EDA 官方 CLI** 自动把板画出来，得到一块配色最接近原图、可以直接下单打样的艺术 PCB（装饰板 / 异形板 / 双面板）。
>
> 过程中**配色和尺寸由用户自己选**：AI 出 2~3 套配色方案真彩预览图，用户看图挑；尺寸按 60 / 75 / 90mm 三档由用户定。

---

## 能实现什么效果

- **一张任意插画 → 一块可下单 PCB**：渐变、阴影、复杂配色会被自动降维成工艺可实现的四色（沉金 / 阻焊亮暗两档 / 白丝印 / 裸基材米黄），细节（蕾丝、圆点、发丝分束）逐根保留
- **写板全自动**：板框、铜、阻焊开窗、丝印填充全部由脚本算好，通过**嘉立创官方 CLI** 直接写进嘉立创 EDA 专业版工程（不需要装任何扩展、不需要本地桥）
- **每步可验证**：面积对账（四色矢量面积 vs 掩膜面积，偏差 <5% 才算过）、EDA 内置 DRC 必须 0 条、写板后自动截图回传核对
- **双面**：正反六层同坐标一次写完，层数对称校验

## 核心特性

| 特性 | 说明 |
|---|---|
| 官方 CLI 写入 | `lceda-pro.exe invoke`，嘉立创官方通道，唯一主通道（插件桥已弃用） |
| 用户自选配色 | 每套方案单独一张真彩成品模拟图，用户看图挑；配色可自定义四锚点色值 |
| 用户自选尺寸 | 60 / 75 / 90mm 三档（`--height`），板边余量可调 |
| 自动推导配色 | 无用户提示词时，按 §7.4 决策树自动推导四色映射（描边金/白等规则） |
| 亚像素圆滑 | shapely 保形简化 + 缓冲往返，磨掉矢量边缘像素阶梯（shapely 缺失自动降级） |
| 抗碎片清理 | 物理尺寸阈值 + 小碎片并回邻色 + 细长线保留（蕾丝/睫毛不丢） |
| 工艺合规 | 金区 20% 免费券提示、线宽 ≥0.15mm、铜到板边 ≥0.3mm、DRC 兜底 |

---

## 完整工作流（一张图怎么变成板）

```
① 测色  palette_probe.py          → 真实主色簇与占比（唯一数据来源，不猜）
② 重绘  （可选）AI 用图生模型把原图重绘成四色平涂图（SKILL.md §7 提示词方法论）
③ 几何  make_geometry.py          → polys.json + preview.png 成品模拟（发用户确认）
④ 推板  push_cli.py               → 官方 CLI 写进嘉立创 EDA（板框+铜+开窗+丝印）
⑤ 自检  DRC 必须 0 条 + 截图回传核对 + 面积对账
⑥ 下单  导出 Gerber → 嘉立创下单（用户自行操作）
```

---

## 环境要求与自检（AI 执行方，动手前先跑这四条）

### 1. Python 与依赖

```powershell
python --version          # 需要 3.9+
pip install opencv-python numpy pillow shapely   # shapely 用于亚像素圆滑（缺失时自动降级，但强烈建议装）
```

### 2. 嘉立创 EDA 专业版（必需，图形界面软件）

默认路径 `C:\Users\<用户名>\AppData\Local\Programs\lceda-pro\lceda-pro.exe`，版本要求 **4.1+**（实测 4.1.126 可用）：

```powershell
$exe = "C:\Users\<用户名>\AppData\Local\Programs\lceda-pro\lceda-pro.exe"
(Get-Item $exe).VersionInfo.FileVersion   # ⚠ --version 实测报 UNKNOWN_FLAG，版本号从这里拿
& $exe session list 2>&1 | Out-String     # ⚠ PowerShell 抓不到 stdout，必须 | Out-String
```

### 3. EDA 会话必须满足两条（否则 CLI 写不进图元）

1. 会话是**用户可见窗口**：`session list` 里找 `status:alive` 且 `headless:false`、`origin:user` 的那条（用户手动打开嘉立创 EDA 即可）
2. **PCB 文档已激活**（EDA 里打开工程并点进 PCB 页签）

> 踩坑记录：`--headless` 会话里同样的代码读接口正常、写图元报 `primitiveId undefined`，容易被误判成"CLI 不能画图"。真实原因只是会话不可见。

### 4. 最小可跑样例（验证通道通了再干活）

```powershell
& $exe invoke --session <sessionId> --code-file test.js --timeout 300000 2>&1 | Out-String
```

`test.js` 内容（mm→mil 是**除** 0.0254，不是乘）：

```js
const mm = (v) => v / 0.0254;
const g = [mm(5), mm(5), 'L', mm(20), mm(5), mm(20), mm(15), mm(5), mm(15), mm(5), mm(5)];
const cp = eda.pcb_MathPolygon.createComplexPolygon(g);
if (!cp) throw new Error('createComplexPolygon 返回 undefined');
const f = await eda.pcb_PrimitiveFill.create(1, cp, '', 0, 0, false);   // 1=顶层铜
if (!f) throw new Error('填充没写进去：先确认可见窗口 + PCB 已激活');
return { id: f.getState_PrimitiveId() };
```

能返回 `{"ok":true,"value":{"id":...}}` 即通道可用。

> 更完整的 CLI 用法（截图回传、外部文件读写限制、API 文档查询命令）见 [SKILL.md §3.8](SKILL.md)。

---

## 安装成 Skill（让 AI 助手挂载使用）

**豆包客户端**：把整个仓库目录复制为：

```
C:\Users\<用户名>\AppData\Local\Doubao\User Data\Default\.doubao\agent_mode\workspace\.user_skills\pcb-art-board\
```

复制后 `SKILL.md` 会被豆包识别为可用技能；用户说"把这张图做成电路板/艺术板"即触发。

## 支持的 AI 客户端（不只豆包）

仓库与客户端无关：`scripts/` 是纯 Python 脚本，写板走嘉立创官方 CLI，**任何能读文件 + 跑命令行的 AI 都能用它**。`SKILL.md` 是通用 skill 格式（frontmatter + 工作说明书），`README.md` 的"给陌生 AI 的执行约定"就是为任何客户端写的。

| 客户端 | 挂载方式 |
|---|---|
| 豆包 / WorkBuddy 等 skill 型客户端 | 把仓库复制到该客户端的 skills 目录（豆包路径见上；WorkBuddy 按其 skill 目录规则），SKILL.md 会被自动识别 |
| Claude Code | `cp -r pcb-art-board ~/.claude/skills/`，或直接把仓库地址贴给 Claude 让它克隆后读 README |
| Codex / 其它支持 SKILL.md 的客户端 | 克隆仓库，AI 读 `README.md` + `SKILL.md` 后按"快速开始"三条命令执行 |
| deepseek harness / 通用 harness | 把 `SKILL.md` 全文作为系统提示词/说明书喂给 agent，`scripts/` 里的 Python 脚本直接在装了 Python 的机器上运行 |
| 兜底（任何 AI） | 把仓库地址发给 AI，让它：克隆 → 读 README"环境自检"四步 → 读 SKILL.md → 开工 |

## macOS / Linux 支持

| 阶段 | macOS / Linux | 说明 |
|---|---|---|
| 测色 / 重绘 / 几何 / 预览（`palette_probe.py`、`make_geometry.py`） | ✅ 完全可用 | 纯 Python，跨平台 |
| 写板进 EDA（`push_cli.py`） | ⚠️ 需要 Windows | 嘉立创 EDA 专业版的官方 CLI 目前只有 Windows 桌面客户端 |

mac / Linux 用户写板的三条路：

1. **云 Windows / 远程 Windows 机器**：装嘉立创 EDA 专业版，把 `polys.json` 传过去跑 `push_cli.py`（推荐，最省事）；
2. **本地 Windows 虚拟机**（Parallels / UTM / VMware）：同上；
3. **半自动**：只跑到 `polys.json` + `preview.png`（mac 上就能做），几何导出 DXF/Gerber 后人工导入嘉立创网页版编辑器。

`push_cli.py` 在非 Windows 上会直接报错并提示上述路径，不会静默失败。

---

## 快速开始（三条命令）

```powershell
# ① 测主色（任何色值都从这里实测，不猜、不沿用上一张图的值）
python scripts/palette_probe.py --src 你的图.png

# ② 几何化（--colors 手填四锚点；--height 60/75/90 用户定）
python scripts/make_geometry.py --src 你的图.png --out out --height 90 `
  --colors "gold:#B38E5D,navy:#243053,lblue:#75A1CE,white:#FFFFFF"

# ③ 写进嘉立创 EDA（先确认 EDA 可见会话 + PCB 已激活）
python scripts/push_cli.py --json out/polys.json --snap out/eda_snap.png
```

产物：`out/polys.json`（板框+三色多边形，mm）、`out/preview.png`（成品模拟，**这一步就该发用户确认**）、`out/compare.png`（原图|模拟并排）、`out/eda_snap.png`（EDA 写板后截图）。

---

## 配色与尺寸：用户怎么选

- **配色**：AI 先跑 `palette_probe.py` 拿真实主色 → 按 SKILL.md §7.4 决策树推导 2~3 套配色（描边金/白、主体阻焊亮暗两档、点缀沉金、白丝印）→ 每套单独一张真彩成品模拟图发用户挑。用户也可以直接指定四个色值。
- **尺寸**：小 60 / 中 75 / 大 90mm（`--height`），用户拍板后才写板。

---

## 目录结构

```
├── SKILL.md          # 完整技能说明书（AI 执行方必读：铁律/流程/失败模式/提示词方法论）
├── README.md         # 本文件：人类与 AI 的入口
├── references/       # 嘉立创官方 API 文档库（273 个文件：120+ 类/62 枚举/70 接口）
└── scripts/
    ├── make_geometry.py   # 图 → polys.json + preview + compare（离线，不碰 EDA）
    ├── palette_probe.py   # 量源图真实主色（离线）
    ├── push_cli.py        # polys.json → 官方 CLI 写板（唯一主通道）
    ├── preview.py         # 线稿贴纸专用预览（满彩图勿用，深蓝会被误当墨线）
    ├── make_lineart.py    # 线描图（单色描边）模式
    ├── push_to_eda.py     # 旧插件桥（备用，弃用为主）
    └── bridge-server.mjs  # 旧桥服务（备用）
```

---

## 给陌生 AI 的执行约定（拿到仓库先读这段）

**推荐：把下面这段提示词连同仓库地址一起发给 AI（成功率最高）：**

```
这是我的开源项目，请先按它的说明把环境准备好：
1. 克隆 https://github.com/hdykyyy/pcb-art-board
2. 完整读 README.md 和 SKILL.md，先做"环境自检"四步（Python 依赖、嘉立创 EDA 版本、可见会话、最小样例）
3. 嘉立创 EDA 专业版我已打开并保持窗口可见
4. 我发图之后，按 SKILL.md 流程做：测色 → 重绘 → 出 2~3 套配色方案给我挑，尺寸报长和宽，我确认后再写板
```

两个关键前提：①嘉立创 EDA 专业版已打开（AI 代替不了 GUI 会话）；②网络能访问 GitHub。

1. **先完整读 `SKILL.md`**，特别是 §0 铁律、§0.5 快速开始、§2 七步流程、§4 失败模式、§7 提示词方法论，不要凭 README 就开始写板。
2. **按"环境自检"四步走完再动手**：Python 依赖 → EDA 版本 → 可见会话 → 最小样例跑通。
3. **每个阶段产物发用户确认**：配色方案（每套一张真彩图）、成品模拟 preview.png、写板后截图，用户说 OK 才进下一步。
4. **验证靠数据不靠眼睛**：面积对账 >95%、DRC 0 条、双面层数对称，三项全过才算完成。
5. **色值永远从源图实测**（palette_probe），换图必须重测，禁止沿用上一张板的值。

## 开源许可

本仓库采用 **[CC BY-NC 4.0（署名-非商业性使用 4.0）](LICENSE)** 许可：

- ✅ **可以直接用、可以改、可以分享**：个人学习、做板、二次开发都免费
- ✅ **需署名**：用到或分享时保留原作者（hdykyyy）和仓库链接
- ❌ **禁止商业盈利**：不得把本仓库或其衍生品用于商业目的（售卖、付费服务、广告变现等）

> 用你生成的板去嘉立创自费打样、自己玩，属于个人非商业使用，没问题；拿它接单赚钱或批量贩卖板子就不行。

## 鸣谢

本项目在矢量几何打磨上借鉴了开源工程 **[anime-pcb-charm](https://gitee.com/xuelianer1218/anime-pcb-charm)**（作者 xuelianer1218）的思路：亚像素圆滑、物理阈值抗碎片、自动分色两簇门槛、金区 20% 免费券提示等。仅借鉴思路，代码为独立自研重写。感谢作者的开源分享。

## 更新维护

仓库目录即 skill 源目录。改完提交推送：

```powershell
git add -A; git commit -m "改了什么"; git push
```

（国内网络需代理：`$env:HTTPS_PROXY="http://127.0.0.1:<代理端口>"`）

同步到豆包运行目录：仓库内容复制到 `...\.user_skills\pcb-art-board\`（见"安装成 Skill"）。
