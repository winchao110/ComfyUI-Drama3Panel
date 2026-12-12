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
| 🎬 音频载入 | `DramaLoadAudio` | 按相对路径读 `output/<剧名>/音频/<人物>.wav` 当 `AUDIO` 输出，`start` / `end` 按秒裁一段（0 / 0 = 整段），给 H3 当参考音频（人物音色）；换文件按 mtime 自动重读 |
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

**人物卡在提示词下面还有一条「固定音色」**（2026-12-12 用户要求，只有 `kind=character` 有）：
整部剧共用的一条音色描述，存 board 的 `assets[].voicePrompt`，`提示词.txt` 里是人物块末尾那行 `固定音色：…`。
AutoDrama V3 写 H3 视频提示词时**整段照抄**进人物条（音色源头就这一条，视频段里那句是副本）。改它跟改提示词一样：输入停 0.9 秒自动存、失焦兜底、点「修改」立刻写盘。

**固定音色下面那一行是「声音」**（2026-12-12 用户要求）：给这个人物传一段干净人声（wav / mp3 / m4a / flac / ogg / aac，≤40MB），
落盘 `output/<剧名>/音频/<人物名>.<ext>`，board 里记 `assets[].voiceFile`，`提示词.txt` 里多一行 `音色音频：音频/<人物名>.wav`。
传完卡片上出现 **▶ 试听**（再点暂停）、文件名、**换声音**、**✕ 删除**；没传时只有一个「上传声音」按钮。

**传完声音下面是波形 + 起止时间**（2026-12-12 用户要求，做法参考太阳「多音频载入」的 trims）：
真实声波用 Web Audio 解码后画（峰值归一化），上面两条竖线 **绿=起点、蓝=终点**，按住拖动即可裁一段，
也可以直接在 **起 / 止** 两个输入框里填秒数（止留空 = 到结尾），点 **整段** 一键恢复。
区间存 board 的 `assets[].voiceStart` / `voiceEnd`（整段时两个字段都不写），`提示词.txt` 里那行变成
`音色音频：音频/李耀.wav 0.40-2.50`（只裁起点是 `0.40-`）。▶ 试听**只播选定这一段**（按秒裁 AudioBuffer 再播，不是 seek）；
拖动松手就存盘，失败会提示。

- **有音频 = 音色走音频**：AutoDrama V3 写 H3 提示词时不再抄 `voicePrompt`，改写 `角色音色完全参考<Audio N>，保留音色、音量、语速、尾音习惯，不直接复制原录音。`
  N = 本段 `refs` 里第几个「带音频的人物」（1 起，最多 3 路，蓝图只有 `ref_audio_0/1/2`）；
- **面板会当场改提示词**（2026-12-12）：上传 / 删除声音、手改提示词存盘时，面板按 board 的 `voiceFile`
  把每段人物条里那句音色就地改成 `<Audio N>`（有音频）或照抄 `voicePrompt`（没音频 / 第 4 路起），
  只动音色那一小段、`<Audio N>` 的 N 按 refs 重数，已经是目标写法就不动 —— 所以挂上声音立刻在视频提示词里生效，
  不用等技能重跑；画布上那张 H3 提示词卡仍是建图时写进去的，要重建一次画布才换。
- 建视频工作流时，脚本会为每个带音频的人物在最左边立一个 **🎬 音频载入**（`DramaLoadAudio`，`audio` 填 `<剧名>/音频/<文件>`，
  `start` / `end` 就是上面那两条竖线的秒数，0 / 0 = 整段；节点按这两秒真裁一段 AUDIO 出去），
  按同样顺序接进该段的参考音频口；音频文件换了内容，节点按 mtime 判脏会自动重读；
- 音频**全剧共用**：这一部剧所有部分的同名人物都指向同一个文件（上传/删除/改起止都会同步每一份 board）。
  换一段新录音时旧的起止秒数会被清掉（对不上新文件）。

### 视频页

按「第X部分」分组；「全部」模式下一部剧有几个部分就分几组（组标题就是「第一部分」「第二部分」…）。
每段视频下面就是这段的提示词，可改可存（写回这一段的「二、视频提示词」）。视频节点重启后仍显示（按磁盘 stat 轮询，不依赖内存）。

---

### 生成中照样能点 · 页面不再自动重绘（2026-12-12 用户反馈，两次）

工作流一跑起来，`output/<剧名>/` 的 mtime 每两秒就变一次（资产图、latent 陆续落盘），
面板的 2 秒轮询原本会跟着把资产卡**整片 innerHTML 重建**。用户正好在那一刻按「上传声音 / 换声音」，
click 就落到被换掉的旧节点上，浏览器不当点击处理 —— 表现就是「生图跑起来以后点了没反应」。

第一次试的是「互动期间压住重绘、停手后补绘」，用户实测生成中还是点不动（补绘照样会撞上点击）。
**最终按用户要求改成：视图一律不自动重绘，靠顶栏「刷新」按钮。**

- 轮询只做两件事：①项目多了 / 少了 → 只补 `#projSel` 下拉选项，不动当前视图；
  ②当前项目文件有变化 → 给**「刷新」按钮点亮小圆点**（`#refreshBtn.has-new`），
  鼠标悬停提示「磁盘上有新变化，点一下重新读取」。用户自己点才 `loadProject` 重绘，点完灯灭。
- 唯一还每 2 秒刷新的是「缓存统计」那一行文字（`loadLatentStat`），只改 `textContent`，不碰 DOM 结构。
- 技能 / 外部 `postMessage` 触发的刷新仍带 `silent`，走 `uiBusy()` 保护，不会在人正操作时抽走 DOM。
- 重绘前后**保留 `#stage` / 视频侧栏的滚动位置**；
- 「上传声音」找不到入口 / 浏览器拦了文件框时会直接 toast，不再静默失败。

代价：生成出来的新资产图 / 新分段**不会自己冒出来**，要点一下「刷新」（按钮上有小圆点提示）。

---

## HTTP 接口

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/drama3/ui` | 面板页面（iframe 用） |
| GET | `/drama3/api/projects` | 项目列表 + 画幅/像素枚举 + 蓝图列表 |
| GET | `/drama3/api/project?name=&post=Post2` | 单个项目某一部分的全量数据（`post=all` 或**不传** = 全部部分） |
| POST | `/drama3/api/update` | 存设定 / 剧本 / 提示词（`post=all` 时设定同步写进每个部分） |
| POST | `/drama3/api/prompt/save` | 单独存提示词：`kind` = `asset`（资产画面提示词）/ `voice`（人物固定音色 → `assets[].voicePrompt`）/ `segment`（视频段） |
| POST | `/drama3/api/asset/voice/upload` | 人物音色音频上传（multipart：`name`=剧名、`id`=资产 id、`file`）→ `output/<剧名>/音频/<人物名>.<ext>` + `assets[].voiceFile`，返回整包项目数据 |
| POST | `/drama3/api/asset/voice/delete` | 删掉人物音色音频（JSON：`name` / `id`）并清空 `voiceFile` |
| POST | `/drama3/api/asset/voice/trim` | 存音色音频的裁剪区间（JSON：`name` / `id` / `start` 起秒 / `end` 止秒或 `null` / `dur` 全长可选）→ 写所有部分 board 的 `assets[].voiceStart` / `voiceEnd` + 重写各份提示词 txt；`start=0 且 end=null` 等于整段，两个字段会被删掉 |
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
