/**
 * ComfyUI-Drama3Panel · 节点前端
 *
 *   🎬 资产图加载  —— 节点里直接显示 output/<剧名>/资产图/<名字>.png；
 *                   每 3 秒比一次文件 mtime，文件被重跑/替换后图当场就换（不用重跑）。
 *   🎬 视频保存    —— 节点里常驻一个播放器，存完就把这段放上去；
 *                   文件名记在节点 properties 里，重启 ComfyUI / 重开工作流视频还在。
 *
 * 为什么不靠 domWidget 的 widget value 存视频信息：
 *   隐藏 widget 会挤进 widgets_values 数组，工作流一换版本就容易错位；
 *   properties 是 LiteGraph 原生序列化的字段，跟随节点走，最稳。
 */
import { app } from "../../scripts/app.js";

const POLL_MS = 3000;
const STYLE_ID = "drama3-node-style";

function injectStyle() {
  if (document.getElementById(STYLE_ID)) return;
  const st = document.createElement("style");
  st.id = STYLE_ID;
  st.textContent = `
  .dr-box{width:100%;height:100%;display:flex;flex-direction:column;gap:4px;
    box-sizing:border-box;padding:4px;background:#141419;border-radius:6px;overflow:hidden}
  .dr-media{flex:1 1 auto;min-height:0;display:flex;align-items:center;justify-content:center;
    background:#0d0d10;border-radius:4px;overflow:hidden;position:relative}
  .dr-media img{max-width:100%;max-height:100%;object-fit:contain;display:block}
  .dr-media video{width:100%;height:100%;object-fit:contain;display:block;background:#0d0d10}
  .dr-tip{flex:0 0 auto;font-size:10.5px;line-height:1.35;color:#8b93a1;padding:0 2px;
    white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-family:ui-monospace,monospace}
  .dr-tip b{color:#c8cedb;font-weight:600}
  .dr-tip .warn{color:#e8b46a}
  .dr-res{color:#7c8fa8;font-size:10px;min-height:13px}
  .dr-empty{color:#6b7280;font-size:11px;text-align:center;line-height:1.5;padding:6px}
  .dr-up{flex:0 0 auto;height:26px;display:flex;align-items:center;justify-content:center;gap:5px;
    border:1px solid #2c3140;border-radius:5px;background:#1d2130;color:#c8cedb;font-size:11.5px;
    font-family:inherit;cursor:pointer;transition:.13s;user-select:none}
  .dr-up:hover{background:#252b3d;border-color:#45506b;color:#eaf0ff}
  .dr-up.busy{color:#e8b46a;border-color:#5a4a2a;background:#241f16;cursor:default}
  .dr-up input{display:none}
  `;
  document.head.appendChild(st);
}

function widgetValue(node, name) {
  const w = (node.widgets || []).find((x) => x.name === name);
  return w ? (w.value ?? "") : "";
}

function addDomWidget(node, key, el, height) {
  const w = node.addDOMWidget(key, key, el, {
    serialize: false,
    hideOnZoom: false,
    getValue: () => "",
    setValue: () => {},
  });
  w.serialize = false;
  w.computeLayoutSize = () => ({ minHeight: height, minWidth: 200 });
  return w;
}

/**
 * 清掉 ComfyUI 自动挂的 $$canvas-image-preview。
 * 新版前端会给 IMAGE 输出的节点加一张「输出预览 + 尺寸」，跟我们自己画的预览叠在一起，
 * 同一个资产图显示两遍、节点白高一倍。我们自己那张能跟着文件 mtime 实时换，留着它。
 */
function dropNativePreview(node) {
  const ws = node.widgets || [];
  let hit = false;
  for (let i = ws.length - 1; i >= 0; i--) {
    if (ws[i]?.name === "$$canvas-image-preview") { ws.splice(i, 1); hit = true; }
  }
  if (!hit) return;
  const h = node.computeSize ? node.computeSize()[1] : node.size?.[1] || 380;
  node.setSize?.([node.size?.[0] || 420, h]);
  node.setDirtyCanvas?.(true, true);
}

/* ------------------------------------------------------------------ 资产图 */

