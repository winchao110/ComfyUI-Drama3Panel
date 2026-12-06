"""音视频联合 latent 的存 / 取（MiniMax H3、LTXV 这类 AV 模型用）。

为什么不直接用 ComfyUI 自带的 SaveLatent / LoadLatent：
    自带 SaveLatent 只做 `samples["samples"].contiguous()`，而 H3 的 av_latent 是
    NestedTensor(视频, 音频) —— 它连 .contiguous() 都没有，safetensors 也塞不进去
    （实测报 `Key latent_tensor is invalid, expected torch.Tensor but received NestedTensor`）。
    LoadLatent 还会把结果压成 `{"samples": tensor}`，顺带丢掉 noise_mask。
    所以这里用 torch.save 把成员张量原样落地，读回来再拼回 NestedTensor。

两个节点都是纯文本框，路径用户自己填：

    AV Latent 保存  save_path
        - 不带 .avlatent 后缀 → 当"目录 + 文件名前缀"，自动加 `_00001_` 序号，不会覆盖旧的
          `avlatents/一采`        → output/avlatents/一采_00001_.avlatent
          `茶馆对话/一采`         → output/茶馆对话/一采_00001_.avlatent
        - 带 .avlatent 后缀     → 精确用这个文件名（同名就覆盖）
          `avlatents/一采_PT01E01.avlatent`
        相对路径按 ComfyUI 的 output 目录解析；也接受 output 内的绝对路径。

    AV Latent 读取  load_path
        - `latest`（或留空）→ 取 output 下最新的那份
        - 相对 output 的路径：`avlatents/一采_00001_.avlatent`
        - 也接受 output 内的绝对路径
        填错时会把最近几份列在报错里，直接复制即可。

用法（两段式）：
    工作流 A：一采结束 → AV Latent 保存 → 出 .avlatent
    工作流 B：AV Latent 读取 → 二采放大 / 人脸修复 → 解码出片
"""

from __future__ import annotations

import glob
import os
import time

import torch

import comfy.nested_tensor
import folder_paths

FORMAT_TAG = "avlatent-v1"
LATENT_EXT = ".avlatent"
LATEST_WORDS = {"", "latest", "__latest__", "最新", "（最新生成的 / latest）"}
DEFAULT_SAVE = "avlatents/一采"


# --------------------------------------------------------------------------- #
# 公共：路径解析 / 结构打包
# --------------------------------------------------------------------------- #
def _output_root() -> str:
    return os.path.abspath(folder_paths.get_output_directory())


def _abs_in_output(raw: str) -> str:
    """相对 output 或 output 内的绝对路径 → 绝对路径；越界直接报错。"""
    root = _output_root()
    full = os.path.abspath(raw if os.path.isabs(raw) else os.path.join(root, raw))
    if full != root and not full.startswith(root + os.sep):
        raise ValueError(
            f"AV Latent：只允许读写 ComfyUI 的 output 目录下的文件。\n"
            f"  收到：{raw}\n  output：{root}"
        )
    return full


def _rel(path: str) -> str:
    return os.path.relpath(path, _output_root()).replace("\\", "/")


def _list_latents(limit_depth: int = 4) -> list:
    """列出 output 下所有 .avlatent（相对 output 的 posix 路径），新的在前。"""
    root = _output_root()
    found = []
    for cur, dirs, files in os.walk(root):
        depth = 0 if cur == root else os.path.relpath(cur, root).count(os.sep) + 1
        if depth >= limit_depth:
            dirs[:] = []
        for fn in files:
            if fn.lower().endswith(LATENT_EXT):
                found.append(_rel(os.path.join(cur, fn)))
    found.sort(key=lambda rel: os.path.getmtime(os.path.join(root, rel)), reverse=True)
    return found


def _hint_files(n: int = 5) -> str:
    files = _list_latents()[:n]
    if not files:
        return f"（{_output_root()} 下还没有 .avlatent，先跑一次一采保存）"
    return "最近几份：\n" + "\n".join(f"  {f}" for f in files)


def _is_latest(name: str) -> bool:
    return (name or "").strip().lower() in {w.lower() for w in LATEST_WORDS}


def _resolve_read(name: str) -> str:
    """把节点上填的路径解析成真实文件路径。"""
    raw = (name or "").strip().replace("\\", "/")
    if _is_latest(raw):
        files = _list_latents()
        if not files:
            raise ValueError(f"AV Latent 读取：{_hint_files()}")
        return os.path.join(_output_root(), files[0])

    if "*" in raw or "?" in raw:
        hits = sorted(
            glob.glob(_abs_in_output(raw), recursive=True),
            key=os.path.getmtime,
            reverse=True,
        )
        if not hits:
            raise ValueError(f"AV Latent 读取：没有匹配 {raw} 的文件。\n{_hint_files()}")
        return hits[0]

    full = _abs_in_output(raw)
    if os.path.isdir(full):
        raise ValueError(f"AV Latent 读取：{raw} 是个目录，要填到 .avlatent 文件。\n{_hint_files()}")
    if not os.path.isfile(full):
        raise ValueError(f"AV Latent 读取：找不到文件 {full}\n{_hint_files()}")
    return full


def _members(value):
    """NestedTensor -> 成员列表；普通 tensor -> 单成员列表。"""
    if value is None:
        return []
    if getattr(value, "is_nested", False):
        return [t for t in value.unbind()]
    return [value]


