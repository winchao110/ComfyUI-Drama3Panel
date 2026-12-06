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

## 三个节点

| 节点（显示名） | 类名 | 作用 |
|---|---|---|
| 🎬 短剧面板 | `Drama3Panel` | 执行时把面板弹出来，可指定/留空项目名；`open_panel=false` 只切项目不弹 |
| 🎬 资产图加载 | `DramaLoadAssetImage` | 按「剧名 + 资产名」直接读 `output/<剧名>/资产图/` 的图，**不用往 input/ 复制**，换图即生效 |
| 🎬 视频保存 | `DramaSaveVideo` | 把成片写到 `output/<剧名>/视频/<段id>.mp4`，同名覆盖，失败落 `视频/_未归档/` |

分类：`🎬 短剧`。

---

## 面板四个部分

### 本剧设定（剧本页顶部）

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

**改完立刻生效、跨项目记住**——技能开工前会读这套设定，不会自己拍默认值。
蓝图名支持宽容匹配（漏字、带 `.json`、多空格都能对上），下拉里列的是 `user/default/subgraphs/` 下的现有蓝图。

### 剧本页

分集剧本卡片，可直接改台词/场景描写，保存写回 `剧本.txt` + `board.json`。

### 资产页

人物 / 场景 / 物品筛选 + 资产图网格；**每张图下面就是这个资产的提示词**，改完写回 `提示词.txt` 的「一、资产提示词」和 `board.json`。支持换图、删图、上传。

### 视频页

按「第一部分 / 第二部分 …」分组，每段视频下面就是这段的提示词，可改可存（写回「二、视频提示词」）。视频节点重启后仍显示（按磁盘 stat 轮询，不依赖内存）。

---

## HTTP 接口

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/drama3/ui` | 面板页面（iframe 用） |
| GET | `/drama3/api/projects` | 项目列表 + 画幅/像素枚举 + 蓝图列表 |
| GET | `/drama3/api/project?name=` | 单个项目全量数据 |
| POST | `/drama3/api/update` | 存设定 / 剧本 / 提示词 |
| POST | `/drama3/api/prompt/save` | 单独存提示词 |
| GET | `/drama3/api/media?path=` | 媒体文件，**支持 Range（206，可拖进度条）** |
| GET | `/drama3/api/asset/stat`、`/video/stat` | 按磁盘查资产图 / 视频是否就绪（节点重启后恢复显示用） |
| POST | `/drama3/api/asset/upload`、`/asset/replace`、`/asset/delete` | 资产图上传 / 替换 / 删除 |
| POST | `/drama3/api/focus` | **只把「当前项目」切过去，不弹面板**（技能建完工作流时调） |

---

## 数据目录

全部在 ComfyUI 的 `output/` 下，跟技能共用同一份：

```
output/
├── _短剧设定.json          # 全局记忆（风格/画幅/像素/语言/蓝图名/自动开关）
└── <剧名>/
    ├── board.json          # 唯一输入（技能写，面板改）
    ├── 剧本.txt            # 分集剧本
    ├── 提示词.txt          # 一、资产提示词  二、视频提示词
    ├── 资产图/             # <资产名>.png
    ├── 视频/               # <段id>.mp4
    └── 工作流/             # 资产.json / 视频.json（同份工作流也写进 ComfyUI workflows/）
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