function buildAssetBox(node) {
  const box = document.createElement("div");
  box.className = "dr-box";

  // 图片上方：选择文件上传（覆盖 资产图/<名字>.<ext>）
  const up = document.createElement("label");
  up.className = "dr-up";
  up.textContent = "选择文件上传";
  const file = document.createElement("input");
  file.type = "file";
  file.accept = "image/png,image/jpeg,image/webp,image/bmp";
  up.appendChild(file);

  const media = document.createElement("div");
  media.className = "dr-media";
  const img = document.createElement("img");
  img.style.display = "none";
  const empty = document.createElement("div");
  empty.className = "dr-empty";
  empty.textContent = "填剧名 + 资产名";
  media.append(img, empty);
  const tip = document.createElement("div");
  tip.className = "dr-tip";
  box.append(up, media, tip);
  node.__drama = { img, empty, tip, up, file, mtime: 0 };

  // label 里套 input，点按钮就是点 input；阻止冒泡免得被画布抢走
  up.addEventListener("pointerdown", (e) => e.stopPropagation());
  up.addEventListener("click", (e) => e.stopPropagation());
  file.addEventListener("change", () => {
    const f = file.files?.[0];
    file.value = "";              // 同一个文件再选一次也要能触发
    if (f) uploadAsset(node, f);
  });

  addDomWidget(node, "drama_preview", box, 250);
  return box;
}

async function uploadAsset(node, blob) {
  const d = node.__drama;
  const project = widgetValue(node, "project");
  const name = widgetValue(node, "name");
  if (!name) {
    d.tip.innerHTML = `<span class="warn">先填资产名再上传</span>`;
    return;
  }
  // 写盘必须认准项目，不能像读图那样退到「第一个项目」
  if (!project) {
    d.tip.innerHTML = `<span class="warn">先填剧名再上传</span>`;
    return;
  }
  if (!d.up.dataset.label) d.up.dataset.label = d.up.textContent;
  d.up.classList.add("busy");
  d.up.textContent = "上传中…";

  const fd = new FormData();
  fd.append("project", project);
  fd.append("name", name);
  fd.append("file", blob, blob.name || "upload.png");
  const r = await fetch("/drama3/api/asset/upload", { method: "POST", body: fd })
    .then((x) => x.json())
    .catch(() => null);

  d.up.classList.remove("busy");
  d.up.textContent = d.up.dataset.label || "选择文件上传";

  if (!r?.ok) {
    d.tip.innerHTML = `<span class="warn">上传失败</span> · ${r?.error || "网络错误"}`;
    return;
  }
  d.mtime = 0;                  // 强制重新取图，不等下一轮轮询
  await fetchAssetFor(node);
  node.setDirtyCanvas?.(true, true);
  app.graph?.setDirtyCanvas(true, true);
}

function paintAsset(node, info) {
  const d = node.__drama;
  if (!d) return;
  const name = widgetValue(node, "name");
  if (!name) {
    d.img.style.display = "none";
    d.empty.style.display = "";
    d.empty.textContent = "填剧名 + 资产名";
    d.tip.innerHTML = "按资产名从项目 资产图/ 里取图";
    return;
  }
  if (!info || !info.exists) {
    d.img.style.display = "none";
    d.empty.style.display = "";
    d.empty.textContent = info?.error || "图还没生成";
    d.tip.innerHTML = `<span class="warn">缺图</span> · ${name}`;
    return;
  }
  if (info.mtime !== d.mtime) {
    d.mtime = info.mtime;
    d.img.src = `${info.url}&t=${info.mtime}`;
  }
  d.img.style.display = "";
  d.empty.style.display = "none";
  const kb = info.size ? `${Math.round(info.size / 1024)} KB · ` : "";
  d.tip.innerHTML = `<b>${name}</b> · ${kb}${new Date(info.mtime).toLocaleTimeString()}`;
}

async function fetchAssetFor(node) {
  const project = widgetValue(node, "project");
  const name = widgetValue(node, "name");
  if (!name) return paintAsset(node, null);
  const url = `/drama3/api/asset/stat?project=${encodeURIComponent(project)}` +
              `&names=${encodeURIComponent(name)}`;
  const data = await fetch(url).then((r) => r.json()).catch(() => null);
  paintAsset(node, data?.items?.[name]);
}

let pollTimer = null;
function ensurePoll() {
  if (pollTimer) return;
  pollTimer = setInterval(pollAll, POLL_MS);
}

async function pollAll() {
  if (document.hidden || !app.graph) return;
  await pollAssets();
  await pollVideos();
}

async function pollAssets() {
  const nodes = (app.graph._nodes || []).filter((n) => n.type === "DramaLoadAssetImage");
  if (!nodes.length) return;
  for (const n of nodes) dropNativePreview(n);
  // 同一项目 + 同一批名字合成一个请求，别一个节点一次
  const groups = new Map();
  for (const n of nodes) {
    const name = widgetValue(n, "name");
    if (!name) { paintAsset(n, null); continue; }
    const key = widgetValue(n, "project") || "\u0000auto";
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(n);
  }
  for (const [key, list] of groups) {
    const project = key === "\u0000auto" ? "" : key;
    const names = [...new Set(list.map((n) => widgetValue(n, "name")))];
    const url = `/drama3/api/asset/stat?project=${encodeURIComponent(project)}` +
                `&names=${encodeURIComponent(names.join(","))}`;
    const data = await fetch(url).then((r) => r.json()).catch(() => null);
    if (!data?.items) continue;
    for (const n of list) paintAsset(n, data.items[widgetValue(n, "name")]);
  }
}

