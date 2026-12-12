"""ComfyUI-Drama3Panel —— 顶部「短剧」按钮 + 覆盖在 ComfyUI 之上的项目面板。

配合「AutoDrama V3」（别名：自动短剧V3）Agent 技能用：
    技能把项目写到 <ComfyUI>/output/<剧名>/ 下（board.json / 剧本.txt / 提示词.txt /
    资产图/ / 视频/），这个面板每 2 秒读一次目录，技能一建项目，面板里就有。

三个页签：
    剧本 —— 本剧设定（风格 / 资产宽高比 / 分辨率 / 视频宽高比 / 分辨率）+ 分集剧本卡片
    资产 —— 人物 / 场景 / 物品筛选 + 资产图网格，**每张图下面就是这个资产的提示词**
            （直接读 提示词.txt 的「一、资产提示词」小节，改完写回 txt + board.json）；
            人物卡在提示词下面还有一条**固定音色**（存 assets[].voicePrompt，
            txt 里是人物块末尾那行「固定音色：…」，技能写 H3 视频提示词时整段照抄）；
            固定音色下面还有一行**音色音频**（上传 / 试听，存 assets[].voiceFile + 音频/<人物>.wav，
            有音频的人物，技能写提示词改用 `<Audio N>`、建视频工作流时接成参考音频）；
            音频下面是**波形 + 两条竖线**（绿=起 / 蓝=止，可拖可手输秒数），
            区间存 assets[].voiceStart / voiceEnd，脚本建图时写进音频节点的 start / end
    视频 —— 第一部分 / 第二部分 … 分组，每段视频下面就是这段的提示词
            （读 提示词.txt 的「二、视频提示词」小节，同样可改可存）

节点：
    「🎬 短剧面板」执行时会让前端把面板弹出来（所以它既是个节点，也是个入口）。
    「🎬 AV Latent 保存 / 读取」见 av_latent_io.py：两段式跑法（一采存盘 → 二采读取放大）。
"""

from __future__ import annotations

import json
import os
import re
import time
import shutil
import hashlib
import mimetypes

from urllib.parse import quote

from aiohttp import web

import folder_paths
from server import PromptServer

BASE = folder_paths.base_path                     # .../ComfyUI
NODE_DIR = os.path.dirname(os.path.abspath(__file__))

WEB_DIRECTORY = "./web"

DEFAULT_ROOT = os.path.join(BASE, "output")      # 项目就在 ComfyUI 的 output/<剧名>
# 素材库默认放到 input 下（用户 2026-12-07 要求）：这个文件夹可以直接手动拷图进去，
# 然后在素材库页面点「刷新」就能看到。**具体路径可以在素材库左下角「⚙ 设置」里改**，
# 改过的值存在 library_config.json（本机配置，不进仓库）。
DEFAULT_LIB_DIR = os.path.join(BASE, "input", "_短剧素材库")
LIB_DIR = DEFAULT_LIB_DIR
LIB_DIR_LABEL = ""          # 待 _load_library_config 里按实际路径算出来
LIB_CONF = os.path.join(NODE_DIR, "library_config.json")
# 老位置（output 下）：第一次用默认路径时自动把里面的素材搬过来，别让已有的库凭空消失
LIB_DIR_LEGACY = os.path.join(DEFAULT_ROOT, "_短剧素材库")


# --------------------------------------------------------------------------- #
# 实例归属判定
#
# 坑（用户 2026-12-07 报的 bug）：插件目录经常被整个拷到另一个 ComfyUI 下，
# 而 config.json / library_config.json 里存的是**绝对路径**（如
# F:/ComfyUI-xxx/ComfyUI/output）。拷过去以后面板照样按这份路径去列项目，
# 于是新装的 ComfyUI 打开短剧面板，看到的还是旧 ComfyUI 的剧。
#
# 判定办法：把路径往上找，看它落在哪个「带 custom_nodes 的 ComfyUI 根」里；
# 那个根不是当前 BASE，就是别的实例的目录 —— 一律不认，回落到本实例的默认路径。
# 普通外部文件夹（D:\短剧项目 这种）往上找不到 ComfyUI 根，照常保留。
# --------------------------------------------------------------------------- #
def _comfy_root_of(path: str) -> str:
    """path 往上最近的 ComfyUI 根目录；不是 ComfyUI 里的路径返回空串。"""
    try:
        cur = os.path.abspath(path)
    except (OSError, ValueError):
        return ""
    for _ in range(6):
        try:
            if os.path.isdir(os.path.join(cur, "custom_nodes")) and (
                    os.path.isfile(os.path.join(cur, "main.py"))
                    or os.path.isfile(os.path.join(cur, "folder_paths.py"))):
                return cur
        except OSError:
            pass
        parent = os.path.dirname(cur)
        if not parent or parent == cur:
            break
        cur = parent
    return ""


def _is_foreign_path(path: str) -> bool:
    """True = 这个绝对路径属于别的 ComfyUI 实例（不是本实例）。"""
    root = _comfy_root_of(path)
    if not root:
        return False
    return os.path.normcase(root) != os.path.normcase(os.path.abspath(BASE))


def _same_instance(mark: str) -> bool:
    """配置里记的实例标记（BASE）是否就是当前实例。

    老配置没有这个字段 → 当 True，交给 _is_foreign_path 逐条兜底。
    """
    mark = str(mark or "").strip()
    if not mark:
        return True
    try:
        return os.path.normcase(os.path.abspath(mark)) == os.path.normcase(os.path.abspath(BASE))
    except (OSError, ValueError):
        return False


def _lib_label(path: str) -> str:
    """路径的显示文案：ComfyUI 目录内的说成 `ComfyUI\\input\\xxx`，目录外的直接给绝对路径。"""
    try:
        base = os.path.abspath(BASE)
        p = os.path.abspath(path)
        rel = os.path.relpath(p, base)
        if not rel.startswith(".."):
            return "ComfyUI\\" + rel.replace("/", "\\")
    except Exception:  # noqa: BLE001
        pass
    return str(path)


def _load_library_config():
    """启动时读用户自定义的素材库路径；没配过或读不出来就用默认的 input 下那个。"""
    global LIB_DIR, LIB_DIR_LABEL
    LIB_DIR = DEFAULT_LIB_DIR
    try:
        if os.path.isfile(LIB_CONF):
            with open(LIB_CONF, encoding="utf-8") as fh:
                data = json.load(fh) or {}
            root = str(data.get("root") or "").strip()
            if root:
                p = os.path.abspath(os.path.expandvars(os.path.expanduser(root)))
                host = str(data.get("base") or "").strip()
                known_here = bool(host) and _same_instance(host)      # 本实例设置时写的
                elsewhere = bool(host) and not known_here             # 跟着插件目录拷过来的
                # elsewhere：整份配置都不是本实例的 → 不认；
                # 没有 base 的老配置：路径落在别的 ComfyUI 里也不认；
                # known_here（本实例里亲手设过）：完全信任，允许指向外部/共享目录
                if elsewhere or (not known_here and _is_foreign_path(p)):
                    print(f"[drama3][素材库] 忽略别的 ComfyUI 的素材库路径 {p}，改用 {DEFAULT_LIB_DIR}")
                    _save_library_config(DEFAULT_LIB_DIR)
                else:
                    LIB_DIR = p
    except Exception as exc:  # noqa: BLE001
        print(f"[drama3][素材库] 读 library_config.json 失败，用默认路径：{exc}")
    LIB_DIR_LABEL = _lib_label(LIB_DIR)


def _save_library_config(path: str):
    """把自定义路径写盘（默认路径就存空串，表示"跟着默认走"）。

    base 记的是当前 ComfyUI 的根目录：这份文件跟着插件目录被拷到另一个 ComfyUI 时，
    里面的绝对路径就不该再生效（见 _is_foreign_path）。
    """
    root = "" if os.path.abspath(path) == os.path.abspath(DEFAULT_LIB_DIR) else os.path.abspath(path)
    tmp = LIB_CONF + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"root": root, "base": os.path.abspath(BASE)}, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, LIB_CONF)


_load_library_config()
# 多图载入节点「点 + 上传」的落点。
# ① 不进素材库分类（用户 2026-12-06 要求：节点加载的图别污染人物/场景/道具）；
# ② 放 input 下、**不放 output**（用户 2026-12-07 要求）——output 只该留真正生成的结果，
#    参考图混在里面几天就把目录堆满。input 是 ComfyUI 自带 LoadImage 读图的地方，
#    本质一样：载入用，不当成品。
DRMI_DIR = os.path.join(BASE, "input", "_多图载入上传")
DRMI_DIR_LEGACY = os.path.join(DEFAULT_ROOT, "_多图载入上传")   # 老位置，用到时自动搬走
_drmi_migrated = False
_drmi_hash_cache: dict = {}
DEFAULT_CATS = ("人物", "场景", "道具", "其他")
# 资产类型 → 素材库分类：定死，从资产入库时不认前端传的分类，
# 人物一定进「人物」、场景进「场景」、道具进「道具」，剩下的一律「其他」
LIB_CAT_BY_KIND = {"character": "人物", "scene": "场景", "prop": "道具"}

KIND_LABEL = {"character": "人物", "scene": "场景", "prop": "物品"}

# 面板里可以改、但技能会用到的默认设定（板子里没有、也没有记忆文件时才按这个显示）
DEFAULT_SETTINGS = {
    "assetRatio": "4:3 (Standard)",
    "assetMP": "1.5MP",
    "videoRatio": "9:16 (Portrait Widescreen)",
    "videoMP": "0.8MP",
    # 提示词语言：zh = 中文，en = 英文（技能按这个决定写哪种提示词）
    "assetLang": "zh",
    "videoLang": "zh",
    # 用哪份蓝图建图（ComfyUI user/default/subgraphs 里的名字，不带 .json）
    "assetBlueprint": "MossImage生图默认",
    "videoBlueprint": "MinimaxH3参考生视频默认",
    # 二采（两段式）：一采每段只存 latent，二采读同一份 latent 放大出片
    "useSecondPass": False,
    "autoSecondPass": False,
    "firstPassBlueprint": "MinimaxH3star7一采",
    "secondPassBlueprint": "MinimaxH3star7二采",
    "firstPassMP": 0.4,
    "secondPassMP": 0.8,
    "secondPassSteps": 2,
    "refineStrength": 0.3,
}

# 全局「上次用的设定」：用户在任何项目里改过设定，就记在这里，
# 下次新建项目默认按这套填（不是写死的默认值，用户 2026-12-04 明确要求）。
PREFS_NAME = "_短剧设定.json"
PREFS_KEYS = ("assetRatio", "assetMP", "videoRatio", "videoMP",
              "assetLang", "videoLang", "assetBlueprint", "videoBlueprint",
              "useSecondPass", "autoSecondPass", "firstPassBlueprint", "secondPassBlueprint",
              "firstPassMP", "secondPassMP", "secondPassSteps", "refineStrength")
LANG_KEYS = ("assetLang", "videoLang")
LANG_CHOICES = ("zh", "en")
# 蓝图名：用户可能连着 .json 一起抄进来，统一去掉扩展名
BP_KEYS = ("assetBlueprint", "videoBlueprint", "firstPassBlueprint", "secondPassBlueprint")
# 布尔开关 / 数值范围（二采那几项）
BOOL_KEYS = ("useSecondPass", "autoSecondPass")
NUM_KEYS = {"firstPassMP": (0.05, 4.0), "secondPassMP": (0.1, 8.0),
            "secondPassSteps": (1, 12), "refineStrength": (0.0, 1.0)}
# 一采 latent 缓存目录名（相对 output/<剧名>/）
LATENT_DIR = "latent"


def _prefs_path() -> str:
    return os.path.join(DEFAULT_ROOT, PREFS_NAME)


def _clean_settings(src: dict) -> dict:
    """只留认识的键：布尔只收真假、数值夹到合理区间、语言只认 zh / en、蓝图名去 .json。"""
    out = {}
    for k, v in (src or {}).items():
        if k not in PREFS_KEYS:
            continue
        # 布尔开关：前端会给 true/false，手改 board 可能是 1/0/"1"/"true"
        if k in BOOL_KEYS:
            if isinstance(v, bool):
                out[k] = v
            elif isinstance(v, (int, float)):
                out[k] = bool(v)
            elif isinstance(v, str) and v.strip().lower() in ("1", "0", "true", "false", "on", "off"):
                out[k] = v.strip().lower() in ("1", "true", "on")
            continue
        # 数值：分辨率 / 步数 / 精修强度，超范围直接夹住，别把工作流写坏
        if k in NUM_KEYS:
            try:
                num = float(v)
            except (TypeError, ValueError):
                continue
            lo, hi = NUM_KEYS[k]
            num = max(lo, min(hi, num))
            out[k] = int(round(num)) if k == "secondPassSteps" else round(num, 4)
            continue
        if not isinstance(v, str) or not v.strip():
            continue
        val = v.strip()
        if k in LANG_KEYS and val not in LANG_CHOICES:
            continue
        if k in BP_KEYS and val.lower().endswith(".json"):
            val = val[:-5].strip()
        if not val:
            continue
        out[k] = val
    return out


def _clean_auto(src) -> dict:
    """自动开关只认 asset / video 两个布尔；缺失一律 False。"""
    out = {"asset": False, "video": False}
    if isinstance(src, dict):
        for k in ("asset", "video"):
            out[k] = bool(src.get(k))
    return out


def load_prefs() -> dict:
    """读全局记忆。文件没有/坏了都当空，绝不抛异常。

    自动开关也是「用户上次设定」的一部分，跟画幅/语言/蓝圖/风格存在同一个文件里。
    这样新项目直接读全局就够了，**不需要去翻任何旧项目的 board.json**。
    """
    try:
        data = _read_json(_prefs_path())
    except Exception:  # noqa: BLE001
        data = {}
    if not isinstance(data, dict):
        data = {}
    # 不管文件在不在，都保证这三个键齐全：调用方（save_prefs）会直接取
    data["settings"] = _clean_settings(data.get("settings") or {})
    data["auto"] = _clean_auto(data.get("auto"))
    if not isinstance(data.get("style"), str):
        data["style"] = ""
    return data


