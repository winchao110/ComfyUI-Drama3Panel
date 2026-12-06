# ComfyUI-Drama3Panel · 短剧面板

> ComfyUI 顶部「🎬 短剧」按钮 + 覆盖式项目面板：**剧本 / 提示词 / 资产 / 视频** 一屏管理。
> 仓库：https://github.com/winchao110/ComfyUI-Drama3Panel
> 配套 Agent 技能：**[AutoDrama V3](https://github.com/winchao110/AutoDrama-V3)**（别名：自动短剧V3）

**AutoDrama V3 Agent 技能调用本节点包，可实现自动生成短剧**：技能写剧本、写提示词、在画布上建工作流并提交出图/出片，本面板负责设定、审核、查看与手改。

---

## 它和技能怎么配合

| 谁 | 干什么 |
|---|---|
| **AutoDrama V3 技能** | 拆剧本 → 写资产提示词 → 用蓝图建资产工作流跑图 → 写 H3 视频提示词 → 建视频工作流跑片，产物落到 `<ComfyUI>/output/<剧名>/` |
| **本节点包** | 提供面板 UI（设定 / 剧本 / 资产 / 视频）、蓝图选择、画布入口、媒体接口，以及「自动生成资产 / 自动生成视频」两个开关 |

技能建完工作流时，面板只会**把当前项目切过去，不弹窗**；你自己点顶部「短剧」按钮才打开面板。

---

## 安装

```bash
cd <ComfyUI>/custom_nodes
git clone https://github.com/winchao110/ComfyUI-Drama3Panel.git
```

重启 ComfyUI，顶部菜单栏（设置按钮左侧）出现「🎬 短剧」。

无第三方依赖（只用 ComfyUI 自带 `aiohttp` / `folder_paths` / `server`），Python 3.9+。

---

## 五个节点

| 节点（显示名） | 类名 | 作用 |
|---|---|---|
| 🎬 短剧面板 | `Drama3Panel` | 执行时把面板弹出来，可指定/留空项目名；`open_panel=false` 只切项目不弹 |
| 🎬 资产图加载 | `DramaLoadAssetImage` | 按「剧名 + 资产名」直接读 `output/<剧名>/资产图/` 的图，**不用往 input/ 复制**，换图即生效 |
| 🎬 视频保存 | `DramaSaveVideo` | 把成片写到 `output/<剧名>/视频/<段id>.mp4`，同名覆盖，失败落 `视频/_未归档/` |
| 🎬 AV Latent 保存 | `AVLatentSave` | 把音视频联合 latent 存成 `.avlatent` 文件，给下一段工作流接着用 |
| 🎬 AV Latent 读取 | `AVLatentLoad` | 从 `.avlatent` 读回 latent，接二采放大 / 人脸修复 / 解码 |

分类：`🎬 短剧`。

---

## AV Latent 存 / 取（一采 + 二采两段式）

H3 / LTXV 这类模型的 `av_latent` 是 `NestedTensor(视频, 音频)` 合体，自带的
`SaveLatent` / `LoadLatent` 存不了也读不全（详见 `av_latent_io.py` 顶部注释）。
这两个节点用 `torch.save` 把视频 / 音频 / noise_mask 逐个成员落地，读回来原样拼回，
**逐元素完全一致**。

两个节点都是**纯文本框**，路径自己填，都相对 `ComfyUI/output`：

**🎬 AV Latent 保存** — `save_path`

| 填法 | 结果 |
|---|---|
| `avlatents/一采`（默认，不带 `.avlatent`） | `output/avlatents/一采_00001_.avlatent`，跑几次自动往后编号，不覆盖旧的 |
| `茶馆对话/一采_PT01E01.avlatent`（带扩展名） | 精确用这个文件名，同名覆盖 |
| `avlatents/%year%-%month%-%day%/一采` | 支持 ComfyUI 的日期变量 |

**🎬 AV Latent 读取** — `load_path`

| 填法 | 结果 |
|---|---|
| `latest`（默认）或留空 | 自动取 `output` 下最新的一份 |
| `avlatents/一采_00001_.avlatent` | 读指定文件 |
| `茶馆对话/一采_*.avlatent` | 通配符，多个命中时取最新的 |

填错时会把最近 5 份的文件名列在报错里，直接复制进文本框即可。保存完控制台也会打印
`下一段「AV Latent 读取」里填：...`，照抄就行。

配套的两段式工作流见 `workflows/MiniMax-H3-两段式/`：
`MiniMax-H3-Star7_1_一采保存latent.json`（一采存盘）→
`MiniMax-H3-Star7_2_二采放大出片.json`（读 latent、二采放大出片）。

---

## 浮窗窗口

顶部「🎬 短剧」弹出来的是浮窗，**八条边 / 四个角都能拖着改大小**（右下角有个斜线抓手提示）：
- 最小 880×560，最大到视口边缘留 8px；浏览器窗口变小时浮窗自动拉回视口内。
- 松手就把尺寸和位置记到浏览器 `localStorage.drama3.winSize`，下次打开还是这个大小。
- 窗口拖窄时顶栏自动收起「输出路径」和保存提示，保证「刷新 / ✕」不折行。

---

## 面板四个部分

> 左侧导航：**剧本 / 资产 / 视频 / 设置**。剧情明细都集中在「设置」页，改完即时生效。

### 本剧设定（设置页 · 1）

| 设定 | 说明 | 存哪 |
|---|---|---|
| 风格 | 整部剧的画面风格句 | 项目 `board.settings` + 全局记忆 |
| 资产画幅 / 像素 | 资产图用什么比例、多大 | 同上 |
| 视频画幅 / 像素 | 视频用什么比例、多大 | 同上 |
| 资产提示词语言 | 中文 / 英文（单选） | 同上 |
| 视频提示词语言 | 中文 / 英文（单选） | 同上 |
| 图片生成蓝图名称 | 建资产工作流用哪份子图蓝图（默认 `MossImage生图默认`） | 同上 |
| 视频生成蓝图名称 | 建视频工作流用哪份子图蓝图（默认 `MinimaxH3参考生视频默认`） | 同上 |
| 自动生成资产 | 勾了：技能把资产图全部跑完；不勾：建好工作流就停 | 全局记忆 `output/_短剧设定.json` 的 `auto.asset` |
| 自动生成视频 | 勾了：技能把视频全部跑完；不勾：建好就停 | 全局记忆 `auto.video` |

### 二采设置（设置页 · 2，紧挨着本剧设定）

| 设定 | 说明 | 存哪 |
|---|---|---|
| 使用二采 | 勾了走两段式：每段一采只存 latent，全部跑完再批量二采放大出片 | `board.settings.useSecondPass` + 全局记忆 |
| 一采蓝图名称 | 一采用的子图蓝图（默认 `MinimaxH3star7一采`） | 同上 |
| 二采蓝图名称 | 二采用的子图蓝图（默认 `MinimaxH3star7二采`） | 同上 |
| 一采 / 二采分辨率 | 一采 0.4MP、二采放大到 0.8MP（单位 MP） | 同上 |
| 二采步数 / 精修强度 | 二采采样步数与放大强度（默认 2 步 / 0.3） | 同上 |
| 自动二采 | 勾了：一采全部跑完自动接着批量二采；不勾：一采后停下等你说继续 | `autoSecondPass` + 全局记忆 |
| 一采缓存 | 本项目 / 全部项目已完成多少段、占多大 | 实时扫 `output/*/latent/*.avlatent` |
| 清空本项目 / 全部缓存 | 只删一采 `.avlatent`，**资产图和成片不动** | — |

一采 latent 固定存 `output/<剧名>/latent/<段id>.avlatent`（`PT01E01` = 第一部分第一段），
二采读**同一串路径**，所以一采存完二采一定接得上。技能侧对应 `videos --stage first` /
`--stage second`。

**改完立刻生效、跨项目记住**——技能开工前会读这套设定，不会自己拍默认值。
蓝图名支持宽容匹配（漏字、带 `.json`、多空格都能对上），下拉里列的是 `user/default/subgraphs/` 下的现有蓝图。

### 剧本页

**顶部「部分」下拉第一项是「全部 · 全剧」，默认就停在这里**：剧本、资产、视频三页一次显示整部剧的所有部分
（剧本每个部分一张卡、分段按「第X部分」分组、同名资产只留一张卡）。
切到 `Post1 / Post2 …` 就只看那一部分，改台词/场景描写保存写回 `剧本/PostN剧本.txt` + `剧本/PostNboard.json`，**不会动别部分**。
「全部」模式下改提示词 / 删图也按**每张卡自己的部分**落盘，不会串到别的部分。

### 资产页

人物 / 场景 / 物品筛选 + 资产图网格；**每张图下面就是这个资产的提示词**，改完写回 `提示词/PostN提示词.txt` 的「一、资产提示词」和当前部分的 board。支持换图、删图、上传。资产图**全剧共用**：换图时所有部分的 board 一起对齐。

### 视频页

按「第X部分」分组；「全部」模式下一部剧有几个部分就分几组（组标题就是「第一部分」「第二部分」…）。
每段视频下面就是这段的提示词，可改可存（写回这一段的「二、视频提示词」）。视频节点重启后仍显示（按磁盘 stat 轮询，不依赖内存）。

---

## HTTP 接口

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/drama3/ui` | 面板页面（iframe 用） |
| GET | `/drama3/api/projects` | 项目列表 + 画幅/像素枚举 + 蓝图列表 |
| GET | `/drama3/api/project?name=&post=Post2` | 单个项目某一部分的全量数据（`post=all` 或**不传** = 全部部分） |
| POST | `/drama3/api/update` | 存设定 / 剧本 / 提示词（`post=all` 时设定同步写进每个部分） |
| POST | `/drama3/api/prompt/save` | 单独存提示词 |
| GET | `/drama3/api/media?path=` | 媒体文件，**支持 Range（206，可拖进度条）** |
| GET | `/drama3/api/asset/stat`、`/video/stat` | 按磁盘查资产图 / 视频是否就绪（节点重启后恢复显示用） |
| POST | `/drama3/api/asset/upload`、`/asset/replace`、`/asset/delete` | 资产图上传 / 替换 / 删除 |
| POST | `/drama3/api/focus` | **只把「当前项目」切过去，不弹面板**（技能建完工作流时调） |
| GET | `/drama3/api/latent/stat?project=` | 一采 latent 缓存统计：本项目 + 全部项目（段数 / 字节） |
| POST | `/drama3/api/latent/clear` | 清一采缓存：`{project:"剧名"}` 清一部，`{all:true}` 清全部 |

---

## 数据目录

全部在 ComfyUI 的 `output/` 下，跟技能共用同一份：

```
output/
├── _短剧设定.json            # 全局记忆（风格/画幅/像素/语言/蓝图名/自动开关）
└── <剧名>/
    ├── 剧本/                 # 每部分一套：做 Post2 不覆盖 Post1
    │   ├── Post1board.json   # 本部分 board（技能写，面板改）
    │   ├── Post1剧本.txt
    │   ├── Post2board.json
    │   └── Post2剧本.txt
    ├── 提示词/
    │   ├── Post1提示词.txt   # 一、资产提示词  二、视频提示词
    │   └── Post2提示词.txt
    ├── 工作流/               # PostN资产.json / PostN视频.json（同份也写进 ComfyUI workflows/）
    ├── 资产图/               # <资产名>.png —— 全剧共用
    └── 视频/                 # <PTxxExx>.mp4 —— 全剧共用
```

`config.json` 里的 `roots` 可以改成别的 output 根目录；`open_on_start` 控制 ComfyUI 启动时是否自动开面板（默认 `false`）。

---

## 开发/调试

- 后端：`__init__.py` 单文件，改完**要重启 ComfyUI**。
- 前端：`web/panel.html`（面板本体）+ `web/drama_panel.js`（顶部按钮 + iframe 覆盖层），改完 **Ctrl+F5**。
- 日志前缀 `[drama3]`，切项目、写文件、媒体请求都有行输出。

---

## License

MIT