/* ------------------------------------------------------------------ 视频 */

function buildVideoBox(node) {
  const box = document.createElement("div");
  box.className = "dr-box";
  const media = document.createElement("div");
  media.className = "dr-media";
  const video = document.createElement("video");
  video.controls = true;
  video.loop = true;
  video.muted = true;
  video.setAttribute("playsinline", "");
  video.style.display = "none";
  const empty = document.createElement("div");
  empty.className = "dr-empty";
  empty.textContent = "还没保存过视频";
  media.append(video, empty);
  const tip = document.createElement("div");
  tip.className = "dr-tip";
  tip.textContent = "存到 项目/视频/<名字>.mp4";
  // 分辨率单独一行：视频元数据 loadedmetadata 后才能拿到真实像素宽高。
  // 不塞进 tip 那行是怕名字一长就被 ellipsis 截掉。
  const res = document.createElement("div");
  res.className = "dr-tip dr-res";
  box.append(media, tip, res);
  // cur：当前播放地址（换片才重载，别每 3 秒打断一次播放）
  node.__dramaV = { video, empty, tip, res, cur: "", resFor: "" };
  addDomWidget(node, "drama_video_view", box, 200);
  return box;
}

function videoSrc(info) {
  if (!info) return "";
  // 轮询 / 执行回传都带 url（走面板的 media 接口，支持 Range，能拖进度）
  const base = info.url ||
    (info.filename
      ? `/view?filename=${encodeURIComponent(info.filename)}` +
        `&subfolder=${encodeURIComponent(info.subfolder || "")}&type=output`
      : "");
  if (!base) return "";
  return `${base}${base.includes("?") ? "&" : "?"}t=${info.mtime || 0}`;
}

function paintVideo(node, info) {
  const d = node.__dramaV;
  if (!d) return;
  const name = widgetValue(node, "name");

  if (!info || !info.exists) {
    // 文件不在：清空播放器，只留一句提示，别让上一段视频挂在那儿误导人
    if (d.cur) {
      d.video.pause?.();
      d.video.removeAttribute("src");
      d.video.load?.();
      d.cur = "";
    }
    d.video.style.display = "none";
    d.empty.style.display = "";
    d.empty.textContent = name ? (info?.error || "还没保存过视频") : "填剧名 + 视频名";
    d.tip.innerHTML = name
      ? `<span class="warn">缺片</span> · 视频/${name}.mp4`
      : "存到 项目/视频/&lt;名字&gt;.mp4";
    if (d.res) d.res.textContent = "";
    return;
  }

  const src = videoSrc(info);
  if (src && src !== d.cur) {
    // 只有换了片（mtime 变）才重载，正常轮询不会打断正在看的进度
    d.cur = src;
    d.resFor = "";                      // 换片了，旧分辨率先清掉
    if (d.res) d.res.textContent = "";
    // 元数据到手后把「宽×高」填到播放器下方那一行
    d.video.addEventListener("loadedmetadata", () => {
      const w = d.video.videoWidth || 0, h = d.video.videoHeight || 0;
      if (!w || !h) return;
      d.resFor = `${w}×${h}`;
      if (d.res) d.res.textContent = `分辨率 ${d.resFor}`;
    }, { once: true });
    d.video.src = src;
    d.video.load();
  }
  d.video.style.display = "";
  d.empty.style.display = "none";
  const mb = info.size ? `${(info.size / 1048576).toFixed(1)} MB · ` : "";
  d.tip.innerHTML = `<b>${info.name || name}</b> · ${mb}` +
                    `${new Date(info.mtime || Date.now()).toLocaleTimeString()}`;
  // 已缓存的元数据（同一 src 重绘时用）
  if (d.res && d.resFor) d.res.textContent = `分辨率 ${d.resFor}`;
}
async function fetchVideoFor(node) {
  const project = widgetValue(node, "project");
  const name = widgetValue(node, "name");
  if (!name) return paintVideo(node, null);
  const url = `/drama3/api/video/stat?project=${encodeURIComponent(project)}` +
              `&names=${encodeURIComponent(name)}`;
  const data = await fetch(url).then((r) => r.json()).catch(() => null);
  paintVideo(node, data?.items?.[name]);
}