def _pack(latent: dict) -> dict:
    """把 LATENT 字典压成可 torch.save 的纯张量结构（统一搬到 CPU）。"""
    samples = latent.get("samples")
    if samples is None:
        raise ValueError("AV Latent 保存：输入里没有 samples，接一个真正的 AV latent 过来")

    pack = {
        "format": FORMAT_TAG,
        "nested": bool(getattr(samples, "is_nested", False)),
        "members": [t.detach().to("cpu") for t in _members(samples)],
        "masks": None,
        "meta": {},
    }
    mask = latent.get("noise_mask")
    if mask is not None:
        pack["masks"] = [t.detach().to("cpu") for t in _members(mask)]
    overlays = latent.get("star7_face_latent_overlays")
    if overlays:
        pack["meta"]["overlays"] = len(tuple(overlays))
    return pack


def _unpack(pack: dict) -> dict:
    """读回来的结构还原成 LATENT 字典。"""
    members = [t for t in (pack.get("members") or [])]
    if not members:
        raise ValueError("AV Latent 读取：文件里没有任何 latent 张量")
    samples = (
        comfy.nested_tensor.NestedTensor(tuple(members))
        if pack.get("nested") and len(members) > 1
        else members[0]
    )
    latent = {"samples": samples}
    masks = pack.get("masks")
    if masks:
        latent["noise_mask"] = (
            comfy.nested_tensor.NestedTensor(tuple(masks))
            if len(masks) > 1
            else masks[0]
        )
    return latent


# --------------------------------------------------------------------------- #
# 节点
# --------------------------------------------------------------------------- #
class AVLatentSave:
    """一采结束后把 AV latent 存成文件，供第二个工作流取用。"""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "samples": ("LATENT",),
                "save_path": ("STRING", {
                    "default": DEFAULT_SAVE,
                    "multiline": False,
                    "tooltip": "保存位置（相对 ComfyUI 的 output 目录）。\n"
                               "不带 .avlatent 后缀 → 当文件名前缀，自动加 _00001_ 序号，不覆盖旧的；\n"
                               "带 .avlatent 后缀 → 精确用这个文件名，同名会覆盖。\n"
                               "支持子目录，也支持 %year% %month% %day% 这类变量。",
                }),
            },
        }

    RETURN_TYPES = ("LATENT",)
    RETURN_NAMES = ("samples",)
    FUNCTION = "save"
    OUTPUT_NODE = True
    CATEGORY = "🎬 短剧"

    def save(self, samples, save_path=DEFAULT_SAVE):
        out_dir = folder_paths.get_output_directory()
        raw = (save_path or "").strip().replace("\\", "/") or DEFAULT_SAVE

        if raw.lower().endswith(LATENT_EXT):
            # 用户写了完整文件名：精确落地（同名覆盖）
            path = _abs_in_output(raw)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            name = os.path.basename(path)
            subfolder = _rel(os.path.dirname(path))
            if subfolder == ".":
                subfolder = ""
            print(f"[AVLatent] 精确文件名模式：{raw}（同名会覆盖）")
        else:
            # 当文件名前缀：交给 ComfyUI 生成带序号的路径，不覆盖旧文件
            folder, filename, counter, subfolder, _prefix = folder_paths.get_save_image_path(
                raw, out_dir
            )
            name = f"{filename}_{counter:05}_{LATENT_EXT}"
            subfolder = subfolder.replace("\\", "/")
            path = os.path.join(folder, name)

        pack = _pack(samples)
        pack["meta"]["saved_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        pack["meta"]["source"] = raw
        pack["meta"]["members"] = [list(t.shape) for t in pack["members"]]
        torch.save(pack, path)

        rel = _rel(path)
        print(f"[AVLatent] 已保存 {rel}  "
              f"成员={[tuple(t.shape) for t in pack['members']]}  "
              f"{os.path.getsize(path) / 1024 / 1024:.1f} MB")
        print(f"[AVLatent] 下一段「AV Latent 读取」里填：{rel}")
        return {
            "ui": {"avlatent": [{"filename": name, "subfolder": subfolder, "type": "output"}]},
            "result": (samples,),
        }


class AVLatentLoad:
    """读取一采存下来的 AV latent，接给二采放大 / 解码。"""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "load_path": ("STRING", {
                    "default": "latest",
                    "multiline": False,
                    "tooltip": "读取位置（相对 ComfyUI 的 output 目录）。\n"
                               "填 latest 或留空 → 自动取 output 下最新的一份；\n"
                               "也可以填具体文件：avlatents/一采_00001_.avlatent；\n"
                               "支持通配符：茶馆对话/一采_*.avlatent。",
                }),
            },
        }

    RETURN_TYPES = ("LATENT",)
    RETURN_NAMES = ("av_latent",)
    FUNCTION = "load"
    CATEGORY = "🎬 短剧"

    def load(self, load_path="latest"):
        path = _resolve_read(load_path)
        pack = torch.load(path, map_location="cpu", weights_only=False)
        if not isinstance(pack, dict) or pack.get("format") != FORMAT_TAG:
            raise ValueError(f"AV Latent 读取：{path} 不是本节点存的 .avlatent 文件")
        latent = _unpack(pack)
        shapes = [tuple(t.shape) for t in _members(latent["samples"])]
        saved_at = (pack.get("meta") or {}).get("saved_at", "?")
        print(f"[AVLatent] 已读取 {_rel(path)}  成员={shapes}  存于 {saved_at}")
        return (latent,)

    @classmethod
    def IS_CHANGED(cls, load_path="latest"):
        # 文件换了（或 latest 指到别的文件）就重跑，别拿缓存糊弄
        try:
            path = _resolve_read(load_path)
        except Exception:
            return float("nan")
        return f"{path}:{os.path.getmtime(path)}"


NODE_CLASS_MAPPINGS = {
    "AVLatentSave": AVLatentSave,
    "AVLatentLoad": AVLatentLoad,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "AVLatentSave": "🎬 AV Latent 保存（一采落盘）",
    "AVLatentLoad": "🎬 AV Latent 读取（二采取用）",
}
