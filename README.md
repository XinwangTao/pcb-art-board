# pcb-art-board（艺术 PCB 制板 Skill）

把一张图变成**可以直接下单打样**的艺术 PCB：异形板、装饰板、双面板。

## 特性

- **四色平涂分色**：`palette_probe.py` 实测主色 → Lab 最近邻四锚点分色（16 档展开防渐变串色）→ `findContours` 矢量化 + keyhole 挖孔，一条命令出 `polys.json`
- **写板走嘉立创官方 CLI**（`push_cli.py`）：板框 + 铜 / 丝印 / 阻焊开窗填充 + DRC + 画布截图，**不需要装任何扩展、不需要本地桥**
- **四色全开映射**：沉金 / 阻焊亮暗两档 / 白丝印 / 裸基材米黄，覆盖"色块型"艺术板全场景
- **提示词方法论**（SKILL.md §7）：从渐变插画重绘四色平涂图的提示词骨架、减法模板（§2.0e）、**无模板自动推导提示词**（§7.4，描边用金/白等决策树）
- **双面同坐标**：正反六层一次写完，层数对称校验
- **面积对账 + DRC + 截图自检**：每步可验证，不靠肉眼裸奔

## 快速开始

```
python scripts/palette_probe.py --src 图.png          # 1. 测主色
python scripts/make_geometry.py --src 图.png --out out --height 90 \
  --colors "gold:#B38E5D,navy:#243053,lblue:#75A1CE,white:#FFFFFF"
                                                      # 2. 几何化，出 preview.png
python scripts/push_cli.py --json out/polys.json --snap out/eda_snap.png
                                                      # 3. 写进嘉立创 EDA
```

完整工作流见 [SKILL.md](SKILL.md)（八条铁律 → 七步流程 → 失败模式 → 提示词方法论）。

## 目录

```
├── SKILL.md          # 完整技能说明（AI 执行方必读）
├── references/       # 插件版文档库并入的工艺参考资料
└── scripts/
    ├── make_geometry.py   # 图 → polys.json + preview + compare（离线）
    ├── palette_probe.py   # 量源图真实主色（离线）
    ├── push_cli.py        # polys.json → 嘉立创 EDA 官方 CLI（唯一主通道）
    ├── preview.py         # 线稿贴纸专用预览（满彩图勿用）
    ├── make_lineart.py    # 线描图模式
    ├── push_to_eda.py     # 旧插件桥（备用，已弃用为主）
    └── bridge-server.mjs  # 旧桥服务（备用）
```

## 更新同步（本地三副本）

改完 SKILL.md / scripts 后：

1. 提交：`git add -A && git commit -m "xxx"`
2. 推送：`git push`
3. 同步到豆包运行目录：把本目录内容复制到
   `%LOCALAPPDATA%\Doubao\User Data\Default\.doubao\agent_mode\workspace\.user_skills\pcb-art-board\`
   （打包 zip 分发时同样从这里取）