def save_prefs(style=None, settings=None, auto=None, source="") -> dict:
    """把用户这次的设定记成「下次的默认值」。只收认识的键。"""
    cur = load_prefs()
    st = dict(cur.get("settings") or {})
    st.update(_clean_settings(settings or {}))
    if isinstance(style, str) and style.strip():
        cur["style"] = style.strip()
    if auto is not None:
        cur["auto"] = _clean_auto(auto)
    cur["settings"] = st
    cur["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    if source:
        cur["from"] = source
    try:
        os.makedirs(DEFAULT_ROOT, exist_ok=True)
        tmp = _prefs_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(cur, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, _prefs_path())
    except OSError as err:
        print(f"[drama3] 设定记忆写不进去：{err}")
    print(f"[drama3][偏好] 存全局 auto={cur['auto']} settings={st} source={source}")
    return cur

RATIO_CHOICES = [
    "1:1 (Square)", "4:3 (Standard)", "3:2 (Photo)", "16:9 (Widescreen)",
    "21:9 (Cinematic)", "3:4 (Portrait)", "2:3 (Portrait)", "9:16 (Portrait)",
]
MP_CHOICES = ["0.5MP", "0.8MP", "1.0MP", "1.5MP", "2.0MP", "2.5MP", "4.0MP"]


# --------------------------------------------------------------------------- #
# 配置：项目根目录（可以放多个）
# --------------------------------------------------------------------------- #
def _config_path() -> str:
    return os.path.join(NODE_DIR, "config.json")


def load_config() -> dict:
    """读项目根目录配置，并且**只认本实例的路径**。

    config.json 里是绝对路径，插件目录被拷到另一个 ComfyUI 时这份文件也会跟着过去。
    所以这里逐条校验：落在别的 ComfyUI 实例里的根一律丢掉（回落到本实例的 output），
    发现是拷贝残留就顺手把 config.json 改成本实例的配置，下次不再踩。
    """
    cfg = {"roots": [DEFAULT_ROOT], "open_on_start": False}
    path = _config_path()
    if not os.path.isfile(path):
        return cfg
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:  # noqa: BLE001 —— 配置坏了不能让面板起不来
        return cfg
    if not isinstance(data, dict):
        return cfg

    cfg["open_on_start"] = bool(data.get("open_on_start"))
    host = str(data.get("hostBase") or "").strip()
    known_here = bool(host) and _same_instance(host)     # 这份配置就是本实例写的
    elsewhere = bool(host) and not known_here            # 从别的 ComfyUI 拷过来的
    keep, dropped = [], []
    for r in data.get("roots") or []:
        if not (isinstance(r, str) and r.strip()):
            continue
        try:
            ap = os.path.abspath(os.path.expandvars(os.path.expanduser(r)))
        except (OSError, ValueError):
            continue
        if elsewhere:
            dropped.append(ap)                            # 整份配置不是本实例的 → 一条都不认
        elif not known_here and _is_foreign_path(ap):
            dropped.append(ap)                            # 老配置（无标记）且落在别的实例里
        else:
            keep.append(ap)
    if keep:
        cfg["roots"] = keep
    if dropped:
        print(f"[drama3][配置] 忽略不属于本 ComfyUI（{BASE}）的项目根：{dropped}")
        save_config({"roots": cfg["roots"], "open_on_start": cfg["open_on_start"]})
    return cfg


def save_config(cfg: dict) -> None:
    """写配置。hostBase 记下这份配置属于哪个 ComfyUI 实例，拷到别处就不再生效。"""
    try:
        os.makedirs(NODE_DIR, exist_ok=True)
        out = dict(cfg or {})
        out["hostBase"] = os.path.abspath(BASE)
        with open(_config_path(), "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=1)
    except Exception:  # noqa: BLE001
        pass


def roots() -> list:
    out, seen = [], set()
    for r in list(load_config()["roots"]) + [DEFAULT_ROOT]:
        if not os.path.isdir(r):
            continue
        key = os.path.normcase(os.path.abspath(r))
        if key in seen:
            continue
        seen.add(key)
        out.append(os.path.abspath(r))
    return out


# --------------------------------------------------------------------------- #
# 项目读取
# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# 项目目录布局：一个项目 = 一部剧；剧里可以有多个「部分」（Post1 / Post2 …）
#
#   <剧名>/
#     剧本/Post1剧本.txt       剧本/Post1board.json
#     剧本/Post2剧本.txt       剧本/Post2board.json
#     提示词/Post1提示词.txt    提示词/Post2提示词.txt
#     工作流/Post1资产.json     工作流/Post1视频.json
#     资产图/  视频/            ← 全部共用的素材，视频名里已带 PTxxExx 部分号
#
# 老项目（根下 board.json / 剧本.txt / 提示词.txt / 工作流/资产.json）照旧能读，
# 一律当成 Post1 —— 用户 2026-12-06 改结构时定下的兼容策略：先能读，再迁移。
# --------------------------------------------------------------------------- #
_SCRIPT_DIR = "剧本"
_PROMPT_DIR = "提示词"
_WF_DIR = "工作流"
_POST_RE = re.compile(r"^post\s*(\d+)$", re.I)
_POST_BOARD_RE = re.compile(r"^(post\s*\d+)board\.json$", re.I)
# 「这一部分存在」的其他证据：剧本 txt / 提示词 txt / 工作流 json。
# 认得多一点是为了「从别处拷过来的项目」——只拷了剧本没拷 board.json 也能列出来，
# 用户 2026-12-07 明确要求宽松识别：放进本 output、格式对得上就得能读。
_POST_FILE_RES = (
    _POST_BOARD_RE,
    re.compile(r"^(post\s*\d+)剧本\.(txt|md)$", re.I),
    re.compile(r"^(post\s*\d+)提示词\.txt$", re.I),
    re.compile(r"^(post\s*\d+)(资产|视频)\.json$", re.I),
)
# 老布局（文件直接放项目根）的识别依据
_LEGACY_ROOT_FILES = ("board.json", "剧本.txt", "剧本.md", "提示词.txt")

SCRIPT_TXT = "剧本.txt"
PROMPT_TXT = "提示词.txt"


def post_name(no) -> str:
    """部分号 -> 目录里的写法：1 -> Post1。"""
    return f"Post{max(1, int(no or 1))}"


def post_no(name) -> int:
    """Post2 / post2 / 2 -> 2；认不出 -> 0。"""
    txt = str(name or "").strip()
    if txt.isdigit():
        return int(txt)
    m = _POST_RE.match(txt)
    return int(m.group(1)) if m else 0


def _post_label(no) -> str:
    """1 -> 第一部分，2 -> 第二部分（面板剧本页签的标题）。"""
    n = max(1, int(no or 1))
    return "第一部分" if n == 1 else f"第{_cn(n)}部分"


_ALL_POST_TOKENS = ("all", "全部", "全剧", "*")


def _is_all_post(post) -> bool:
    """post 传 all / 全部 / 全剧 / * -> 整部剧；空串和 0 不算（写接口里空 = 最后一部分）。"""
    return str(post or "").strip().lower() in _ALL_POST_TOKENS


def _read_board_safe(path: str) -> dict:
    try:
        data = _read_json(path)
    except Exception:  # noqa: BLE001
        return {}
    return data if isinstance(data, dict) else {}


def _first(pdir: str, names) -> str:
    """按顺序找第一个存在的；都不存在就返回第一个候选路径（写盘时用）。"""
    for n in names:
        p = os.path.join(pdir, n)
        if os.path.isfile(p):
            return p
    return os.path.join(pdir, names[0])


class PostPaths:
    """某一个「部分」用到的全部文件路径。老布局自动映射成 Post1。"""

    def __init__(self, pdir: str, post: str = ""):
        self.pdir = pdir
        no = post_no(post) or 1
        self.post = post_name(no)
        self.no = no
        sub_board = os.path.join(pdir, _SCRIPT_DIR, f"{self.post}board.json")
        root_board = os.path.join(pdir, "board.json")
        # 老布局：根下有 board.json、没有 剧本/PostNboard.json，且是第 1 部分
        self.legacy = (not os.path.isfile(sub_board)) and os.path.isfile(root_board) and no == 1
        if self.legacy:
            self.board = root_board
            self.script = _first(pdir, ("剧本.txt", "剧本.md"))
            self.prompt = _first(pdir, ("提示词.txt", "资产提示词.md"))
            self.wf_asset = _first(pdir, (os.path.join(_WF_DIR, "资产.json"),))
            self.wf_video = _first(pdir, (os.path.join(_WF_DIR, "视频.json"),))
        else:
            self.board = sub_board
            self.script = os.path.join(pdir, _SCRIPT_DIR, f"{self.post}剧本.txt")
            self.prompt = os.path.join(pdir, _PROMPT_DIR, f"{self.post}提示词.txt")
            self.wf_asset = os.path.join(pdir, _WF_DIR, f"{self.post}资产.json")
            self.wf_video = os.path.join(pdir, _WF_DIR, f"{self.post}视频.json")

    def ensure_dirs(self) -> None:
        for d in (_SCRIPT_DIR, _PROMPT_DIR, _WF_DIR):
            os.makedirs(os.path.join(self.pdir, d), exist_ok=True)

    def __repr__(self) -> str:  # 排错用
        return f"<PostPaths {self.post} board={self.board}>"


def list_posts(pdir: str) -> list:
    """这部剧有哪几个部分（[1, 2, …]）。

    宽松识别（用户 2026-12-07 要求：从别处拷来的项目，格式一致就该读得出来）：
    剧本 / 提示词 / 工作流 三个目录里，只要出现 PostN 的 board、剧本、提示词、
    资产工作流、视频工作流任一个文件，就算有这一部分 —— 不要求 board.json 齐全。
    老布局（文件直接放项目根）算 1 个部分。
    """
    out = set()
    for sub in (_SCRIPT_DIR, _PROMPT_DIR, _WF_DIR):
        d = os.path.join(pdir, sub)
        if not os.path.isdir(d):
            continue
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for f in names:
            for rx in _POST_FILE_RES:
                m = rx.match(f)
                if m:
                    no = post_no(m.group(1))
                    if no:
                        out.add(no)
                    break
    if not out and any(os.path.isfile(os.path.join(pdir, f)) for f in _LEGACY_ROOT_FILES):
        out.add(1)
    return sorted(out)


def _board_post(bpath: str) -> str:
    """board 文件路径 -> 部分名：…/Post2board.json -> Post2（老布局 board.json -> 空）。"""
    m = _POST_RE.match(os.path.basename(bpath or "").replace("board.json", ""))
    return post_name(m.group(1)) if m else ""


def _load_all_boards(pdir: str) -> list:
    """这部剧所有部分的 board：[(路径, board), …]。资产共用时要一起改。"""
    out = []
    for n in (list_posts(pdir) or [1]):
        bpath = PostPaths(pdir, post_name(n)).board
        try:
            out.append((bpath, _read_json(bpath)))
        except Exception:  # noqa: BLE001
            continue
    return out


def _has_media(d: str, exts) -> bool:
    """这个目录里有没有指定扩展名的文件（只看一层）。"""
    try:
        for f in os.listdir(d):
            if os.path.splitext(f)[1].lower() in exts and os.path.isfile(os.path.join(d, f)):
                return True
    except OSError:
        pass
    return False


def _is_project(path: str) -> bool:
    """这个目录算不算一个短剧项目（宽松判定）。

    除了「有 PostN 的剧本/提示词/工作流」以外，只要目录里有 资产图/ 的图、
    或者 视频/ 的片子，也算 —— 用户从别处拷项目过来、board.json 漏拷一个，
    也不至于在面板里凭空消失（用户 2026-12-07 明确要求宽松）。
    素材库、画布缓存这类目录没有这些结构，不会被误认。
    """
    if list_posts(path):
        return True
    adir = os.path.join(path, "资产图")
    if os.path.isdir(adir) and _has_media(adir, _IMG_EXT):
        return True
    vdir = os.path.join(path, "视频")
    if os.path.isdir(vdir) and _has_media(vdir, (".mp4", ".webm", ".mov", ".mkv")):
        return True
    return False


def _proj_stamp(pdir: str) -> float:
    """项目「最近变动时间」= 目录 mtime 与关键文件 mtime 的最大值。

    Windows 下原地覆盖同名文件（上传替换资产图、重跑出图）不会改目录 mtime，
    只看目录会让面板轮询以为项目没变，图也不刷新。
    """
    best = 0.0
    try:
        best = os.path.getmtime(pdir)
    except OSError:
        pass
    paths = []
    # 每个部分的 board / 剧本 / 提示词 / 工作流都要算进来（改的是 Post2 也得刷新）
    for no in list_posts(pdir) or [1]:
        pp = PostPaths(pdir, post_name(no))
        paths += [pp.board, pp.script, pp.prompt, pp.wf_asset, pp.wf_video]
    paths += [os.path.join(pdir, f) for f in ("board.json", "提示词.txt", "资产提示词.md")]
    paths += [p for _no, p in _episode_files(pdir)]
    for sub in ("资产图", "视频", "音频"):
        d = os.path.join(pdir, sub)
        if not os.path.isdir(d):
            continue
        try:
            for f in os.listdir(d):
                fp = os.path.join(d, f)
                if os.path.isfile(fp):
                    paths.append(fp)
        except OSError:
            continue
    for p in paths:
        try:
            best = max(best, os.path.getmtime(p))
        except OSError:
            continue
    return best


def list_projects() -> list:
    items = []
    seen = set()
    for root in roots():
        try:
            names = sorted(os.listdir(root))
        except OSError:
            continue
        for name in names:
            p = os.path.join(root, name)
            if not os.path.isdir(p) or not _is_project(p):
                continue
            real = os.path.realpath(p)
            if real in seen:
                continue
            seen.add(real)
            assets, segs, eps, vids = 0, 0, 0, 0
            post_list = list_posts(p)
            asset_names = set()
            for no in post_list or [1]:
                try:
                    board = _read_json(PostPaths(p, post_name(no)).board)
                except Exception:  # noqa: BLE001
                    continue
                for a in (board.get("assets") or []):
                    asset_names.add(a.get("name") or a.get("id"))
                segs += len(board.get("segments") or [])
            assets = len(asset_names)
            eps = len(_episode_files(p))
            vdir = os.path.join(p, "视频")
            if os.path.isdir(vdir):
                vids = sum(1 for f in os.listdir(vdir) if f.lower().endswith((".mp4", ".webm")))
            items.append({
                "name": name,
                "root": root,
                "mtime": _proj_stamp(p),
                "assets": assets,
                "segments": segs,
                "episodes": eps,
                "videos": vids,
                "posts": len(post_list) or 1,
            })
    items.sort(key=lambda x: x.get("mtime") or 0, reverse=True)
    return items


def _read_json(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _read_text(path: str) -> str:
    if not os.path.isfile(path):
        return ""
    for enc in ("utf-8", "utf-8-sig", "gbk"):
        try:
            with open(path, "r", encoding=enc) as fh:
                return fh.read()
        except UnicodeDecodeError:
            continue
    return ""


def _prompt_text(path: str) -> str:
    """提示词全文：一个部分一份（`提示词/Post1提示词.txt`），老项目回退 资产提示词.md。"""
    text = _read_text(path)
    if text.strip():
        return text
    if os.path.basename(path) == PROMPT_TXT:
        return _read_text(os.path.join(os.path.dirname(path), "资产提示词.md"))
    return ""


def _episode_files(project_dir: str) -> list:
    """这部剧的剧本文件，按部分号排，返回 [(no, path)]。

    新布局：`剧本/Post1剧本.txt`；老布局：根下 `剧本.txt` / `剧本_02.txt`（技能早期写 .md 也认）。
    """
    out = []
    if not os.path.isdir(project_dir):
        return out
    d = os.path.join(project_dir, _SCRIPT_DIR)
    if os.path.isdir(d):
        try:
            for f in os.listdir(d):
                m = re.match(r"^(post\s*\d+)剧本\.(txt|md)$", f.lower())
                if m:
                    out.append((post_no(m.group(1)), os.path.join(d, f)))
        except OSError:
            pass
    try:
        root_names = os.listdir(project_dir)
    except OSError:
        root_names = []
    for f in root_names:
        low = f.lower()
        if not low.startswith("剧本") or not low.endswith((".txt", ".md")):
            continue
        tail = os.path.splitext(f)[0][2:].strip("_- .")
        no = 1
        if tail.isdigit():
            no = int(tail)
        out.append((no, os.path.join(project_dir, f)))
    out.sort(key=lambda x: x[0])
    return out


def find_project(name: str) -> str:
    """按剧名找到项目目录；不允许跳出配置的根目录。"""
    if not name:
        raise FileNotFoundError("没给剧名")
    safe = os.path.basename(name.strip())
    for root in roots():
        p = os.path.join(root, safe)
        if os.path.isdir(p) and _is_project(p):
            return p
    raise FileNotFoundError(f"没找到短剧项目「{safe}」")


_lib_migrated = False


def _migrate_library_once():
    """素材库从 output 搬到 input 后，老库里的素材一次性搬过来（只搬一次，新位置已有内容就不动）。"""
    global _lib_migrated
    if _lib_migrated:
        return
    _lib_migrated = True
    try:
        # 用户自己改过路径就别乱搬，只在默认路径上做这次一次性搬迁
        if os.path.abspath(LIB_DIR) != os.path.abspath(DEFAULT_LIB_DIR):
            return
        has_new = os.path.isdir(LIB_DIR) and os.listdir(LIB_DIR)
        if has_new or not os.path.isdir(LIB_DIR_LEGACY):
            return
        os.makedirs(LIB_DIR, exist_ok=True)
        moved = 0
        for fn in os.listdir(LIB_DIR_LEGACY):
            src = os.path.join(LIB_DIR_LEGACY, fn)
            dst = os.path.join(LIB_DIR, fn)
            if os.path.exists(dst):
                continue
            shutil.move(src, dst)
            moved += 1
        if not os.listdir(LIB_DIR_LEGACY):
            os.rmdir(LIB_DIR_LEGACY)
        print(f"[drama3][素材库] 素材库换到 input 下：老目录搬过来 {moved} 项 -> {LIB_DIR}")
    except Exception as exc:
        print(f"[drama3][素材库] 老素材库搬迁失败（不影响使用）：{exc}")


def _library_root() -> str:
    """素材库根目录，首次访问时自动建出来。"""
    _migrate_library_once()
    os.makedirs(LIB_DIR, exist_ok=True)
    return LIB_DIR


def _library_sweep_root() -> int:
    """手动拷到素材库根目录的散图，自动归到「其他」分类（否则列表只扫分类子目录，看不到）。

    只动图片文件，categories.json 和各个分类文件夹不碰。
    """
    moved = 0
    try:
        root = _library_root()
        for fn in os.listdir(root):
            p = os.path.join(root, fn)
            if not os.path.isfile(p):
                continue
            if os.path.splitext(fn)[1].lower() not in _IMG_EXT:
                continue
            dst_dir = os.path.join(root, "其他")
            os.makedirs(dst_dir, exist_ok=True)
            dst = os.path.join(dst_dir, fn)
            if os.path.exists(dst):
                continue
            shutil.move(p, dst)
            moved += 1
        if moved:
            print(f"[drama3][素材库] 根目录散图归到「其他」：{moved} 张")
    except Exception as exc:  # noqa: BLE001
        print(f"[drama3][素材库] 根目录散图整理失败：{exc}")
    return moved


def _library_categories() -> list:
    cats = list(DEFAULT_CATS)
    meta = os.path.join(LIB_DIR, "categories.json")
    if os.path.isfile(meta):
        try:
            with open(meta, encoding="utf-8") as fh:
                for c in (json.load(fh).get("categories") or []):
                    if isinstance(c, str) and c and c not in cats:
                        cats.append(c)
        except Exception:
            pass
    return cats


def _library_file(rel: str) -> str:
    """素材库相对路径（分类/文件名）→ 绝对路径，越界直接拒。"""
    path = _safe_child(_library_root(), rel)
    if not os.path.isfile(path):
        raise FileNotFoundError(f"素材不在：{rel}")
    return path


# 提示词：每个分类文件夹里放一个「提示词」子文件夹，文本名与素材同名
LIB_PROMPT_DIR = "提示词"


def _prompt_txt_path(cat_folder: str, stem: str) -> str:
    return _safe_child(cat_folder, f"{LIB_PROMPT_DIR}/{stem}.txt")


def _read_prompt(cat_folder: str, stem: str) -> str:
    try:
        p = _prompt_txt_path(cat_folder, stem)
    except Exception:  # noqa: BLE001
        return ""
    if not os.path.isfile(p):
        return ""
    try:
        with open(p, encoding="utf-8") as fh:
            return fh.read().rstrip("\r\n")
    except Exception as err:  # noqa: BLE001
        print(f"[drama3][素材库] 读提示词失败 {p}: {err}")
        return ""


def _write_prompt(cat_folder: str, stem: str, text: str) -> str:
    """写提示词 txt；文本为空就把 txt 删掉（不留空文件）。"""
    text = (text or "").strip()
    p = _prompt_txt_path(cat_folder, stem)
    if not text:
        if os.path.isfile(p):
            try:
                os.remove(p)
            except Exception as err:  # noqa: BLE001
                print(f"[drama3][素材库] 删提示词失败 {p}: {err}")
        return ""
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".writing"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text + "\n")
    os.replace(tmp, p)
    print(f"[drama3][素材库] 提示词已写 {p}（{len(text)} 字）")
    return text


def _library_item(rel: str, cat: str, name: str, st, with_prompt: bool = True) -> dict:
    cat_folder = os.path.join(_library_root(), cat)
    stem = os.path.splitext(name)[0]
    item = {
        "rel": rel, "cat": cat, "name": name, "stem": stem,
        "url": f"/drama3/api/library/media?path={quote(rel)}",
        "size": st.st_size, "mtime": int(st.st_mtime * 1000),
    }
    if with_prompt:
        item["prompt"] = _read_prompt(cat_folder, stem)
        item["hasPrompt"] = os.path.isfile(_prompt_txt_path(cat_folder, stem))
    return item


def _file_sha1(path: str) -> str:
    """文件内容的 sha1（按 大小+mtime 缓存，同一个文件不重复算）。"""
    try:
        st = os.stat(path)
    except OSError:
        return ""
    hit = _drmi_hash_cache.get(path)
    if hit and hit[0] == st.st_size and hit[1] == st.st_mtime_ns:
        return hit[2]
    h = hashlib.sha1()
    try:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
    except OSError:
        return ""
    sha = h.hexdigest()
    _drmi_hash_cache[path] = (st.st_size, st.st_mtime_ns, sha)
    return sha


def _drmi_find_same(blob: bytes) -> str:
    """上传目录里已有内容完全一样的图 → 返回它的文件名，调用方直接复用、不再落盘。

    同一张参考图反复往节点里加（或换台机器重新加一遍）不会再生成 -2 -3 的副本。
    """
    if not os.path.isdir(DRMI_DIR):
        return ""
    want = hashlib.sha1(blob).hexdigest()
    size = len(blob)
    try:
        names = sorted(os.listdir(DRMI_DIR))
    except OSError:
        return ""
    for fn in names:
        if os.path.splitext(fn)[1].lower() not in _IMG_EXT:
            continue
        p = os.path.join(DRMI_DIR, fn)
        try:
            if os.path.getsize(p) != size:
                continue
        except OSError:
            continue
        if _file_sha1(p) == want:
            return fn
    return ""


def _migrate_drmi_once():
    """老版本把上传图存在 `output/_多图载入上传`，这里搬进 input 下，别让 output 一直涨。

    同名不同图 → 加 -2 / -3；同图已在 → 直接删掉老的那份。搬空后删掉老目录。
    老工作流里记的文件名不变，`_drmi_file` 到新位置一样能读到。
    """
    global _drmi_migrated
    if _drmi_migrated:
        return
    _drmi_migrated = True
    if not os.path.isdir(DRMI_DIR_LEGACY):
        return
    try:
        names = [n for n in os.listdir(DRMI_DIR_LEGACY)
                 if os.path.splitext(n)[1].lower() in _IMG_EXT
                 and os.path.isfile(os.path.join(DRMI_DIR_LEGACY, n))]
    except OSError:
        return
    if not names:
        try:
            os.rmdir(DRMI_DIR_LEGACY)
        except OSError:
            pass
        return
    os.makedirs(DRMI_DIR, exist_ok=True)
    moved = 0
    for fn in names:
        src = os.path.join(DRMI_DIR_LEGACY, fn)
        stem, ext = os.path.splitext(fn)
        dst = ""
        for i in range(1, 200):
            cand = fn if i == 1 else f"{stem}-{i}{ext}"
            path = _safe_child(DRMI_DIR, cand)
            if not os.path.exists(path):
                dst = path
                break
            if _same_bytes(src, path):      # 新位置已经有同一张图了
                dst = ""
                break
        if not dst:
            try:
                os.remove(src)
            except OSError:
                pass
            continue
        try:
            shutil.move(src, dst)
            moved += 1
        except OSError:
            continue
    try:
        if not os.listdir(DRMI_DIR_LEGACY):
            os.rmdir(DRMI_DIR_LEGACY)
    except OSError:
        pass
    if moved:
        print(f"[drama3][多图载入] 参考图从 output 搬到 input，{moved} 张 -> {DRMI_DIR}")


def _drmi_file(rel: str) -> str:
    """多图载入节点的图片路径 → 绝对路径。

    按顺序找，返回第一个存在的：
      1. `input/_多图载入上传/` —— 节点上「+」本地上传的（等同 LoadImage 的 input）
      2. `_短剧素材库/`         —— 素材库页挑过来的（`人物/xxx.png`）
      3. `output/` 根            —— 技能建图时直接写项目资产图（`<剧名>/资产图/xxx.png`）
      4. `output/_多图载入上传/` —— 老位置，搬迁失败时兜底
    前三处是相对各自目录的相对路径，都做越界检查。
    """
    rel = (rel or "").replace("\\", "/").lstrip("/")
    if not rel:
        raise FileNotFoundError("没给图片路径")
    _migrate_drmi_once()
    for base in (DRMI_DIR, LIB_DIR, DEFAULT_ROOT, DRMI_DIR_LEGACY):
        try:
            p = _safe_child(base, rel)
        except Exception:  # noqa: BLE001
            continue
        if os.path.isfile(p):
            return p
    raise FileNotFoundError(f"图不在（input 上传目录 / 素材库 / output 项目里都没有）：{rel}")


def _same_bytes(a: str, b: str) -> bool:
    """两张图内容是否完全一样（素材库去重用，只看大小 + 分块对比）。"""
    try:
        if os.path.getsize(a) != os.path.getsize(b):
            return False
        with open(a, "rb") as f1, open(b, "rb") as f2:
            while True:
                c1, c2 = f1.read(1 << 16), f2.read(1 << 16)
                if c1 != c2:
                    return False
                if not c1:
                    return True
    except Exception:  # noqa: BLE001
        return False


def _media_url(project: str, rel: str) -> str:
    from urllib.parse import quote
    return f"/drama3/api/media?project={quote(project)}&path={quote(rel)}"


_AUDIO_EXT = (".wav", ".mp3", ".m4a", ".flac", ".ogg", ".aac", ".opus")


def _voice_audio_file(pdir: str, rel_or_name: str) -> tuple:
    """人物音色音频 → (相对路径 rel, 绝对路径)。找不到给 ("", "")。

    传进来的可以是 board 里记的相对路径（`音频/李耀.wav`），也可以只是一个名字：
    名字就按 音频/<名字>.<任意音频后缀> 找 —— 手工把录音丢进 音频/ 也算数。
    """
    rel = (rel_or_name or "").strip().replace("\\", "/").lstrip("/")
    if not rel:
        return "", ""
    try:
        if "/" in rel or os.path.splitext(rel)[1]:
            p = _safe_child(pdir, rel)
            if os.path.isfile(p):
                return rel, p
    except Exception:  # noqa: BLE001
        pass
    adir = os.path.join(pdir, "音频")
    if not os.path.isdir(adir):
        return "", ""
    stem = os.path.splitext(os.path.basename(rel))[0]
    for ext in _AUDIO_EXT:
        p = os.path.join(adir, stem + ext)
        if os.path.isfile(p):
            return f"音频/{stem}{ext}", p
    return "", ""


def _voice_audio_info(pdir: str, project: str, rel_or_name: str,
                      start=0.0, end=None) -> dict:
    """给前端/技能用的音频描述：能不能试听、文件多大、缓存键（mtime）、裁剪区间（秒）。"""
    rel, path = _voice_audio_file(pdir, rel_or_name)
    if not path:
        return {"voiceFile": "", "voiceName": "", "voiceUrl": "", "voiceExists": False,
                "voiceSize": 0, "voiceMtime": 0, "voiceStart": 0.0, "voiceEnd": None}
    st = os.stat(path)
    vs, ve = _audio_trim(start, end)
    return {
        "voiceFile": rel,
        "voiceName": os.path.basename(rel),
        "voiceUrl": _media_url(project, rel),
        "voiceExists": True,
        "voiceSize": st.st_size,
        "voiceMtime": int(st.st_mtime * 1000),
        # 面板拖动两条竖线改的就是这两个值；整段 = 0 / null
        "voiceStart": vs, "voiceEnd": ve,
    }


def _safe_child(project_dir: str, rel: str) -> str:
    rel = (rel or "").replace("\\", "/").lstrip("/")
    target = os.path.realpath(os.path.join(project_dir, rel))
    base = os.path.realpath(project_dir)
    if target != base and not target.startswith(base + os.sep):
        raise PermissionError("越界了")
    return target


# --------------------------------------------------------------------------- #
# 提示词.txt 的读写（面板显示的提示词一律以这份 txt 为准）
#
# 格式由「AutoDrama V3」技能写、面板写回时照抄同一套，改完两边不会漂：
#
#     剧名 · 提示词
#
#     资产图：画幅 4:3 (Standard)，1.5MP，40 步
#     视频：画幅 9:16 (Portrait)，0.8MP，4 步
#
#     ============================================================
#     一、资产提示词
#     ============================================================
#
#     [c1] 李耀（人物）
#     <正文>
#     固定音色：<人物整部剧共用的音色描述>      ← 只有人物块才有；缺这行 = 还没写
#     音色音频：音频/李耀.wav                   ← 上传过声音才有；有这行 = 视频提示词改写 <Audio N>
#
#     ============================================================
#     二、视频提示词（共 15 段，合计 110.0 秒）
#     ============================================================
#
#     [P01] 门槛上的点头
#     时长 5 秒 · 参考图：张子枫、风水店
#     <正文>
# --------------------------------------------------------------------------- #
_BAR = "=" * 60
_SEC_HEAD = re.compile(r"^[一二三四五六七八九十]+、")
_BLOCK_HEAD = re.compile(r"^\[([A-Za-z0-9_-]+)\]\s*(.*)$")
# 人物块里的元信息行：固定音色（不进画面提示词，单独存 board 的 assets[].voicePrompt）
_VOICE_HEAD = re.compile(r"^固定音色\s*[：:]\s*(.*)$")
# 人物块里的元信息行：音色音频（上传的声音）。有这行 = 视频提示词改写 <Audio N>，不再用固定音色那句
_AUDIO_HEAD = re.compile(r"^(?:音色音频|参考音频)\s*[：:]\s*(.*)$")
# 音色音频那行末尾的裁剪区间：「音频/李耀.wav 0.40-2.50」/「… 0.4~2.5」/「… 1.2秒-2.5秒」
# 只写一个数（`1.2-`）= 从 1.2 秒到结尾；不写 = 整段（跟太阳多音频载入的 trims 语义一致）
_TRIM_TAIL = re.compile(
    r"^(.*?)\s+(\d+(?:\.\d+)?)\s*(?:s|秒)?\s*(?:-|~|–|—|到|至)\s*(\d+(?:\.\d+)?)?\s*(?:s|秒)?\s*$")


def _parse_audio_value(text: str) -> dict:
    """把提示词 txt 里的音色音频一行拆成 {"rel": 相对路径, "start": 起秒, "end": 止秒或 None}。

    区间语义与太阳多音频载入节点一致：start<=0 且没有 end = 整段不裁剪；
    end<=start 视为非法，退回「到结尾」（end=None）。
    文件名里带空格也能拆：只有**末尾**那组「数字-数字」才算区间。
    """
    s = (text or "").strip()
    m = _TRIM_TAIL.match(s)
    if m:
        head = (m.group(1) or "").strip()
        try:
            start = float(m.group(2))
            end = float(m.group(3)) if m.group(3) is not None else None
        except (TypeError, ValueError):
            head, start, end = s, 0.0, None
        if head:
            start = max(0.0, start)
            if end is not None and end <= start:
                end = None
            return {"rel": head, "start": start, "end": end}
    return {"rel": s, "start": 0.0, "end": None}


def _audio_trim(start, end, dur=None) -> tuple:
    """归一化裁剪区间 → (start, end)：整段给 (0.0, None)，非法止点退回 None。

    dur 传了就把两端夹进 [0, dur]；止点必须大于起点，否则当「到结尾」。
    """
    try:
        s = float(start or 0.0)
    except (TypeError, ValueError):
        s = 0.0
    s = max(0.0, s)
    e = None
    if end is not None and str(end).strip() != "":
        try:
            e = float(end)
        except (TypeError, ValueError):
            e = None
    if dur is not None and dur > 0:
        s = min(s, float(dur))
        if e is not None:
            e = min(max(0.0, e), float(dur))
    if e is not None and e <= s:
        e = None
    return s, e


# ===== H3 提示词里的人物音色句：跟着「这个人物有没有音色音频」自动切换 =====
# 有音频 → 这一句（N = 本段 refs 里第几个带音频的人物，1 起）
_VOICE_REF = "角色音色完全参考<Audio {n}>，保留音色、音量、语速、尾音习惯，不直接复制原录音。"
_SUBJ_HEAD = re.compile(r"^\s*<Subject\s*(\d+)\s*>\s*[：:]\s*(.*)$")
# 一个 <Subject N> 条 = 到下一条 <Subject 或空行为止
_SUBJ_BLOCK = re.compile(
    r"(?ms)^<Subject\s*(\d+)\s*>\s*[：:].*?(?=\n<Subject\s*\d+\s*>\s*[：:]|\n[ \t]*\n|\Z)")
# 音色句的两个起点：文字音色（「…只使用一种固定音色：」）/ 音频引用（「角色音色[完全]参考<Audio N>」）
_VOICE_MARK = re.compile(
    r"(?:[他她]?在整部剧里只使用一种固定音色\s*[：:]|角色音色(?:完全)?参考\s*<Audio\s*\d+>)")
# 音色句到「这一轮 / 本轮」为止，后面是本轮情绪，必须原样留着
_ROUND_MARK = re.compile(r"这一轮|本轮")
# 蓝图只有 ref_audio_0/1/2 三个参考音频口：第 4 个带音频的人接不进去，
# 它的提示词要退回固定音色描述（跟技能 comfy_graph._wire_audios 的口径一致）
AUDIO_SLOTS = 3


def _voice_n_of(board: dict, refs) -> dict:
    """本段每个带音频的人物 → 他的 `<Audio N>` 编号（按 refs 顺序数，1 起）。"""
    by_id = {a.get("id"): a for a in (board.get("assets") or [])}
    out, n = {}, 0
    for rid in refs or []:
        a = by_id.get(rid) or {}
        if (a.get("kind") or "") == "character" and (a.get("voiceFile") or "").strip():
            n += 1
            out[rid] = n
    return out


def _subject_asset(block: str, k: int, refs, by_name: dict, by_id: dict):
    """`<Subject k>：名字，…` 这条说的是哪个资产：先按名字认，认不出按 refs 顺序兜底。"""
    head = block.split("\n", 1)[0]
    m = _SUBJ_HEAD.match(head)
    rest = (m.group(2) if m else "").strip()
    nm = re.split(r"[，,。、；;（(【\s]", rest, 1)[0].strip()
    hit = by_name.get(nm)
    if hit is not None:
        return hit
    if 1 <= k <= len(refs or []):
        return by_id.get(refs[k - 1])
    return None


def _patch_voice_block(block: str, n: int, voice_prompt: str) -> str:
    """把一条人物提示词里的音色句改成 `<Audio n>`（n=0 = 这个人没音频，退回固定音色原文）。

    只动「…只使用一种固定音色：…」/「角色音色…<Audio n>…」到「这一轮」之间那一小段，
    外貌、<Picture N>、本轮情绪句一个字都不碰；已经是目标写法就原样返回（幂等）。
    """
    n = n if 0 < n <= AUDIO_SLOTS else 0   # 第 4 路之后接不进蓝图，退回文字音色
    m = _VOICE_MARK.search(block)
    if n:
        new = _VOICE_REF.format(n=n)
        if m:
            tail = _ROUND_MARK.search(block, m.end())
            end = tail.start() if tail else len(block)
            if block[m.start():end].strip() == new:
                return block
            return block[:m.start()] + new + block[end:]
        # 还没写过音色句：只有开口的人（「是说话人」）才补，没台词的条不乱加
        sm = re.search(r"(?<!不)是说话人[，,]\s*", block)
        if sm:
            return block[:sm.end()] + new + block[sm.end():]
        return block
    # 没音频了：把 <Audio n> 那句退回固定音色描述（没写 voicePrompt 就先留着，等人补）
    if m and block[m.start():].startswith("角色音色") and (voice_prompt or "").strip():
        tail = _ROUND_MARK.search(block, m.end())
        end = tail.start() if tail else len(block)
        return (block[:m.start()]
                + f"他在整部剧里只使用一种固定音色：{voice_prompt.strip()}"
                + block[end:])
    return block


def sync_voice_refs(board: dict) -> int:
    """把每段 H3 提示词里的人物音色句跟 board 的音色音频对齐，返回改动了几段。

    用户 2026-12-12 要求：人物传了音色音频，提示词里就**不许**再写角色固定音色那段，
    必须写 `角色音色完全参考<Audio N>，保留音色、音量、语速、尾音习惯，不直接复制原录音。`
    （N 跟建图时 ref_audio_0/1/2 的接线顺序一致）；音频删了再退回照抄 voicePrompt。
    """
    assets = board.get("assets") or []
    by_id = {a.get("id"): a for a in assets}
    by_name = {(a.get("name") or "").strip(): a
               for a in assets if (a.get("name") or "").strip()}
    changed = 0
    for seg in board.get("segments") or []:
        text = seg.get("prompt") or ""
        if not text.strip():
            continue
        refs = seg.get("refs") or []
        n_of = _voice_n_of(board, refs)

        def _one(m, refs=refs, n_of=n_of):
            block = m.group(0)
            asset = _subject_asset(block, int(m.group(1)), refs, by_name, by_id)
            if asset is None:
                return block
            return _patch_voice_block(block, n_of.get(asset.get("id"), 0),
                                      asset.get("voicePrompt") or "")

        new = _SUBJ_BLOCK.sub(_one, text)
        if new != text:
            seg["prompt"] = new
            changed += 1
    return changed


def _split_sections(text: str) -> list:
    """按「一、」「二、」这种中文小节标题切段，返回 [(标题, 正文)]。"""
    lines = text.splitlines()
    marks = [(i, ln.strip()) for i, ln in enumerate(lines) if _SEC_HEAD.match(ln.strip())]
    out = []
    for k, (i, title) in enumerate(marks):
        end = marks[k + 1][0] if k + 1 < len(marks) else len(lines)
        body = [ln for ln in lines[i + 1:end] if not (ln.strip() and set(ln.strip()) == {"="})]
        out.append((title, "\n".join(body).strip("\n")))
    return out


def _split_blocks(body: str):
    """小节正文切成 ({id: 提示词正文}, {id: 固定音色}, {id: 音色音频})。

    以 `[c1] 李耀（人物）` / `[P01] 门槛上的点头` 为块头；
    视频块里那行「时长 5 秒 · 参考图：…」、人物块里那行「固定音色：…」
    「音色音频：…」都是元信息，不算提示词。音色音频值形如
    `音频/李耀.wav 0.40-2.50`（末尾是裁剪区间，可省），统一拆成 dict。
    """
    blocks, voices, audios, cur = {}, {}, {}, None
    for ln in body.splitlines():
        m = _BLOCK_HEAD.match(ln.strip())
        if m:
            cur = m.group(1)
            blocks[cur] = {"head": m.group(2).strip(), "lines": []}
            continue
        if cur is None:
            continue
        s = ln.strip()
        if s.startswith("时长 "):
            continue
        vm = _VOICE_HEAD.match(s)
        if vm:
            voices[cur] = vm.group(1).strip()
            continue
        am = _AUDIO_HEAD.match(s)
        if am:
            audios[cur] = _parse_audio_value(am.group(1))
            continue
        blocks[cur]["lines"].append(ln)
    return ({k: "\n".join(v["lines"]).strip() for k, v in blocks.items()}, voices, audios)


def read_prompts(path: str) -> dict:
    """读某一部分的提示词 txt → {"assets": 正文, "segments": 正文, "voices": 音色,
    "voiceAudio": {id: {"rel", "start", "end"}}}。"""
    text = _read_text(path)
    if not text.strip() and os.path.basename(path) == PROMPT_TXT:
        text = _read_text(os.path.join(os.path.dirname(path), "资产提示词.md"))
    assets, segments, voices, audios = {}, {}, {}, {}
    for title, body in _split_sections(text):
        if "资产" in title:
            got, vs, aus = _split_blocks(body)
            assets.update(got)
            voices.update(vs)
            audios.update(aus)
        elif "视频" in title:
            segments.update(_split_blocks(body)[0])
    return {"assets": assets, "segments": segments, "voices": voices, "voiceAudio": audios}


def render_prompt_txt(board: dict) -> str:
    """按技能那套格式把 board 重新渲染成 提示词.txt 全文。"""
    st = board.get("settings") or {}
    ap = board.get("_asset_params") or {}
    vp = board.get("_video_params") or {}
    name = board.get("name") or ""
    lines = [f"{name} · 提示词", ""]

    def _line(label, p, rk, mk):
        ratio = p.get("ratio") or st.get(rk) or ""
        mp = p.get("mp") or st.get(mk) or ""
        steps = p.get("steps")
        if not ratio and not mp:
            return None
        tail = f"，{steps} 步" if steps else ""
        return f"{label}：画幅 {ratio}，{mp}{tail}"

    a_line, v_line = _line("资产图", ap, "assetRatio", "assetMP"), _line("视频", vp, "videoRatio", "videoMP")
    if a_line or v_line:
        lines += [x for x in (a_line, v_line) if x] + [""]
    # 提示词语言也写进 txt：人一眼能看到「这条是英文的」，技能也照这行对
    lang = board.get("lang") or {}
    lang_cn = {"zh": "中文", "en": "英文"}
    la = lang.get("asset") or (board.get("settings") or {}).get("assetLang") or "zh"
    lv = lang.get("video") or (board.get("settings") or {}).get("videoLang") or "zh"
    lines += [f"提示词语言：资产 {lang_cn.get(la, la)} · 视频 {lang_cn.get(lv, lv)}", ""]
    # 建图用哪份蓝图也写进来：换蓝图导致画幅/风格对不上时，能一眼看出是这份没改
    bp_a = st.get("assetBlueprint") or DEFAULT_SETTINGS["assetBlueprint"]
    bp_v = st.get("videoBlueprint") or DEFAULT_SETTINGS["videoBlueprint"]
    lines += [f"生成蓝图：资产 {bp_a} · 视频 {bp_v}", ""]
    if board.get("style"):
        lines += [f"画风：{board['style']}", ""]

    assets = board.get("assets") or []
    kind_cn = {"character": "人物", "scene": "场景", "prop": "物品"}
    lines += [_BAR, "一、资产提示词", _BAR, ""]
    if assets:
        for a in assets:
            lines += [f"[{a.get('id')}] {a.get('name')}（{kind_cn.get(a.get('kind'), a.get('kind'))}）",
                      (a.get("prompt") or "").strip() or "（待写）"]
            # 人物才有一行固定音色；没有就整行不写（不会留个空的「固定音色：」）
            if a.get("kind") == "character":
                voice = (a.get("voicePrompt") or "").strip()
                if voice:
                    lines += [f"固定音色：{voice}"]
                # 上传过声音就多一行，写明文件在哪：有这行 = 视频提示词写 <Audio N>
                # 末尾带裁剪区间（面板上拖的两条竖线），技能建图时按这段切片
                va = (a.get("voiceFile") or "").strip().replace("\\", "/")
                if va:
                    vs, ve = _audio_trim(a.get("voiceStart"), a.get("voiceEnd"))
                    trim = "" if (vs <= 0 and ve is None) else (
                        f" {vs:.2f}-" if ve is None else f" {vs:.2f}-{ve:.2f}")
                    lines += [f"音色音频：{va}{trim}"]
            lines += [""]
    else:
        lines += ["（还没有资产）", ""]

    segs = board.get("segments") or []
    total = 0.0
    for s in segs:
        try:
            total += float(s.get("sec") or s.get("duration") or 0)
        except (TypeError, ValueError):
            pass
    names = {a.get("id"): a.get("name") for a in assets}
    lines += [_BAR, f"二、视频提示词（共 {len(segs)} 段，合计 {round(total, 1)} 秒）", _BAR, ""]
    if not segs:
        lines += ["（还没有分段）", ""]
    for i, s in enumerate(segs):
        refs = "、".join(names.get(r, r) for r in (s.get("refs") or [])) or "无"
        sec = s.get("sec") or s.get("duration") or ""
        head = f"[{s.get('id') or f'P{i + 1:02d}'}] {s.get('title') or ''}".strip()
        lines += [head, f"时长 {sec} 秒 · 参考图：{refs}",
                  (s.get("prompt") or "").strip() or "（待写）", ""]
    return "\n".join(lines).rstrip() + "\n"


def _write_text(path: str, text: str) -> bool:
    old = None
    if os.path.isfile(path):
        try:
            old = _read_text(path)
        except Exception:  # noqa: BLE001
            old = None
    if old == text:
        return False
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    return True


def save_prompt(paths: "PostPaths", kind: str, item_id: str, text: str) -> dict:
    """把某一条提示词写进这一部分的 board，并把它的提示词 txt 整份重写。

    kind：asset = 资产画面提示词 → assets[].prompt
          voice = 人物固定音色   → assets[].voicePrompt（跟画面提示词分开存）
          segment = 视频段提示词 → segments[].prompt

    两边都写的原因：技能建图读的是 board，人看的是提示词 txt；
    只写一边就会出现「面板改了、重跑还是旧词」或者「面板看不到刚改的」。
    只碰当前部分（Post2 改词绝不动 Post1）。
    """
    bpath = paths.board
    board = _read_json(bpath)
    field = "segments" if kind == "segment" else "assets"
    hit = None
    for it in (board.get(field) or []):
        if str(it.get("id")) == str(item_id):
            hit = it
            break
    if hit is None:
        raise KeyError(f"没有 {kind} {item_id}")
    key = "voicePrompt" if kind == "voice" else "prompt"
    hit[key] = text.strip()
    # 有音色音频的人物：提示词里那句音色不许留成角色固定音色（用户 2026-12-12 要求），
    # 手改 / 粘贴旧文本都按 <Audio N> 对齐后再落盘（已经是这个写法就原样不动）
    sync_voice_refs(board)
    # txt 里手写的「固定音色：」行也算数：顺手补进 board，
    # 免得重写 txt 时把用户在文本里改过的音色抹掉（当前正在改这张卡就跳过，尊重清空）
    try:
        prior = read_prompts(paths.prompt)
    except Exception:  # noqa: BLE001
        prior = {}
    prior_voices = prior.get("voices") or {}
    prior_audio = prior.get("voiceAudio") or {}
    for it in (board.get("assets") or []):
        if it.get("kind") != "character" or str(it.get("id")) == str(item_id):
            continue
        if (it.get("voicePrompt") or "").strip():
            continue
        v = (prior_voices.get(str(it.get("id"))) or "").strip()
        if v:
            it["voicePrompt"] = v
    # 音色音频同理：只在 txt 里写过的，别被这次重渲染改成没有（区间也一起接过来）
    for it in (board.get("assets") or []):
        if it.get("kind") != "character" or (it.get("voiceFile") or "").strip():
            continue
        got = prior_audio.get(str(it.get("id"))) or {}
        v = (got.get("rel") or "").strip()
        if v:
            it["voiceFile"] = v
            vs, ve = _audio_trim(got.get("start"), got.get("end"))
            if vs > 0:
                it["voiceStart"] = vs
            if ve is not None:
                it["voiceEnd"] = ve
    with open(bpath, "w", encoding="utf-8") as fh:
        json.dump(board, fh, ensure_ascii=False, indent=1)
    paths.ensure_dirs()
    _write_text(paths.prompt, render_prompt_txt(board))
    return board


def build_project(name: str, post: str = "") -> dict:
    pdir = find_project(name)
    name = os.path.basename(pdir)

    # 这部剧有哪几个部分。post 传空 / all / 全部 -> 看整部剧（面板默认就是这个）
    post_list = list_posts(pdir) or [1]
    want_all = (not str(post or "").strip()) or _is_all_post(post)
    if want_all:
        nos = list(post_list)
    else:
        no = post_no(post) or post_list[-1]
        if no not in post_list:
            no = post_list[-1]
        nos = [no]

    # 带「设定」的那份用最后一部分当代表：面板显示它的值，
    # 实际写盘时「全部」模式会同步写进每一部分
    paths_rep = PostPaths(pdir, post_name(nos[-1]))
    board_rep = _read_board_safe(paths_rep.board)

    prefs = load_prefs()
    assets, stats = [], {k: 0 for k in KIND_LABEL}
    seen_assets = set()
    episodes, segs = [], []

    for no in nos:
        paths = PostPaths(pdir, post_name(no))
        board = board_rep if no == nos[-1] else _read_board_safe(paths.board)
        prompts = read_prompts(paths.prompt)

        # 资产：资产图是全剧共用的，同一个角色在几个部分里只留一张卡
        for a in (board.get("assets") or []):
            aid = a.get("id") or ""
            akind = a.get("kind") or "character"
            aname = a.get("name") or aid
            dedup = (akind, aname)
            if dedup in seen_assets:
                continue
            seen_assets.add(dedup)
            rel = a.get("file") or f"资产图/{aname}.png"
            apath = _safe_child(pdir, rel)
            exists = os.path.isfile(apath)
            if exists:
                stats[akind] = stats.get(akind, 0) + 1
            # 音色音频：路径优先认 txt 里那行（技能/手改都写它），
            # 起止区间反过来**以 board 为准** —— 面板与技能都写 board，
            # 只让 txt 说了算的话，技能重渲染 txt 时会跟 board 互相盖来盖去。
            va = prompts["voiceAudio"].get(aid) or {}
            vrel = (va.get("rel") or "").strip() or (a.get("voiceFile") or "").strip()
            if "voiceStart" in a or "voiceEnd" in a:
                vstart, vend = _audio_trim(a.get("voiceStart"), a.get("voiceEnd"))
            else:
                vstart, vend = _audio_trim(va.get("start"), va.get("end"))
            assets.append({
                "id": aid, "kind": akind, "kindLabel": KIND_LABEL.get(akind, akind),
                "name": aname,
                "prompt": prompts["assets"].get(aid) or a.get("prompt") or "",
                # 人物固定音色（整部剧共用）：txt 里的「固定音色：」行优先，其次 board 字段
                "voice": prompts["voices"].get(aid) or a.get("voicePrompt") or "",
                # 人物音色音频（上传的声音）：有就能试听、技能建视频时当参考音频传给 H3
                **_voice_audio_info(pdir, name, vrel, vstart, vend),
                "rel": rel.replace("\\", "/"), "exists": exists,
                "url": _media_url(name, rel.replace("\\", "/")) if exists else "",
                "size": os.path.getsize(apath) if exists else 0,
                # 单张图的 mtime：前端拿它做 &t= 缓存键，同名覆盖后才能换上新图
                "mtime": int(os.path.getmtime(apath) * 1000) if exists else 0,
                # 提示词存回哪个部分：全部模式下一张卡也要知道自己属于哪份
                "post": paths.post, "postLabel": _post_label(no),
                "key": f"{paths.post}/{aid}",
            })

        # 剧本：每个部分一张卡，改哪一部分的正文就写哪一部分的 txt
        if os.path.isfile(paths.script):
            episodes.append({
                "no": no, "post": paths.post, "label": _post_label(no),
                "file": os.path.basename(paths.script),
                "text": _read_text(paths.script),
            })
        elif board.get("script"):
            episodes.append({"no": no, "post": paths.post, "label": _post_label(no),
                             "file": "", "text": board["script"]})

        for i, s in enumerate(board.get("segments") or []):
            sid = s.get("id") or f"P{i + 1:02d}"
            segs.append({
                "id": sid,
                "title": s.get("title") or "",
                "sec": s.get("sec"),
                "prompt": prompts["segments"].get(sid) or s.get("prompt") or "",
                "refs": s.get("refs") or [],
                # 多集项目用 ep 分组（技能没写就是第一部分）
                "ep": int(s.get("ep") or s.get("episode") or 1),
                # 全部模式下同名的 PT01E01 可能出现在不同部分，用 post+id 当唯一键
                "post": paths.post, "postLabel": _post_label(no),
                "key": f"{paths.post}/{sid}",
            })

    board = board_rep
    # 设定显示优先级：本项目 board 里存的 → 上次用户改过的（全局记忆）→ 内置兜底。
    # 这样新项目一打开，看到的就是上次那套，不用重新填。
    settings = dict(DEFAULT_SETTINGS)
    settings.update(prefs.get("settings") or {})
    # board 里可能混着空串/字符串数字/老字段，统一走 _clean_settings 规范化，
    # 布尔和数值（二采那几项）也照类型收，不会把 true 写成字符串 "true"
    settings.update(_clean_settings(board.get("settings") or {}))
    # 语言只认 zh / en（手改 board 写成别的就退回中文，别把技能搞懵）
    for k in LANG_KEYS:
        if settings.get(k) not in LANG_CHOICES:
            settings[k] = DEFAULT_SETTINGS[k]
    # 蓝图名去扩展名；写空了（比如清空输入框）就回到兜底
    for k in BP_KEYS:
        val = settings.get(k) or ""
        if val.lower().endswith(".json"):
            val = val[:-5].strip()
        settings[k] = val or DEFAULT_SETTINGS[k]
    style_val = board.get("style") or prefs.get("style") or ""
    # 用户 2026-12-05 明确要求：偏好只能来自独立的全局记忆文件，
    # 不许在打开旧项目时反手把它的设定倒进全局。这里不做任何迁移写入。

    videos = []
    vdir = os.path.join(pdir, "视频")
    if os.path.isdir(vdir):
        for f in sorted(os.listdir(vdir)):
            if f.lower().endswith((".mp4", ".webm", ".mov")):
                full = os.path.join(vdir, f)
                videos.append({
                    "name": f, "size": os.path.getsize(full),
                    "url": _media_url(name, f"视频/{f}"),
                    "mtime": int(os.path.getmtime(full) * 1000),
                })

    return {
        "ok": True,
        "name": name,
        "path": pdir,
        "post": "all" if want_all else paths_rep.post,
        "postNo": 0 if want_all else paths_rep.no,
        "postLabel": "全部" if want_all else _post_label(paths_rep.no),
        "posts": [{"name": post_name(n), "no": n, "label": _post_label(n)} for n in post_list],
        "files": {
            "board": os.path.relpath(paths_rep.board, pdir).replace("\\", "/"),
            "script": os.path.relpath(paths_rep.script, pdir).replace("\\", "/"),
            "prompt": os.path.relpath(paths_rep.prompt, pdir).replace("\\", "/"),
            "workflowAsset": os.path.relpath(paths_rep.wf_asset, pdir).replace("\\", "/"),
            "workflowVideo": os.path.relpath(paths_rep.wf_video, pdir).replace("\\", "/"),
        },
        "title": board.get("title") or name,
        "style": style_val,
        "settings": settings,
        "assets": assets,
        "stats": stats,
        "episodes": episodes,
        "segments": segs,
        "videos": videos,
        "promptText": _prompt_text(paths_rep.prompt),
        "assetPromptText": _prompt_text(paths_rep.prompt),
        # 面板两个蓝图输入框的候选（subgraphs 里实际有的），做成下拉就不会填错名
        "blueprints": list_blueprints(),
        # 自动开关：本项目 board 里有就照本项目的；没有就用全局「上次设定」，
        # 都不存在才 False。用户 2026-12-05 明确要求：偏好存全局文件，不翻旧项目。
        "auto": _project_auto(board, prefs),
        "mtime": _proj_stamp(pdir),
    }


def list_blueprints() -> list:
    """ComfyUI 里现有的自定义蓝图名（不带 .json），给面板做候选列表。"""
    d = os.path.join(BASE, "user", "default", "subgraphs")
    try:
        names = [os.path.splitext(f)[0] for f in os.listdir(d) if f.lower().endswith(".json")]
    except OSError:
        return []
    return sorted(n for n in names if not n.startswith("."))


def _project_auto(board: dict, prefs: dict) -> dict:
    """给面板显示用的自动开关：全局「上次设定」优先 > 本项目 board > False。

    用户 2026-12-05 明确要求「上次怎么设的，新项目就该记住」，所以全局优先；
    全局没写过才退回本项目 board。绝不读别的项目目录。
    """
    local = board.get("auto") if isinstance(board.get("auto"), dict) else {}
    remembered = (prefs or {}).get("auto") or {}
    out = {}
    for k in ("asset", "video"):
        if k in remembered:
            out[k] = bool(remembered.get(k))
        elif k in local:
            out[k] = bool(local[k])
        else:
            out[k] = False
    return out


_CN = "零一二三四五六七八九十"


def _cn(n: int) -> str:
    if 0 <= n < len(_CN):
        return _CN[n]
    if n < 20:
        return "十" + (_CN[n - 10] if n > 10 else "")
    return str(n)


# --------------------------------------------------------------------------- #
# 路由
# --------------------------------------------------------------------------- #
routes = PromptServer.instance.routes


@routes.get("/drama3/api/projects")
async def _api_projects(request):
    projs = list_projects()
    # 下拉候选：内置常见枚举 + 各项目实际用过的值（技能的蓝图默认值不一定在常见表里，
    # 比如视频就是 "9:16 (Portrait Widescreen)"，硬编码会漏）
    ratios, mps = list(RATIO_CHOICES), list(MP_CHOICES)
    sources = []
    for p in projs:
        pdir = os.path.join(p["root"], p["name"])
        for _bp, board in _load_all_boards(pdir):
            st = board.get("settings") or {}
            if st:
                sources.append(st)
    sources.append(load_prefs().get("settings") or {})
    for st in sources:
        for k in ("assetRatio", "videoRatio"):
            v = st.get(k)
            if v and v not in ratios:
                ratios.append(v)
        for k in ("assetMP", "videoMP"):
            v = st.get(k)
            if v and v not in mps:
                mps.append(v)
    return web.json_response({
        "ok": True,
        "roots": roots(),
        "defaultRoot": DEFAULT_ROOT,
        "projects": projs,
        "enums": {"ratio": ratios, "mp": mps},
    })


@routes.get("/drama3/api/project")
async def _api_project(request):
    name = request.query.get("name") or ""
    post = request.query.get("post") or ""
    try:
        data = build_project(name, post)
    except FileNotFoundError as err:
        return web.json_response({"ok": False, "error": str(err)}, status=404)
    except Exception as err:  # noqa: BLE001
        return web.json_response({"ok": False, "error": f"{type(err).__name__}: {err}"}, status=500)
    return web.json_response(data)


@routes.get("/drama3/api/media")
async def _api_media(request):
    name = request.query.get("project") or ""
    rel = request.query.get("path") or ""
    try:
        pdir = find_project(name)
        target = _safe_child(pdir, rel)
    except Exception as err:  # noqa: BLE001
        return web.Response(status=404, text=str(err))
    if not os.path.isfile(target):
        return web.Response(status=404, text="文件不在")
    resp = web.FileResponse(target)
    ctype, _ = mimetypes.guess_type(target)
    if ctype:
        resp.headers["Content-Type"] = ctype
    resp.headers["Cache-Control"] = "no-cache"
    return resp


def _patch_board(paths, board: dict, body: dict) -> list:
    """把 body 里的风格/设定/自动开关写进某一部分的 board，返回改了哪些字段。"""
    changed = []
    if isinstance(body.get("style"), str) and body["style"] != board.get("style"):
        board["style"] = body["style"]
        changed.append("style")
    if isinstance(body.get("settings"), dict):
        # 白名单 + 规范化（语言只认 zh/en、蓝图名去 .json），歪值写不进来
        clean = _clean_settings(body["settings"])
        st = dict(board.get("settings") or {})
        for k, v in clean.items():
            if st.get(k) != v:
                st[k] = v
                changed.append(f"settings.{k}")
        # 用户把蓝图名清空 = 想回到默认那份，记成兜底值而不是留空
        for k in BP_KEYS:
            if k in body["settings"] and not clean.get(k):
                if st.get(k) != DEFAULT_SETTINGS[k]:
                    st[k] = DEFAULT_SETTINGS[k]
                    changed.append(f"settings.{k}")
        board["settings"] = st
    # 自动设置是两个布尔开关（auto.asset / auto.video），跟字符串型 settings 分开处理
    if isinstance(body.get("auto"), dict):
        au = dict(board.get("auto") or {})
        for k in ("asset", "video"):
            if k in body["auto"]:
                au[k] = bool(body["auto"][k])
        if au != (board.get("auto") or {}):
            board["auto"] = au
            changed.append("auto")
    if not changed:
        return changed
    with open(paths.board, "w", encoding="utf-8") as fh:
        json.dump(board, fh, ensure_ascii=False, indent=1)
    # 用户在这一部剧里改过风格/设定/自动开关 → 记成「下次的默认值」。
    # auto 也存全局：用户 2026-12-05 明确要求偏好不靠翻旧项目，靠全局文件记住。
    au = board.get("auto") if isinstance(body.get("auto"), dict) else None
    # 清空蓝图输入框 = 回到默认那份，记忆里也要记默认值，别留着旧名字
    pref_st = dict(_clean_settings(body.get("settings") or {}))
    for k in BP_KEYS:
        if k in (body.get("settings") or {}) and not pref_st.get(k):
            pref_st[k] = DEFAULT_SETTINGS[k]
    save_prefs(style=body.get("style"),
               settings=pref_st if isinstance(body.get("settings"), dict) else None,
               auto=au, source=body.get("name") or "")
    # 设定/画幅变了 → 这一部分的提示词 txt 头部那几行也得跟着变，不然两边对不上。
    # 重渲染前先把 txt 里原有的正文贴回 board 副本：board 里没写 prompt 的老项目
    # （提示词只存在 txt 里）不然会被整篇「（待写）」冲掉，全部模式一次改设定就毁一片。
    if any(c.startswith("settings") or c == "style" for c in changed):
        old = read_prompts(paths.prompt)
        merged = json.loads(json.dumps(board, ensure_ascii=False))
        for a in (merged.get("assets") or []):
            if isinstance(a, dict) and not (a.get("prompt") or "").strip():
                a["prompt"] = old["assets"].get(a.get("id") or "") or ""
            # 固定音色同理：只存在 txt 里的别被这次重渲染冲掉
            if isinstance(a, dict) and a.get("kind") == "character" \
                    and not (a.get("voicePrompt") or "").strip():
                a["voicePrompt"] = old["voices"].get(a.get("id") or "") or ""
            # 音色音频也同理（路径 + 裁剪区间一起接过来）
            if isinstance(a, dict) and a.get("kind") == "character" \
                    and not (a.get("voiceFile") or "").strip():
                got = (old.get("voiceAudio") or {}).get(a.get("id") or "") or {}
                a["voiceFile"] = (got.get("rel") or "").strip() if isinstance(got, dict) else ""
                vs, ve = _audio_trim(got.get("start") if isinstance(got, dict) else 0,
                                     got.get("end") if isinstance(got, dict) else None)
                if a["voiceFile"]:
                    a["voiceStart"], a["voiceEnd"] = vs, ve
        for sg in (merged.get("segments") or []):
            if isinstance(sg, dict) and not (sg.get("prompt") or "").strip():
                sg["prompt"] = old["segments"].get(sg.get("id") or "") or ""
        _write_text(paths.prompt, render_prompt_txt(merged))
    return changed


@routes.post("/drama3/api/update")
async def _api_update(request):
    """改设定 / 风格 / 剧本正文。post=all（或空）时设定会同步写进这部剧的每一部分。"""
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return web.json_response({"ok": False, "error": "body 不是 JSON"}, status=400)
    name = body.get("name") or ""
    post = body.get("post") or ""
    try:
        pdir = find_project(name)
    except FileNotFoundError as err:
        return web.json_response({"ok": False, "error": str(err)}, status=404)

    post_list = list_posts(pdir) or [1]
    want_all = _is_all_post(post)
    if want_all:
        nos = list(post_list)
    else:
        no = post_no(post) or post_list[-1]
        if no not in post_list:
            no = post_list[-1]
        nos = [no]

    changed = []
    for no in nos:
        paths = PostPaths(pdir, post_name(no))
        paths.ensure_dirs()
        changed += _patch_board(paths, _read_board_safe(paths.board), body)

    # 剧本正文：写进这一部分剧本所在的目录（新布局是 剧本/，老布局是项目根）
    # 各部分的剧本都在同一个目录里，所以按文件名就能落到正确的那一份
    # fname 只取 basename，跳不出项目目录
    script_dir = os.path.dirname(PostPaths(pdir, post_name(nos[0])).script)
    for ep in (body.get("episodes") or []):
        fname = os.path.basename(ep.get("file") or "")
        text = ep.get("text")
        if not fname or not isinstance(text, str):
            continue
        target = os.path.join(script_dir, fname)
        with open(target, "w", encoding="utf-8") as fh:
            fh.write(text)
        changed.append(os.path.relpath(target, pdir).replace("\\", "/"))

    return web.json_response({"ok": True, "changed": changed,
                              "project": build_project(name, "all" if want_all else post_name(nos[0]))})


@routes.post("/drama3/api/prompt/save")
async def _api_prompt_save(request):
    """改某一条提示词（资产画面 / 人物固定音色 / 视频段），写回 board.json + 提示词.txt。"""
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return web.json_response({"ok": False, "error": "body 不是 JSON"}, status=400)
    name = body.get("name") or ""
    post = body.get("post") or ""
    kind = str(body.get("kind") or "asset")
    if kind not in ("asset", "segment", "voice"):
        kind = "asset"
    item_id = str(body.get("id") or "")
    text = body.get("text")
    if not isinstance(text, str):
        return web.json_response({"ok": False, "error": "text 必须是字符串"}, status=400)
    try:
        pdir = find_project(name)
    except FileNotFoundError as err:
        return web.json_response({"ok": False, "error": str(err)}, status=404)
    paths = PostPaths(pdir, post)
    try:
        save_prompt(paths, kind, item_id, text)
    except KeyError as err:
        return web.json_response({"ok": False, "error": str(err)}, status=404)
    except Exception as err:  # noqa: BLE001
        return web.json_response({"ok": False, "error": f"{type(err).__name__}: {err}"}, status=500)
    return web.json_response({"ok": True, "project": build_project(name, paths.post)})


@routes.post("/drama3/api/asset/delete")
async def _api_asset_delete(request):
    """删资产图。
    fileOnly=1 → 只删磁盘上的图，asset 记录和提示词全保留（卡片变空框，还能再上传）；
    否则       → 连 board.json 里的资产记录一起删（deleteFile=1 时也删文件）。
    """
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return web.json_response({"ok": False, "error": "body 不是 JSON"}, status=400)
    name = body.get("name") or ""
    aid = body.get("id") or ""
    try:
        pdir = find_project(name)
    except FileNotFoundError as err:
        return web.json_response({"ok": False, "error": str(err)}, status=404)
    # 资产图是**全部部分共用**的：哪个 board 里有这条记录都要处理
    boards = _load_all_boards(pdir)
    hit, hit_paths = None, []
    for bpath, board in boards:
        for a in (board.get("assets") or []):
            if a.get("id") == aid:
                hit = a
                hit_paths.append((bpath, board))
                break
    if hit is None:
        return web.json_response({"ok": False, "error": "没这个资产"}, status=404)

    rel = hit.get("file") or f"资产图/{hit.get('name') or aid}.png"
    removed = False
    try:
        target = _safe_child(pdir, rel)
        if os.path.isfile(target):
            os.remove(target)
            removed = True
    except Exception:  # noqa: BLE001
        pass

    file_only = bool(body.get("fileOnly"))
    if not file_only:
        for bpath, board in hit_paths:
            board["assets"] = [a for a in (board.get("assets") or []) if a.get("id") != aid]
            with open(bpath, "w", encoding="utf-8") as fh:
                json.dump(board, fh, ensure_ascii=False, indent=1)

    return web.json_response({"ok": True, "removed": removed, "fileOnly": file_only,
                              "project": build_project(name, body.get("post") or "")})


@routes.post("/drama3/api/asset/replace")
async def _api_asset_replace(request):
    """用上传的图替换某个资产的资产图。"""
    reader = await request.multipart()
    fields, file_bytes, filename = {}, None, ""
    async for part in reader:
        if part.name == "file":
            filename = part.filename or "upload.png"
            file_bytes = await part.read()
        else:
            fields[part.name] = await part.text()
    if file_bytes is None:
        return web.json_response({"ok": False, "error": "没收到文件"}, status=400)
    name = fields.get("name") or ""
    aid = fields.get("id") or ""
    pdir = find_project(name)
    # 资产图共用：在任何一个部分的 board 里找到这条记录都算数
    target_asset, boards = None, _load_all_boards(pdir)
    for _bp, board in boards:
        for a in (board.get("assets") or []):
            if a.get("id") == aid:
                target_asset = a
                break
        if target_asset is not None:
            break
    if target_asset is None:
        return web.json_response({"ok": False, "error": "没这个资产"}, status=404)
    ext = os.path.splitext(filename)[1].lower() or ".png"
    rel = target_asset.get("file") or f"资产图/{target_asset.get('name') or aid}{ext}"
    dest = _safe_child(pdir, rel)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "wb") as fh:
        fh.write(file_bytes)
    # 所有部分里同 id / 同名的资产都指向这张新图（共用一份文件）
    aname = target_asset.get("name") or aid
    for bpath, board in boards:
        touched = False
        for a in (board.get("assets") or []):
            if a.get("id") == aid or (a.get("name") or "") == aname:
                a["file"] = rel.replace("\\", "/")
                touched = True
        if touched:
            with open(bpath, "w", encoding="utf-8") as fh:
                json.dump(board, fh, ensure_ascii=False, indent=1)
    return web.json_response({"ok": True, "project": build_project(name, fields.get("post") or "")})


@routes.post("/drama3/api/asset/voice/upload")
async def _api_asset_voice_upload(request):
    """给某个**人物**资产传一段音色音频（试听 + 技能建视频时当参考音频用）。

    落盘到 `output/<剧名>/音频/<人物名>.<ext>`（项目里固定那几个子目录之一，不散落），
    并把相对路径写进所有部分 board 的 `assets[].voiceFile`（人物是全剧共用的）。
    """
    reader = await request.multipart()
    fields, blob, filename = {}, None, ""
    async for part in reader:
        if part.name == "file":
            filename = part.filename or "voice.wav"
            blob = await part.read()
        else:
            fields[part.name] = await part.text()
    if blob is None:
        return web.json_response({"ok": False, "error": "没收到音频文件"}, status=400)

    aid = (fields.get("id") or "").strip()
    name = fields.get("name") or ""
    try:
        pdir = find_project(name)
    except Exception as err:  # noqa: BLE001
        return web.json_response({"ok": False, "error": str(err)}, status=404)

    boards = _load_all_boards(pdir)
    target, aname = None, ""
    for _bpath, board in boards:
        for a in (board.get("assets") or []):
            if (aid and a.get("id") == aid) or (not aid and (a.get("name") or "") == fields.get("asset")):
                target = a
                break
        if target is not None:
            break
    if target is None:
        return web.json_response({"ok": False, "error": "没这个资产（是不是刚重载过，刷新一下）"}, status=404)
    if (target.get("kind") or "character") != "character":
        return web.json_response({"ok": False, "error": "只有人物资产能挂音色音频"}, status=400)

    aname = target.get("name") or target.get("id") or aid
    ext = os.path.splitext(filename)[1].lower()
    if ext not in _AUDIO_EXT:
        ext = ".wav"
    adir = os.path.join(pdir, "音频")
    os.makedirs(adir, exist_ok=True)
    dest = _safe_child(pdir, f"音频/{aname}{ext}")
    # 换格式（.mp3 → .wav）时老文件要删掉，不然 _voice_audio_file 可能先命中老后缀
    removed = []
    for old in _AUDIO_EXT:
        p = os.path.join(adir, aname + old)
        if os.path.isfile(p) and os.path.realpath(p) != os.path.realpath(dest):
            try:
                os.remove(p)
                removed.append(os.path.basename(p))
            except OSError:
                pass
    tmp = dest + ".uploading"
    with open(tmp, "wb") as fh:
        fh.write(blob)
    os.replace(tmp, dest)

    rel = f"音频/{aname}{ext}"
    for bpath, board in boards:
        touched = False
        for a in (board.get("assets") or []):
            if (a.get("id") == target.get("id")) or (a.get("name") or "") == aname:
                if a.get("kind") == "character" and a.get("voiceFile") != rel:
                    a["voiceFile"] = rel
                    # 换了一段新录音：旧的起止秒数对新文件没意义，清回整段
                    a.pop("voiceStart", None)
                    a.pop("voiceEnd", None)
                    touched = True
        # 挂上音频 = 视频提示词里他的音色句必须改成 <Audio N>（用户 2026-12-12 要求：
        # 传了声音就不许再写角色固定音色那段），所以 board 的每段提示词跟着重写
        if sync_voice_refs(board):
            touched = True
        if touched:
            with open(bpath, "w", encoding="utf-8") as fh:
                json.dump(board, fh, ensure_ascii=False, indent=1)
            # txt 里那行「音色音频：」跟着重写，人看文件也知道挂上了
            try:
                _write_text(PostPaths(pdir, _board_post(bpath)).prompt, render_prompt_txt(board))
            except Exception:  # noqa: BLE001
                pass

    st = os.stat(dest)
    return web.json_response({
        "ok": True, "rel": rel, "removed": removed,
        "mtime": int(st.st_mtime * 1000), "size": st.st_size,
        "project": build_project(name, fields.get("post") or ""),
    })


@routes.post("/drama3/api/asset/voice/trim")
async def _api_asset_voice_trim(request):
    """存人物音色音频的裁剪区间（面板上那两条竖线）。

    body: {name, id, post, start: 起秒, end: 止秒 或 null（到结尾）, dur: 音频总时长（可选，用于夹范围）}
    写进这部剧每一部分 board 的同名人物（声音是全剧共用的），并重写各自的提示词 txt。
    起 0 + 止 null = 整段，直接把两个字段删掉，board 不留冗余。
    """
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return web.json_response({"ok": False, "error": "body 不是 JSON"}, status=400)
    name = body.get("name") or ""
    aid = (body.get("id") or "").strip()
    try:
        pdir = find_project(name)
    except Exception as err:  # noqa: BLE001
        return web.json_response({"ok": False, "error": str(err)}, status=404)

    dur = body.get("dur")
    try:
        dur = float(dur) if dur not in (None, "") else None
    except (TypeError, ValueError):
        dur = None
    start, end = _audio_trim(body.get("start"), body.get("end"), dur)

    boards = _load_all_boards(pdir)
    target, aname = None, ""
    for _bpath, board in boards:
        for a in (board.get("assets") or []):
            if aid and a.get("id") == aid:
                target = a
                break
        if target is not None:
            break
    if target is None:
        return web.json_response({"ok": False, "error": "没这个资产（刷新一下再试）"}, status=404)
    if (target.get("kind") or "character") != "character":
        return web.json_response({"ok": False, "error": "只有人物资产有音色音频"}, status=400)
    aname = target.get("name") or aid

    for bpath, board in boards:
        touched = False
        for a in (board.get("assets") or []):
            if a.get("kind") != "character":
                continue
            if (a.get("id") != target.get("id")) and (a.get("name") or "") != aname:
                continue
            if start <= 0 and end is None:
                if "voiceStart" in a or "voiceEnd" in a:
                    a.pop("voiceStart", None)
                    a.pop("voiceEnd", None)
                    touched = True
            elif a.get("voiceStart") != start or a.get("voiceEnd") != end:
                a["voiceStart"] = start
                a["voiceEnd"] = end
                touched = True
        if touched:
            with open(bpath, "w", encoding="utf-8") as fh:
                json.dump(board, fh, ensure_ascii=False, indent=1)
            try:
                _write_text(PostPaths(pdir, _board_post(bpath)).prompt, render_prompt_txt(board))
            except Exception:  # noqa: BLE001
                pass

    return web.json_response({
        "ok": True, "start": start, "end": end, "name": aname,
        "project": build_project(name, body.get("post") or ""),
    })


@routes.post("/drama3/api/asset/voice/delete")
async def _api_asset_voice_delete(request):
    """删掉人物上传的音色音频（只删 音频/ 下这个文件，并清空 board 里的 voiceFile）。"""
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return web.json_response({"ok": False, "error": "body 不是 JSON"}, status=400)
    name = body.get("name") or ""
    aid = (body.get("id") or "").strip()
    try:
        pdir = find_project(name)
    except Exception as err:  # noqa: BLE001
        return web.json_response({"ok": False, "error": str(err)}, status=404)

    boards = _load_all_boards(pdir)
    target = None
    for _bpath, board in boards:
        for a in (board.get("assets") or []):
            if aid and a.get("id") == aid:
                target = a
                break
        if target is not None:
            break
    if target is None:
        return web.json_response({"ok": False, "error": "没这个资产"}, status=404)

    aname = target.get("name") or aid
    gone = []
    rel = (target.get("voiceFile") or "").strip().replace("\\", "/")
    cands = [rel] if rel else []
    cands += [f"音频/{aname}{ext}" for ext in _AUDIO_EXT]
    for c in cands:
        try:
            p = _safe_child(pdir, c)
        except Exception:  # noqa: BLE001
            continue
        if os.path.isfile(p):
            try:
                os.remove(p)
                gone.append(os.path.basename(p))
            except OSError:
                pass
    for bpath, board in boards:
        touched = False
        for a in (board.get("assets") or []):
            if (a.get("id") == aid) or (a.get("name") or "") == aname:
                if a.get("voiceFile"):
                    a["voiceFile"] = ""
                    a.pop("voiceStart", None)
                    a.pop("voiceEnd", None)
                    touched = True
        # 音频没了 → 提示词里那句 <Audio N> 退回照抄固定音色描述
        if sync_voice_refs(board):
            touched = True
        if touched:
            with open(bpath, "w", encoding="utf-8") as fh:
                json.dump(board, fh, ensure_ascii=False, indent=1)
            try:
                _write_text(PostPaths(pdir, _board_post(bpath)).prompt, render_prompt_txt(board))
            except Exception:  # noqa: BLE001
                pass
    return web.json_response({"ok": True, "removed": gone,
                             "project": build_project(name, body.get("post") or "")})


@routes.post("/drama3/api/asset/upload")
async def _api_asset_upload(request):
    """画布节点上的「选择文件上传」：按 剧名 + 资产名 覆盖 资产图/<名字>.<ext>。

    和 /asset/replace 的区别：那边要 board.json 里的资产 id，这边只认名字，
    所以画布上随便一个资产名都能传图，不要求它已经在 board 里登记过。
    """
    reader = await request.multipart()
    fields, blob, filename = {}, None, ""
    async for part in reader:
        if part.name == "file":
            filename = part.filename or "upload.png"
            blob = await part.read()
        else:
            fields[part.name] = await part.text()
    if not blob:
        return web.json_response({"ok": False, "error": "没收到文件"}, status=400)

    name = _clean_token(fields.get("name") or "")
    if not name:
        return web.json_response({"ok": False, "error": "资产名留空"}, status=400)
    stem, ext = os.path.splitext(name)
    ext = (ext or os.path.splitext(filename)[1] or ".png").lower()
    if ext not in _IMG_EXT:
        ext = ".png"
    stem = stem or name

    try:
        pdir = _project_dir(fields.get("project") or "")
    except Exception as err:  # noqa: BLE001
        return web.json_response({"ok": False, "error": str(err)}, status=404)

    adir = os.path.join(pdir, "资产图")
    os.makedirs(adir, exist_ok=True)
    dest = _safe_child(pdir, f"资产图/{stem}{ext}")

    # 同名但别的后缀（老图是 .png、这次传 .jpg）要删掉，否则 _asset_file 还会先命中老图
    removed = []
    for old in _IMG_EXT:
        p = os.path.join(adir, stem + old)
        if os.path.isfile(p) and os.path.realpath(p) != os.path.realpath(dest):
            try:
                os.remove(p)
                removed.append(os.path.basename(p))
            except OSError:
                pass

    tmp = dest + ".uploading"
    with open(tmp, "wb") as fh:
        fh.write(blob)
    os.replace(tmp, dest)          # 原子替换，前端轮询不会读到半个文件

    # board 里有同名资产就把 file 字段对齐（所有部分一起对齐），面板那边也就跟着显示
    note = ""
    boards = _load_all_boards(pdir)
    n_boards = 0
    for bpath, board in boards:
        hit = None
        for a in (board.get("assets") or []):
            if (a.get("name") or "").strip() == stem:
                hit = a
                break
        if hit is not None:
            hit["file"] = f"资产图/{stem}{ext}"
            try:
                with open(bpath, "w", encoding="utf-8") as fh:
                    json.dump(board, fh, ensure_ascii=False, indent=1)
                n_boards += 1
            except Exception:  # noqa: BLE001
                pass
    if n_boards:
        note = f"已同步 {n_boards} 份 board"

    st = os.stat(dest)
    return web.json_response({
        "ok": True,
        "name": stem,
        "rel": f"资产图/{stem}{ext}",
        "removed": removed,
        "note": note,
        "mtime": int(st.st_mtime * 1000),
        "size": st.st_size,
    })


@routes.post("/drama3/api/focus")
async def _api_focus(request):
    """让短剧面板「当前项目」切成指定项目（技能建完工作流后调这个）。

    只切项目，**不弹面板**（用户 2026-12-05 明确要求：技能建图时别把短剧页面顶出来，
    用户自己点顶部「短剧」按钮才打开；面板本来就开着的话，就地在里面切过去）。

    实现：send_sync 推 `drama3.open`，`open: False` 让 drama_panel.js 只写
    localStorage、面板开着才 postMessage 让 iframe 换项目，关着就什么都不做。
    """
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return web.json_response({"ok": False, "error": "body 不是 JSON"}, status=400)
    name = _clean_token(str(body.get("project") or ""))
    if not name:
        return web.json_response({"ok": False, "error": "没给 project"}, status=400)
    try:
        pdir = find_project(name)
    except FileNotFoundError as err:
        return web.json_response({"ok": False, "error": str(err)}, status=404)
    sent = False
    try:
        PromptServer.instance.send_sync(
            "drama3.open", {"project": os.path.basename(pdir), "open": False})
        sent = True
    except Exception as err:  # noqa: BLE001
        print(f"[drama3] 推面板切换事件失败：{err}")
    print(f"[drama3][切换] 面板当前项目={os.path.basename(pdir)} sent={sent}（不弹窗）")
    return web.json_response({"ok": sent, "project": os.path.basename(pdir), "opened": False})


# --------------------------------------------------------------------------- #
# 素材库：独立页面 + 上传 / 分类 / 列表 / 图片
# --------------------------------------------------------------------------- #
@routes.get("/drama3/library")
async def _library_page(request):
    path = os.path.join(NODE_DIR, "web", "library.html")
    return web.FileResponse(path, headers={"Cache-Control": "no-store"})


@routes.get("/drama3/api/library")
async def _api_library_list(request):
    swept = _library_sweep_root()
    cats = _library_categories()
    items = []
    for cat in cats:
        d = os.path.join(LIB_DIR, cat)
        if not os.path.isdir(d):
            continue
        for fn in sorted(os.listdir(d)):
            if os.path.splitext(fn)[1].lower() not in _IMG_EXT:
                continue
            p = os.path.join(d, fn)
            st = os.stat(p)
            rel = f"{cat}/{fn}"
            items.append(_library_item(rel, cat, fn, st))
    items.sort(key=lambda x: (cats.index(x["cat"]), x["name"]))
    return web.json_response({"ok": True, "categories": cats, "items": items,
                              "root": LIB_DIR, "rootLabel": LIB_DIR_LABEL, "swept": swept})


@routes.get("/drama3/api/library/config")
async def _api_library_config_get(request):
    return web.json_response({
        "ok": True, "root": LIB_DIR, "label": LIB_DIR_LABEL,
        "defaultRoot": DEFAULT_LIB_DIR, "defaultLabel": _lib_label(DEFAULT_LIB_DIR),
        "exists": os.path.isdir(LIB_DIR),
    })


@routes.post("/drama3/api/library/config")
async def _api_library_config_set(request):
    """设置素材库路径：可以填 ComfyUI 内的相对路径，也可以填完整的绝对路径。

    保存后立刻生效（改模块级 LIB_DIR），可选把原路径下的素材一起搬过来。
    """
    global LIB_DIR, LIB_DIR_LABEL
    try:
        data = await request.json()
    except Exception:  # noqa: BLE001
        return web.json_response({"ok": False, "error": "请求格式不对"}, status=400)

    raw = str(data.get("root") or "").strip().strip('"').strip("'")
    move = bool(data.get("move"))

    if not raw or raw in (".", "__default__"):
        target = DEFAULT_LIB_DIR
    else:
        norm = raw.replace("\\", "/")
        if ".." in norm.split("/"):
            return web.json_response({"ok": False, "error": "路径里不能出现 .."}, status=400)
        if os.path.isabs(raw) or re.match(r"^[A-Za-z]:", raw):
            target = os.path.abspath(raw)
        else:
            target = os.path.abspath(os.path.join(BASE, raw))

    if os.path.isfile(target):
        return web.json_response(
            {"ok": False, "error": f"这个路径是个文件不是文件夹：{target}"}, status=400)
    try:
        os.makedirs(target, exist_ok=True)
        probe = os.path.join(target, ".drama3_write_test")
        with open(probe, "w", encoding="utf-8") as fh:
            fh.write("ok")
        os.remove(probe)
    except Exception as exc:  # noqa: BLE001
        return web.json_response(
            {"ok": False, "error": f"这个文件夹建不了或写不进去：{exc}"}, status=400)

    old = LIB_DIR
    moved = 0
    if move and os.path.abspath(old) != os.path.abspath(target) and os.path.isdir(old):
        try:
            for fn in os.listdir(old):
                src, dst = os.path.join(old, fn), os.path.join(target, fn)
                if os.path.exists(dst):
                    continue
                shutil.move(src, dst)
                moved += 1
        except Exception as exc:  # noqa: BLE001
            print(f"[drama3][素材库] 往新路径搬素材出错（路径照样生效）：{exc}")

    try:
        _save_library_config(target)
    except Exception as exc:  # noqa: BLE001
        return web.json_response({"ok": False, "error": f"设置写盘失败：{exc}"}, status=500)

    LIB_DIR = target
    LIB_DIR_LABEL = _lib_label(target)
    os.makedirs(LIB_DIR, exist_ok=True)
    print(f"[drama3][素材库] 路径已改 -> {LIB_DIR_LABEL}（{LIB_DIR}），搬过来 {moved} 项")
    return web.json_response({"ok": True, "root": LIB_DIR, "label": LIB_DIR_LABEL,
                              "moved": moved, "exists": True})


@routes.get("/drama3/api/library/media")
async def _api_library_media(request):
    rel = request.query.get("path") or ""
    try:
        p = _library_file(rel)
    except Exception as err:
        return web.Response(status=404, text=str(err))
    resp = web.FileResponse(p)
    ctype, _ = mimetypes.guess_type(p)
    if ctype:
        resp.headers["Content-Type"] = ctype
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@routes.post("/drama3/api/multi/upload")
async def _api_multi_upload(request):
    """多图载入节点本地上传：只存 `input/_多图载入上传/`，**不进素材库、不进 output**。

    节点只是把图按顺序喂给下游，上传的图属于这个节点的输入：
      · 混进素材库会把「人物/场景/道具」污染成一堆临时图；
      · 放进 output 会把成品目录堆满（用户 2026-12-07 反馈），所以跟 LoadImage 一样放 input。
    内容完全相同的图直接复用已有文件，反复上传同一张不会越攒越多。
    """
    reader = await request.multipart()
    files = []
    async for part in reader:
        if part.name == "file":
            files.append((part.filename or "upload.png", await part.read()))
    if not files:
        return web.json_response({"ok": False, "error": "没收到文件"}, status=400)
    _migrate_drmi_once()
    os.makedirs(DRMI_DIR, exist_ok=True)

    out = []
    reused = 0
    for filename, blob in files:
        # ① 先看库里有没有一模一样的：有就复用，不再落盘
        name = _drmi_find_same(blob)
        is_reuse = bool(name)
        if is_reuse:
            reused += 1
        else:
            stem, ext = os.path.splitext(os.path.basename(filename))
            ext = (ext or ".png").lower()
            if ext not in _IMG_EXT:
                ext = ".png"
            stem = _clean_token(stem) or f"image{int(time.time() * 1000) % 1000000}"
            # 同名不同图才加 -2 / -3
            for i in range(1, 200):
                name = f"{stem}{ext}" if i == 1 else f"{stem}-{i}{ext}"
                dest = _safe_child(DRMI_DIR, name)
                if not os.path.exists(dest):
                    break
            tmp = dest + ".uploading"
            with open(tmp, "wb") as fh:
                fh.write(blob)
            os.replace(tmp, dest)
            _drmi_hash_cache.pop(dest, None)
        st = os.stat(os.path.join(DRMI_DIR, name))
        out.append({
            "rel": name, "name": name, "dir": "多图载入上传", "reused": is_reuse,
            "url": f"/drama3/api/multi/media?path={quote(name)}",
            "size": st.st_size, "mtime": int(st.st_mtime * 1000),
        })
    print(f"[drama3][多图载入] 上传 {len(out)} 张（复用 {reused}）-> {DRMI_DIR}")
    return web.json_response({"ok": True, "items": out})


@routes.get("/drama3/api/multi/media")
async def _api_multi_media(request):
    """多图载入的缩略图：上传目录优先，老路径回落到素材库。"""
    rel = request.query.get("path") or ""
    try:
        p = _drmi_file(rel)
    except Exception as err:  # noqa: BLE001
        return web.Response(status=404, text=str(err))
    resp = web.FileResponse(p)
    ctype, _ = mimetypes.guess_type(p)
    if ctype:
        resp.headers["Content-Type"] = ctype
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@routes.post("/drama3/api/library/upload")
async def _api_library_upload(request):
    """上传一张或多张图到素材库分类；返回相对路径供多图载入节点直接用。"""
    reader = await request.multipart()
    fields, files = {}, []
    async for part in reader:
        if part.name == "file":
            files.append((part.filename or "upload.png", await part.read()))
        else:
            fields[part.name] = await part.text()
    if not files:
        return web.json_response({"ok": False, "error": "没收到文件"}, status=400)
    cat = _clean_token(fields.get("category") or "其他") or "其他"
    cats = _library_categories()
    if cat not in cats:                       # 新分类直接从上传入口建
        cats.append(cat)
        try:
            with open(os.path.join(LIB_DIR, "categories.json"), "w", encoding="utf-8") as fh:
                json.dump({"categories": cats}, fh, ensure_ascii=False, indent=1)
        except Exception:
            pass
    folder = os.path.join(_library_root(), cat)
    os.makedirs(folder, exist_ok=True)
    prompt = fields.get("prompt") or ""          # 选填：写进 <分类>/提示词/<同名>.txt
    out = []
    for filename, blob in files:
        stem, ext = os.path.splitext(os.path.basename(filename))
        ext = (ext or ".png").lower()
        if ext not in _IMG_EXT:
            ext = ".png"
        stem = _clean_token(stem) or f"image{int(time.time() * 1000) % 100000000}"
        rel = f"{cat}/{stem}{ext}"
        dest = _safe_child(LIB_DIR, rel)
        tmp = dest + ".uploading"
        with open(tmp, "wb") as fh:
            fh.write(blob)
        os.replace(tmp, dest)
        if prompt.strip():                       # 空提示词不建空 txt
            _write_prompt(folder, stem, prompt)
        st = os.stat(dest)
        out.append(_library_item(rel, cat, os.path.basename(dest), st))
    return web.json_response({"ok": True, "category": cat, "items": out})


@routes.post("/drama3/api/library/add")
async def _api_library_add(request):
    """短剧资产 → 素材库（服务端直接拷文件，不走浏览器上传）。

    前端会弹「加入素材库」对话框：分类默认按资产类型选（人物/场景/道具），
    用户可以手动换分类、改素材名；重名时拿 overwrite=1 才允许覆盖。
    """
    try:
        body = await request.json()
    except Exception:
        body = {}
    project = (body.get("project") or body.get("name") or "").strip()
    aid = str(body.get("id") or "")
    aname = (body.get("name") or "").strip()
    kind = (body.get("kind") or "").strip()
    rel = (body.get("rel") or "").replace("\\", "/")
    # 对话框传的：分类（可手改）、素材名（可手改）、是否覆盖重名
    want_cat = _clean_token(body.get("category") or "")
    want_name = _clean_token(body.get("filename") or "")
    overwrite = str(body.get("overwrite") or "").strip().lower() in ("1", "true", "yes", "on")

    try:
        pdir = find_project(project)
    except Exception as err:  # noqa: BLE001
        return web.json_response({"ok": False, "error": str(err)}, status=404)

    # 以 board 里的资产记录为准；客户端传的 kind / rel 只当兜底
    hit = None
    try:
        for no in (list_posts(pdir) or [1]):
            paths = PostPaths(pdir, post_name(no))
            bd = _read_board_safe(paths.board)
            for a in (bd.get("assets") or []):
                if (aid and str(a.get("id")) == aid) or (not aid and aname and a.get("name") == aname):
                    hit = a
                    break
            if hit:
                break
    except Exception as err:  # noqa: BLE001
        print(f"[drama3][素材库] 读 board 失败：{err}")
    if hit:
        kind = hit.get("kind") or kind
        aname = hit.get("name") or aname
        rel = (hit.get("file") or rel).replace("\\", "/")

    if not rel and aname:
        rel = f"资产图/{aname}.png"
    if not rel:
        return web.json_response({"ok": False, "error": "没给资产图路径"}, status=400)
    try:
        src = _safe_child(pdir, rel)
    except Exception as err:  # noqa: BLE001
        return web.json_response({"ok": False, "error": str(err)}, status=400)
    if not os.path.isfile(src):
        return web.json_response({"ok": False, "error": f"资产图还没生成：{rel}"}, status=404)

    # 分类：对话框手选优先；没传就按资产类型自动定（人物/场景/道具，其余→其他）
    cat = want_cat or LIB_CAT_BY_KIND.get(kind, "其他")
    if cat not in _library_categories():          # 兜底：分类目录 + 记录都补上
        cats = _library_categories() + [cat]
        try:
            with open(os.path.join(LIB_DIR, "categories.json"), "w", encoding="utf-8") as fh:
                json.dump({"categories": cats}, fh, ensure_ascii=False, indent=1)
        except Exception:
            pass
    folder = os.path.join(_library_root(), cat)
    os.makedirs(folder, exist_ok=True)

    stem = _clean_token(want_name or aname or os.path.splitext(os.path.basename(rel))[0]) or "asset"
    ext = os.path.splitext(rel)[1].lower()
    if ext not in _IMG_EXT:
        ext = ".png"
    # 对话框里用户可能连后缀一起写，按源图后缀收口，别存成 姓名.png.png
    for e in _IMG_EXT:
        if stem.lower().endswith(e):
            stem = stem[: -len(e)].strip(" .")
            break
    if not stem:
        stem = "asset"

    if want_name:
        # 对话框路径：名字用户定死，重名不自动改名 —— 同图直接复用，不同图必须 overwrite
        name = f"{stem}{ext}"
        lib_rel = f"{cat}/{name}"
        dest = _safe_child(folder, name)
        existed = False
        if os.path.isfile(dest):
            if _same_bytes(src, dest):
                existed = True
            elif not overwrite:
                return web.json_response({
                    "ok": False, "code": "exists", "error": "该分类下已有同名素材",
                    "category": cat, "name": name, "rel": lib_rel,
                }, status=409)
    else:
        # 老路径（后端自动定名）：同名同内容复用，同名不同内容加 -2 / -3，不覆盖
        lib_rel, dest, existed = "", "", False
        for i in range(1, 100):
            name = f"{stem}{ext}" if i == 1 else f"{stem}-{i}{ext}"
            dest = _safe_child(folder, name)
            lib_rel = f"{cat}/{name}"
            if not os.path.exists(dest):
                break
            if _same_bytes(src, dest):
                existed = True
                break

    replaced = (not existed) and os.path.isfile(dest)
    if not existed:
        tmp = dest + ".copying"
        shutil.copy2(src, tmp)
        os.replace(tmp, dest)
    # 提示词一起带进来（用户要求：从短剧页面加资产到素材库时把提示词也存上）
    # 只有请求里真的带了 prompt 字段才动 txt，避免没传时把库里已有提示词清空
    if "prompt" in body:
        _write_prompt(folder, os.path.splitext(name)[0], str(body.get("prompt") or ""))
    st = os.stat(dest)
    item = _library_item(lib_rel, cat, os.path.basename(dest), st)
    print(f"[drama3][素材库] 资产入库 kind={kind} -> {cat} {lib_rel} "
          f"({'已存在同图' if existed else ('已替换' if replaced else '已拷贝')})")
    return web.json_response({"ok": True, "category": cat, "kind": kind,
                              "reused": existed, "replaced": replaced, "item": item})


@routes.post("/drama3/api/library/prompt")
async def _api_library_prompt(request):
    """素材提示词：存到 `<分类>/提示词/<素材同名>.txt`；传空字符串 = 删掉该 txt。"""
    try:
        body = await request.json()
    except Exception:
        body = {}
    rel = (body.get("rel") or "").replace("\\", "/")
    text = str(body.get("prompt") or "")
    try:
        p = _library_file(rel)
    except Exception as err:  # noqa: BLE001
        return web.json_response({"ok": False, "error": str(err)}, status=404)
    cat_folder = os.path.dirname(p)
    stem = os.path.splitext(os.path.basename(p))[0]
    try:
        saved = _write_prompt(cat_folder, stem, text)
    except Exception as err:  # noqa: BLE001
        return web.json_response({"ok": False, "error": str(err)}, status=500)
    rel_txt = f"{os.path.basename(cat_folder)}/{LIB_PROMPT_DIR}/{stem}.txt"
    return web.json_response({"ok": True, "prompt": saved, "hasPrompt": bool(saved),
                              "txt": rel_txt})


@routes.post("/drama3/api/library/replace")
async def _api_library_replace(request):
    """换掉素材库里那张图：分类/文件名/提示词都不动，只覆盖图片内容。"""
    reader = await request.multipart()
    fields, blob = {}, None
    async for part in reader:
        if part.name == "file":
            blob = await part.read()
        else:
            fields[part.name] = await part.text()
    rel = (fields.get("rel") or "").replace("\\", "/")
    if blob is None:
        return web.json_response({"ok": False, "error": "没收到新图片"}, status=400)
    try:
        dest = _library_file(rel)
    except Exception as err:  # noqa: BLE001
        return web.json_response({"ok": False, "error": str(err)}, status=404)
    tmp = dest + ".replacing"
    with open(tmp, "wb") as fh:
        fh.write(blob)
    os.replace(tmp, dest)
    cat = os.path.basename(os.path.dirname(dest))
    st = os.stat(dest)
    item = _library_item(rel, cat, os.path.basename(dest), st)
    print(f"[drama3][素材库] 已替换图片 {rel}（提示词保留）")
    return web.json_response({"ok": True, "item": item})


@routes.post("/drama3/api/library/category")
async def _api_library_category(request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    name = _clean_token(body.get("name") or "")
    if not name:
        return web.json_response({"ok": False, "error": "分类名留空"}, status=400)
    cats = _library_categories()
    if name not in cats:
        cats.append(name)
        try:
            with open(os.path.join(LIB_DIR, "categories.json"), "w", encoding="utf-8") as fh:
                json.dump({"categories": cats}, fh, ensure_ascii=False, indent=1)
        except Exception as err:
            return web.json_response({"ok": False, "error": str(err)}, status=500)
    os.makedirs(os.path.join(_library_root(), name), exist_ok=True)
    return web.json_response({"ok": True, "categories": cats})


@routes.post("/drama3/api/library/delete")
async def _api_library_delete(request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    rel = body.get("rel") or ""
    try:
        p = _safe_child(_library_root(), rel)
    except Exception as err:
        return web.json_response({"ok": False, "error": str(err)}, status=400)
    if os.path.isfile(p):
        os.remove(p)
    # 同名的提示词 txt 一起删，别在「提示词」文件夹里留孤儿
    try:
        _write_prompt(os.path.dirname(p), os.path.splitext(os.path.basename(p))[0], "")
    except Exception:  # noqa: BLE001
        pass
    return web.json_response({"ok": True})


# --------------------------------------------------------------------------- #
# 窗口几何记忆：短剧面板 / 素材库两个浮窗的大小 + 位置
# --------------------------------------------------------------------------- #
# 为什么还要存服务端（前端已经有一份 localStorage）：
#   localStorage 是按「协议 + 主机 + 端口」隔离的，换端口（8188 → 8189）、
#   换浏览器、清缓存、换实例，那份额外的窗口布局就全丢了，用户每次都得重新拖。
#   存到插件目录下的 win_geom.json，语义就是「这个 ComfyUI 实例记住自己这两个窗口」，
#   与是谁、从哪个端口打开无关。localStorage 继续留着当**即时缓存**：
#   打开时同步读到，先把窗口摆到位，不用等接口回来才闪一下。
WIN_GEOM_FILE = os.path.join(NODE_DIR, "win_geom.json")
_WIN_SLOTS = ("panel", "lib")


def _clean_geom(g):
    """把一份几何洗成 {w,h,left,top,ts}；不合法返回 None。left/top 允许是负数（窗口可以有一部分在视口外）。"""
    if not isinstance(g, dict):
        return None
    try:
        w = int(round(float(g.get("w") or 0)))
        h = int(round(float(g.get("h") or 0)))
        left = int(round(float(g.get("left") or 0)))
        top = int(round(float(g.get("top") or 0)))
        ts = int(g.get("ts") or 0)
    except (TypeError, ValueError):
        return None
    if w < 200 or h < 200 or w > 20000 or h > 20000:
        return None
    return {"w": w, "h": h, "left": left, "top": top, "ts": ts}


def load_win_geom() -> dict:
    out = {k: None for k in _WIN_SLOTS}
    try:
        with open(WIN_GEOM_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:  # noqa: BLE001 —— 文件没有/坏了都当没存过
        return out
    if isinstance(data, dict):
        for k in _WIN_SLOTS:
            g = _clean_geom(data.get(k))
            if g:
                out[k] = g
    return out


def save_win_geom(which: str, geom: dict) -> dict:
    cur = load_win_geom()
    cur[which] = geom
    try:
        os.makedirs(NODE_DIR, exist_ok=True)
        tmp = WIN_GEOM_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(cur, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, WIN_GEOM_FILE)
    except OSError as err:
        print(f"[drama3][窗口] 几何写不进去：{err}")
    return cur


@routes.get("/drama3/api/win")
async def _api_win_get(request):
    return web.json_response({"ok": True, **load_win_geom()})


@routes.post("/drama3/api/win")
async def _api_win_post(request):
    """存一个窗口的几何。前端用 sendBeacon 在关页面时也会打过来，所以这里对 body 宽松点。"""
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return web.json_response({"ok": False, "error": "body 不是 JSON"}, status=400)
    if not isinstance(body, dict):
        return web.json_response({"ok": False, "error": "body 不是对象"}, status=400)
    which = "lib" if (body.get("which") or "panel") == "lib" else "panel"
    geom = _clean_geom(body.get("geom"))
    if not geom:
        return web.json_response({"ok": False, "error": "geom 不合法"}, status=400)
    cur = save_win_geom(which, geom)
    print(f"[drama3][窗口] 记住 {which} = {geom}")
    return web.json_response({"ok": True, **cur})


@routes.get("/drama3/ui")
async def _ui(request):
    path = os.path.join(NODE_DIR, "web", "panel.html")
    return web.FileResponse(path, headers={"Cache-Control": "no-store"})


# --------------------------------------------------------------------------- #
# 节点
# --------------------------------------------------------------------------- #
class Drama3PanelNode:
    """执行它 = 让前端把短剧面板弹出来，同时把当前项目名往后传。"""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "project": ("STRING", {"default": "", "multiline": False,
                                       "tooltip": "剧名；留空则面板打开上次看的项目"}),
            },
            "optional": {
                "open_panel": ("BOOLEAN", {"default": True}),
            },
        }

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("project",)
    FUNCTION = "run"
    CATEGORY = "🎬 短剧"
    OUTPUT_NODE = True
    DESCRIPTION = "打开短剧面板（剧本 / 提示词 / 资产 / 视频）"

    def run(self, project="", open_panel=True):
        proj = (project or "").strip()
        if not proj:
            try:
                items = list_projects()
                proj = items[0]["name"] if items else ""
            except Exception:  # noqa: BLE001
                proj = ""
        if open_panel:
            try:
                PromptServer.instance.send_sync("drama3.open", {"project": proj})
            except Exception:  # noqa: BLE001
                pass
        return {"ui": {"text": [proj]}, "result": (proj,)}


# --------------------------------------------------------------------------- #
# 项目文件定位（资产图 / 视频节点用）
# --------------------------------------------------------------------------- #
_IMG_EXT = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
_BAD_CHARS = '<>:"|?*'


def _clean_token(text: str) -> str:
    """把界面上填的名字洗成安全的单段路径：只留最后一段，去掉非法字符。"""
    s = (text or "").strip().replace("\\", "/").split("/")[-1]
    for ch in _BAD_CHARS:
        s = s.replace(ch, "")
    return s.strip(" .")


def _project_dir(project: str) -> str:
    token = _clean_token(project)
    if token:
        for root in roots():
            d = os.path.join(root, token)
            if os.path.isdir(d):
                return d
        raise FileNotFoundError(f"output 下没有项目「{token}」")
    items = list_projects()
    if not items:
        raise FileNotFoundError("output 下还没有短剧项目")
    return os.path.join(items[0]["root"], items[0]["name"])


def _asset_file(project: str, name: str) -> tuple:
    """按剧名 + 资产名找到 资产图/ 里的那张图，返回 (项目目录, 图片绝对路径)。"""
    pdir = _project_dir(project)
    stem = _clean_token(name)
    if not stem:
        raise FileNotFoundError("资产名留空")
    adir = os.path.join(pdir, "资产图")
    cand = ([stem] if os.path.splitext(stem)[1].lower() in _IMG_EXT
            else [stem + e for e in _IMG_EXT])
    for fn in cand:
        p = os.path.join(adir, fn)
        if os.path.isfile(p):
            return pdir, p
    if os.path.isdir(adir):
        low = {f.lower(): f for f in os.listdir(adir)}
        for fn in cand:
            hit = low.get(fn.lower())
            if hit:
                return pdir, os.path.join(adir, hit)
    raise FileNotFoundError(f"{os.path.basename(pdir)}/资产图 里没有「{stem}」")


def _load_image_tensor(path: str):
    """读图成 ComfyUI 的 IMAGE(1,H,W,3) + MASK(1,H,W)，带 alpha 时 mask = 1-alpha。"""
    from PIL import Image, ImageOps
    import numpy as np
    import torch

    img = Image.open(path)
    img = ImageOps.exif_transpose(img)
    if img.mode == "I":
        img = img.point(lambda i: i * (1 / 255))
    has_alpha = "A" in img.getbands()
    alpha = None
    if has_alpha:
        alpha = np.array(img.getchannel("A")).astype(np.float32) / 255.0
    arr = np.array(img.convert("RGB")).astype(np.float32) / 255.0
    image = torch.from_numpy(arr)[None,]
    if alpha is not None:
        mask = torch.from_numpy(1.0 - alpha)[None,]
    else:
        mask = torch.zeros((1, 64, 64), dtype=torch.float32)
    return image, mask


@routes.get("/drama3/api/asset/stat")
async def _api_asset_stat(request):
    """给画布上的资产图节点轮询用：一次问多个资产名，回 mtime + 访问地址。"""
    project = request.query.get("project") or ""
    names = [n for n in (request.query.get("names") or "").split(",") if n.strip()]
    items = {}
    for nm in names:
        try:
            pdir, path = _asset_file(project, nm)
            st = os.stat(path)
            rel = os.path.relpath(path, pdir).replace("\\", "/")
            items[nm] = {
                "exists": True,
                "mtime": int(st.st_mtime * 1000),
                "size": st.st_size,
                "rel": rel,
                "project": os.path.basename(pdir),
                "url": f"/drama3/api/media?project={quote(os.path.basename(pdir))}"
                       f"&path={quote(rel)}",
            }
        except Exception as err:  # noqa: BLE001
            items[nm] = {"exists": False, "error": str(err)}
    return web.json_response({"ok": True, "items": items})


@routes.get("/drama3/api/latent/stat")
async def _api_latent_stat(request):
    """一采 latent 缓存统计：本项目多少段 / 多大，全部项目多少段 / 多大。

    只统计 `output/<剧名>/latent/*.avlatent`，不碰资产图和成片。
    """
    project = (request.query.get("project") or "").strip()

    def scan(pdir: str) -> dict:
        d = os.path.join(pdir, LATENT_DIR)
        count, size = 0, 0
        if os.path.isdir(d):
            for fn in os.listdir(d):
                if not fn.lower().endswith(".avlatent"):
                    continue
                try:
                    size += os.stat(os.path.join(d, fn)).st_size
                    count += 1
                except OSError:
                    pass
        return {"count": count, "bytes": size}

    proj = {"count": 0, "bytes": 0}
    if project:
        try:
            proj = scan(_project_dir(project))
        except Exception:  # noqa: BLE001 —— 项目还没建就报 0，别让面板红
            pass

    total = {"count": 0, "bytes": 0}
    for root in roots():
        try:
            names = os.listdir(root)
        except OSError:
            continue
        for nm in names:
            p = os.path.join(root, nm)
            if not os.path.isdir(p) or not os.path.isdir(os.path.join(p, LATENT_DIR)):
                continue
            one = scan(p)
            total["count"] += one["count"]
            total["bytes"] += one["bytes"]
    return web.json_response({"ok": True, "project": proj, "total": total})


@routes.post("/drama3/api/latent/clear")
async def _api_latent_clear(request):
    """清空一采 latent 缓存。body: {project: "剧名"} 只清这一部，{all: true} 清全部。"""
    body = {}
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        pass
    all_ = bool(body.get("all"))
    name = (body.get("project") or "").strip()

    targets = []
    if all_:
        for root in roots():
            try:
                for nm in os.listdir(root):
                    p = os.path.join(root, nm)
                    if os.path.isdir(p) and os.path.isdir(os.path.join(p, LATENT_DIR)):
                        targets.append(p)
            except OSError:
                continue
    elif name:
        targets = [_project_dir(name)]
    else:
        return web.json_response({"ok": False, "error": "要么给 project，要么 all=true"}, status=400)

    removed, freed = 0, 0
    for pdir in targets:
        d = os.path.join(pdir, LATENT_DIR)
        if not os.path.isdir(d):
            continue
        for fn in os.listdir(d):
            if not fn.lower().endswith(".avlatent"):
                continue
            path = os.path.join(d, fn)
            try:
                freed += os.stat(path).st_size
                os.remove(path)
                removed += 1
            except OSError as err:
                print(f"[短剧][latent] 删不掉 {path}: {err}")
    print(f"[短剧][latent] 清空缓存：{removed} 个 / {round(freed / 1048576, 1)} MB"
          f"（{'全部项目' if all_ else name}）")
    return web.json_response({"ok": True, "removed": removed, "bytes": freed})


@routes.get("/drama3/api/video/stat")
async def _api_video_stat(request):
    """给画布上的「视频保存」节点轮询用：一次问多个段名，回文件在不在 + 地址。

    为什么要这个接口：以前节点上的视频只靠「存完回传 + 记进节点 properties」，
    重启 ComfyUI 或重新打开工作流，properties 里没有这条就什么都不显示。
    改成每次打开都按 `项目/视频/<名字>.mp4` 查磁盘，文件在就放出来。
    """
    project = request.query.get("project") or ""
    names = [n for n in (request.query.get("names") or "").split(",") if n.strip()]
    items = {}
    for nm in names:
        try:
            pdir = _project_dir(project)
            stem = _clean_token(nm) or "video"
            vdir = os.path.join(pdir, "视频")
            path = None
            for ext in ("mp4", "webm"):          # 同名的两个都有就取新的那个
                cand = os.path.join(vdir, f"{stem}.{ext}")
                if os.path.isfile(cand):
                    if path is None or os.path.getmtime(cand) > os.path.getmtime(path):
                        path = cand
            if not path:
                raise FileNotFoundError(f"视频/{stem}.mp4 还没生成")
            st = os.stat(path)
            rel = os.path.relpath(path, pdir).replace("\\", "/")
            items[nm] = {
                "exists": True,
                "mtime": int(st.st_mtime * 1000),
                "size": st.st_size,
                "rel": rel,
                "name": os.path.basename(path),
                "project": os.path.basename(pdir),
                "url": f"/drama3/api/media?project={quote(os.path.basename(pdir))}"
                       f"&path={quote(rel)}",
            }
        except Exception as err:  # noqa: BLE001
            items[nm] = {"exists": False, "error": str(err)}
    return web.json_response({"ok": True, "items": items})


# --------------------------------------------------------------------------- #
# 节点：资产图加载 / 视频保存
# --------------------------------------------------------------------------- #
class DramaLoadAssetImage:
    """按「剧名 + 资产名」读 output/<剧名>/资产图/<名字>.png。

    和内置 LoadImage 的区别：不认 input 目录、不认上传的临时文件，只认项目里的资产图。
    同名文件被重跑/替换后，`IS_CHANGED` 跟着 mtime 变，节点会重新执行；
    画布上的预览由前端每 3 秒比对一次 mtime，文件一变图就换（不用重新跑）。
    """

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "project": ("STRING", {"default": "", "multiline": False,
                                       "tooltip": "剧名，如 万峰谷之约；留空 = output 下最近改过的项目"}),
                "name": ("STRING", {"default": "", "multiline": False,
                                    "tooltip": "资产名，如 张子枫（不用写扩展名）"}),
            }
        }

    RETURN_TYPES = ("IMAGE", "MASK")
    RETURN_NAMES = ("image", "mask")
    FUNCTION = "run"
    CATEGORY = "🎬 短剧"
    DESCRIPTION = "从项目 资产图/ 里按名字取图；同名文件被替换后自动更新"

    @classmethod
    def IS_CHANGED(cls, project="", name="", **kwargs):
        try:
            _pdir, path = _asset_file(project, name)
            st = os.stat(path)
            return f"{path}|{st.st_mtime_ns}|{st.st_size}"
        except Exception as err:  # noqa: BLE001
            return f"missing|{err}"

    def run(self, project="", name=""):
        pdir, path = _asset_file(project, name)
        image, mask = _load_image_tensor(path)
        st = os.stat(path)
        title = os.path.basename(pdir)
        rel = os.path.relpath(path, pdir).replace("\\", "/")
        print(f"[短剧] 资产图 {title}/{rel} -> {image.shape[2]}x{image.shape[1]}")
        return {
            "ui": {"drama_asset": [{
                "project": title, "name": name, "rel": rel,
                "mtime": int(st.st_mtime * 1000),
                "url": f"/drama3/api/media?project={quote(title)}&path={quote(rel)}",
            }]},
            "result": (image, mask),
        }