async function pollVideos() {
  const nodes = (app.graph._nodes || []).filter((n) => n.type === "DramaSaveVideo");
  if (!nodes.length) return;
  const groups = new Map();
  for (const n of nodes) {
    const name = widgetValue(n, "name");
    if (!name) { paintVideo(n, null); continue; }
    const key = widgetValue(n, "project") || "\u0000auto";
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(n);
  }
  for (const [key, list] of groups) {
    const project = key === "\u0000auto" ? "" : key;
    const names = [...new Set(list.map((n) => widgetValue(n, "name")))];
    const url = `/drama3/api/video/stat?project=${encodeURIComponent(project)}` +
                `&names=${encodeURIComponent(names.join(","))}`;
    const data = await fetch(url).then((r) => r.json()).catch(() => null);
    if (!data?.items) continue;
    for (const n of list) paintVideo(n, data.items[widgetValue(n, "name")]);
  }
}

function rememberVideo(node, info) {
  if (!node.properties) node.properties = {};
  // properties 会进工作流 JSON，作为磁盘查不到时的兜底（正常应该由 stat 接口补上）
  node.properties.dramaVideo = {
    filename: info.filename,
    subfolder: info.subfolder,
    type: info.type || "output",
    mtime: info.mtime,
    size: info.size,
    name: info.name,
    project: info.project,
    url: info.url,
  };
  node.setDirtyCanvas?.(true, true);
}

function restoreVideo(node) {
  const info = node.properties?.dramaVideo;
  if (info?.filename || info?.url) paintVideo(node, { ...info, exists: true });
}

/* ------------------------------------------------------------------ 注册 */

app.registerExtension({
  name: "drama3.nodes",
  init() {
    injectStyle();
  },
  async beforeRegisterNodeDef(nodeType, nodeData) {
    const type = nodeData?.name;
    if (type !== "DramaLoadAssetImage" && type !== "DramaSaveVideo") return;

    const onCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      const r = onCreated?.apply(this, arguments);
      const node = this;

      if (type === "DramaLoadAssetImage") {
        buildAssetBox(node);
        node.setSize?.([420, 430]);   // 一张图 + 上传按钮 + 信息行，给足高度
        // 改了剧名/资产名就立刻重取，不用等下一轮轮询
        for (const w of node.widgets || []) {
          if (w.name !== "project" && w.name !== "name") continue;
          const cb = w.callback;
          w.callback = function (...args) {
            const out = cb?.apply(this, args);
            node.__drama && (node.__drama.mtime = 0);
            fetchAssetFor(node);
            return out;
          };
        }
        setTimeout(() => { dropNativePreview(node); fetchAssetFor(node); }, 120);
        ensurePoll();
      } else {
        buildVideoBox(node);
        node.setSize?.([380, 340]);
        // 改了剧名/段名就立刻重查，不用等下一轮轮询
        for (const w of node.widgets || []) {
          if (!["project", "name", "format"].includes(w.name)) continue;
          const cb = w.callback;
          w.callback = function (...args) {
            const out = cb?.apply(this, args);
            node.__dramaV && (node.__dramaV.cur = "");
            fetchVideoFor(node);
            return out;
          };
        }
        // 先拿 properties 快速回填（避免闪一下空），再按磁盘实际文件校正：
        // 重启 ComfyUI / 重开工作流、或者这段是脚本跑出来的（没有 properties），都能显示
        setTimeout(() => { restoreVideo(node); fetchVideoFor(node); }, 80);
        ensurePoll();
      }
      return r;
    };

    const onConfigure = nodeType.prototype.onConfigure;
    nodeType.prototype.onConfigure = function (info) {
      const r = onConfigure?.apply(this, arguments);
      if (type === "DramaSaveVideo") {
        setTimeout(() => { restoreVideo(this); fetchVideoFor(this); }, 60);
      }
      if (type === "DramaLoadAssetImage") setTimeout(() => { dropNativePreview(this); fetchAssetFor(this); }, 120);
      return r;
    };

    const onExecuted = nodeType.prototype.onExecuted;
    nodeType.prototype.onExecuted = function (message) {
      const r = onExecuted?.apply(this, arguments);
      if (type === "DramaLoadAssetImage") {
        const info = message?.drama_asset?.[0];
        if (info) paintAsset(this, { ...info, exists: true, size: 0 });
      } else {
        const info = message?.drama_video?.[0];
        if (info) {
          paintVideo(this, { ...info, exists: true });
          rememberVideo(this, info);
        }
      }
      return r;
    };
  },
});