class DramaMultiImageLoader:
    """多图载入：最多 9 张参考图，输出 9 个 IMAGE 口（顺序 = 界面上的排列顺序）。

    图片路径由前端写进 images widget（JSON 数组）：
      · 节点上「+」本地上传的 → `input/_多图载入上传/<文件名>`（不进素材库、不进 output）
      · 素材库页挑过来的     → `人物/xxx.png` 这类素材库相对路径（不复制，直接用）
      · 技能建的短剧画布     → `<剧名>/资产图/xxx.png`（相对 output，直接读项目资产图）
    缩放 0 = 不缩放、1 ≈ 100 万像素；对齐 32 = 宽高向下压到 32 的倍数。
    """
    MAX_IMAGES = 9

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "images": ("STRING", {"default": "[]", "multiline": False,
                                      "tooltip": "图片路径的 JSON 数组（节点界面上传的 / 素材库挑的），由界面自动填"}),
                "scale": ("FLOAT", {"default": 0.0, "min": 0.0, "max": 20.0, "step": 0.1,
                                    "tooltip": "0 = 不缩放；1 = 缩放到约 100 万像素"}),
                "align": ("INT", {"default": 32, "min": 1, "max": 256, "step": 1,
                                  "tooltip": "宽高对齐到该倍数，32 = 32 的倍数"}),
            }
        }

    RETURN_TYPES = ("IMAGE",) * MAX_IMAGES
    RETURN_NAMES = tuple(f"image{i + 1}" for i in range(9))   # 类体内推导式看不到类变量，写死 9
    FUNCTION = "run"
    CATEGORY = "🎬 短剧"
    DESCRIPTION = "多图载入：每行 4 个缩略图，9 个图像输出，支持缩放与对齐"

    @classmethod
    def IS_CHANGED(cls, images="[]", scale=0.0, align=32, **kwargs):
        sig = [scale, align]
        try:
            rels = json.loads(images) if isinstance(images, str) else (images or [])
            for rel in rels:
                st = os.stat(_drmi_file(str(rel)))
                sig.append(f"{rel}|{st.st_mtime_ns}|{st.st_size}")
        except Exception as err:
            sig.append(f"err:{err}")
        return "|".join(map(str, sig))

    @staticmethod
    def _fit(image, scale: float, align: int):
        if scale <= 0 and align <= 1:
            return image
        import torch.nn.functional as F
        _, h, w, _ = image.shape
        nw, nh = w, h
        if scale > 0:
            ratio = (float(scale) * 1_000_000.0 / max(1, w * h)) ** 0.5
            nw = max(1, int(round(w * ratio)))
            nh = max(1, int(round(h * ratio)))
        if align > 1:
            nw = max(align, (nw // align) * align)
            nh = max(align, (nh // align) * align)
        if (nw, nh) == (w, h):
            return image
        x = image.permute(0, 3, 1, 2)
        x = F.interpolate(x, size=(nh, nw), mode="bilinear", align_corners=False)
        return x.permute(0, 2, 3, 1)

    def run(self, images="[]", scale=0.0, align=32):
        try:
            rels = json.loads(images) if isinstance(images, str) else list(images or [])
        except Exception:
            rels = []
        if not isinstance(rels, list):
            rels = []
        loaded = []
        for rel in rels[: self.MAX_IMAGES]:
            try:
                image, _mask = _load_image_tensor(_drmi_file(str(rel)))
            except Exception as err:
                print(f"[短剧] 多图载入跳过 {rel!r}：{err}")
                continue
            loaded.append(self._fit(image, float(scale), int(align)))
        if loaded:
            while len(loaded) < self.MAX_IMAGES:
                loaded.append(loaded[0])      # 不足 9 张用第一张补，端口都有合法 tensor
        else:
            import torch
            blank = torch.zeros((1, 64, 64, 3), dtype=torch.float32)
            loaded = [blank] * self.MAX_IMAGES
        print(f"[短剧] 多图载入 {len(rels)} 张 -> 9 个输出，scale={scale} align={align}")
        return tuple(loaded[: self.MAX_IMAGES])


class DramaSaveVideo:
    """把视频存进 output/<剧名>/视频/<名字>.mp4，并让节点一直显示这段视频。

    文件名固定（同名直接覆盖），所以文件系统里的路径不会越攒越乱；
    存完把文件名回给前端，前端记进节点属性里 —— 重启 ComfyUI、重开工作流，
    节点上还是这段视频。
    """

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "video": ("VIDEO",),
                "project": ("STRING", {"default": "", "multiline": False,
                                       "tooltip": "剧名；留空 = output 下最近改过的项目"}),
                "name": ("STRING", {"default": "", "multiline": False,
                                    "tooltip": "视频名，如 PT01E01；留空则叫 video"}),
            },
            "optional": {
                "format": (["mp4", "webm"], {"default": "mp4"}),
            },
        }

    RETURN_TYPES = ("VIDEO",)
    RETURN_NAMES = ("video",)
    FUNCTION = "run"
    OUTPUT_NODE = True
    CATEGORY = "🎬 短剧"
    DESCRIPTION = "存到项目 视频/ 目录并固定文件名；节点上常驻显示最后保存的视频"

    def run(self, video, project="", name="", format="mp4"):
        from comfy_api.latest import Types

        pdir = _project_dir(project)
        title = os.path.basename(pdir)
        stem = _clean_token(name) or "video"
        ext = format if format in ("mp4", "webm") else "mp4"
        vdir = os.path.join(pdir, "视频")
        os.makedirs(vdir, exist_ok=True)
        target = os.path.join(vdir, f"{stem}.{ext}")
        tmp = os.path.join(vdir, f".{stem}.saving.{ext}")
        video.save_to(tmp, format=Types.VideoContainer(ext), codec=Types.VideoCodec("auto"))
        try:
            os.replace(tmp, target)          # 同名覆盖成新片子
        except OSError:
            # 目标正被播放器/面板占用：重试几次，实在换不掉再兜到 视频/_未归档/。
            # 以前直接写 `<名字>_时间戳.mp4`，面板会把这条当成「另一段视频」列出来，
            # 而跳过判断只认 `<段id>.mp4`，于是下一轮又判「没出片」→ 重跑一遍。
            moved = False
            for _ in range(10):
                time.sleep(0.3)
                try:
                    os.replace(tmp, target)
                    moved = True
                    break
                except OSError:
                    try:                     # 目标被锁死就先删再换（同名覆盖本来就是这意思）
                        os.remove(target)
                        os.replace(tmp, target)
                        moved = True
                        break
                    except OSError:
                        continue
            if not moved:
                hold = os.path.join(vdir, "_未归档")
                os.makedirs(hold, exist_ok=True)
                target = os.path.join(hold, f"{stem}_{int(time.time())}.{ext}")
                os.replace(tmp, target)
                print(f"[短剧] 目标视频被占用，这次先放到 {target}（不在面板列表里）")
        mtime = int(os.path.getmtime(target) * 1000)
        size = os.path.getsize(target)
        rel = os.path.relpath(target, pdir).replace("\\", "/")
        print(f"[短剧] 视频已存 {target}（{round(size / 1048576, 1)} MB）")
        return {
            "ui": {"drama_video": [{
                "filename": os.path.basename(target),
                "subfolder": f"{title}/视频",
                "type": "output",
                "project": title, "name": stem,
                "mtime": mtime, "size": size,
                "path": target, "rel": rel,
                # 和轮询接口给同一个地址，前端就不用因为换了 URL 把视频重载一遍
                "url": f"/drama3/api/media?project={quote(title)}&path={quote(rel)}",
            }]},
            "result": (video,),
        }


# --------------------------------------------------------------------------- #
# 节点注册
# --------------------------------------------------------------------------- #
class DramaLoadAudio:
    """读一个音频文件当 AUDIO 输出（参考音频 / 音色音频）。

    路径写法跟「多图载入」一致：**相对 output 根**，技能建图时写
    `<剧名>/音频/<人物>.wav`；也接受 input / 素材库里已有的音频。
    同名文件被替换后 `IS_CHANGED` 跟着 mtime 变，画布上重跑就会读新文件。

    `start` / `end` 是裁剪区间（秒），语义跟太阳「多音频载入」的 trims 一致：
    整段 = 0 / 0；end<=start 或 <=0 = 到结尾。面板人物卡上那两条竖线拖出来的
    就是这两个值，技能建图时直接写进节点。
    """

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "audio": ("STRING", {"default": "", "multiline": False,
                                     "tooltip": "音频相对路径，如 剧名/音频/李耀.wav（相对 output）"}),
                # 裁剪区间：0 / 0 = 整段不裁；end 填 0 或小于 start = 到结尾
                "start": ("FLOAT", {"default": 0.0, "min": 0.0, "max": 3600.0, "step": 0.05,
                                    "tooltip": "从第几秒开始（0 = 从头）"}),
                "end": ("FLOAT", {"default": 0.0, "min": 0.0, "max": 3600.0, "step": 0.05,
                                  "tooltip": "到第几秒结束（0 = 到结尾）"}),
            }
        }

    RETURN_TYPES = ("AUDIO",)
    RETURN_NAMES = ("audio",)
    FUNCTION = "run"
    CATEGORY = "🎬 短剧"
    DESCRIPTION = "按相对路径读一段音频（项目 音频/ 里的人物音色），可裁起止秒数，给 H3 当参考音频"

    @classmethod
    def IS_CHANGED(cls, audio="", start=0.0, end=0.0, **kwargs):
        try:
            st = os.stat(_drmi_file(audio))
            return f"{audio}|{start}|{end}|{st.st_mtime_ns}|{st.st_size}"
        except Exception as err:  # noqa: BLE001
            return f"missing|{err}"

    def run(self, audio="", start=0.0, end=0.0):
        path = _drmi_file(audio)
        # 解码直接借 ComfyUI 自带那份（av 解容器 + f32_pcm），省得自己维护一套
        from comfy_extras.nodes_audio import load as _load_audio_pcm
        waveform, sample_rate = _load_audio_pcm(path)
        total = waveform.shape[-1]
        full_sec = total / max(1, sample_rate)
        s, e = _audio_trim(start, end, full_sec)
        if not (s <= 0 and e is None):
            i0 = max(0, min(max(0, total - 1), int(round(s * sample_rate))))
            i1 = total if e is None else max(i0 + 1, min(total, int(round(e * sample_rate))))
            waveform = waveform[..., i0:i1]
        size = os.path.getsize(path)
        keep = waveform.shape[-1] / max(1, sample_rate)
        print(f"[短剧] 音频 {audio} -> 取 {keep:.2f}s / 全长 {full_sec:.2f}s "
              f"（起 {s:.2f}s 止 {'结尾' if e is None else f'{e:.2f}s'}）"
              f"@{sample_rate}Hz（{round(size / 1024, 1)} KB）")
        return ({"waveform": waveform.unsqueeze(0), "sample_rate": sample_rate},)


# --------------------------------------------------------------------------- #
# 节点注册
# --------------------------------------------------------------------------- #
from . import av_latent_io as _av_io  # noqa: E402 —— 音视频 latent 存 / 取

NODE_CLASS_MAPPINGS = {
    "Drama3Panel": Drama3PanelNode,
    "DramaLoadAssetImage": DramaLoadAssetImage,
    "DramaSaveVideo": DramaSaveVideo,
    "DramaMultiImageLoader": DramaMultiImageLoader,
    "DramaLoadAudio": DramaLoadAudio,
    **_av_io.NODE_CLASS_MAPPINGS,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "Drama3Panel": "🎬 短剧面板",
    "DramaLoadAssetImage": "🎬 资产图加载",
    "DramaSaveVideo": "🎬 视频保存",
    "DramaMultiImageLoader": "🎬 多图载入",
    "DramaLoadAudio": "🎬 音频载入",
    **_av_io.NODE_DISPLAY_NAME_MAPPINGS,
}

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]

# 首次加载时把项目根建出来，省得用户自己 mkdir
try:
    os.makedirs(DEFAULT_ROOT, exist_ok=True)
except Exception:  # noqa: BLE001
    pass
