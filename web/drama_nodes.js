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
  .drmi{width:100%;height:100%;box-sizing:border-box;display:flex;flex-direction:column;gap:5px;
    padding:5px;background:#141419;border-radius:6px;overflow:hidden}
  .drmi-hd{display:flex;align-items:center;gap:6px;flex:0 0 auto;font-family:inherit}
  .drmi-count{color:#7aa2f7;font-size:11px;white-space:nowrap}
  .drmi-hint{color:#8b93a1;font-size:10px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .drmi-btns{display:flex;gap:4px;margin-left:auto;flex:0 0 auto}
  .drmi-btn{height:22px;padding:0 7px;border:1px solid #2c3140;border-radius:5px;background:#1d2130;
    color:#c8cedb;font-size:10.5px;font-family:inherit;cursor:pointer;white-space:nowrap}
  .drmi-btn:hover{background:#2a3042;border-color:#4a5570;color:#eaf0ff}
  .drmi-btn.lib{border-color:#5a4a2a;background:#2a2318;color:#e8b46a}
  .drmi-btn.lib:hover{background:#382c1b;color:#ffd08a}
  .drmi-btn.on{border-color:#2f6b46;color:#6fd69a}
  .drmi-btn.on::before{content:"● ";font-size:9px}
  .drmi-grid{flex:1 1 auto;min-height:0;display:grid;grid-template-columns:repeat(4,1fr);
    grid-auto-rows:1fr;gap:4px;overflow:hidden}
  .drmi-cell{position:relative;background:#0d0d10;border:1px solid #2c3140;border-radius:4px;
    overflow:hidden;cursor:pointer;min-height:44px;touch-action:none;
    display:flex;flex-direction:column;
    -webkit-user-select:none;user-select:none}
  .drmi-cell:hover{border-color:#5b8cff}
  /* contain：整张图完整显示在格里，不被裁切；下面留一行给分辨率 */
  .drmi-cell img{flex:1 1 auto;min-height:0;width:100%;height:auto;object-fit:contain;
    display:block;background:#0d0d10;pointer-events:none;-webkit-user-drag:none}
  /* 图片框下沿：分辨率。scale/align 改了立刻换成缩放后的尺寸（蓝色 = 已被缩放） */
  .drmi-res{flex:0 0 auto;height:14px;line-height:14px;text-align:center;font-size:9px;
    font-family:ui-monospace,monospace;color:#828b9b;background:#15181f;
    border-top:1px solid #232732;white-space:nowrap;overflow:hidden;letter-spacing:-.2px}
  .drmi-res.scaled{color:#7aa2f7}
  .drmi-cell.filled{cursor:grab}
  .drmi-cell.dragging{opacity:.35;border-color:#5b8cff;border-style:dashed}
  .drmi-cell.drop-target{border-color:#6fd69a;border-style:dashed;box-shadow:inset 0 0 0 1px #6fd69a}
  .drmi-cell.empty{display:flex;align-items:center;justify-content:center;color:#5a6270;
    font-size:20px;line-height:1}
  .drmi-cell.empty:hover{color:#8fa6d8;background:#12151c}
  .drmi-cell .x{position:absolute;top:1px;right:4px;color:#ff8b8b;font-size:13px;display:none;
    text-shadow:0 0 3px #000;cursor:pointer}
  .drmi-cell:hover .x{display:block}
  .drmi-foot{flex:0 0 auto;font-size:10px;color:#6f7885;text-align:right;min-height:12px}
  `;
  document.head.appendChild(st);
}

// ---------------------------------------------------------------- 多图载入
const DRMI_MAX = 9;

function mriState(node) {
  if (!node.__drmi) node.__drmi = { items: [] };
  return node.__drmi;
}

function mriSync(node, silent) {
  const st = mriState(node);
  const w = (node.widgets || []).find((x) => x.name === "images");
  if (w) w.value = JSON.stringify(st.items);
  paintMulti(node);
  node.setDirtyCanvas?.(true, true);
}

// 指针位置落在哪个格子上（含缝隙就近吸附，返回格索引；离太远返回 null）
function mriCellAt(box, x, y) {
  const cells = Array.from(box.grid.children);
  for (let i = 0; i < cells.length; i++) {
    const r = cells[i].getBoundingClientRect();
    if (x >= r.left && x <= r.right && y >= r.top && y <= r.bottom) return i;
  }
  let best = null, bestD = Infinity;
  cells.forEach((c, i) => {
    const r = c.getBoundingClientRect();
    const dx = Math.max(r.left - x, 0, x - r.right);
    const dy = Math.max(r.top - y, 0, y - r.bottom);
    const d = Math.hypot(dx, dy);
    if (d < bestD) { bestD = d; best = i; }
  });
  return bestD <= 28 ? best : null;
}

// 按住缩略图拖动改顺序：移动超过 4px 才进入拖拽，松手时按落点 splice 重排
function mriDragSort(node, ev, from) {
  const box = node.__drmi?.box;
  if (!box) return;
  const st = mriState(node);
  const x0 = ev.clientX, y0 = ev.clientY;
  let active = false, ghost = null;

  const cellsOf = () => Array.from(box.grid.children);

  const onMove = (e) => {
    if (!active) {
      if (Math.hypot(e.clientX - x0, e.clientY - y0) < 4) return;
      active = true;
      st.dragging = true;
      ghost = cellsOf()[from];
      ghost?.classList.add("dragging");
      console.log(`[多图载入] 开始拖拽第 ${from + 1} 格`);
    }
    e.preventDefault();
    const to = mriCellAt(box, e.clientX, e.clientY);
    cellsOf().forEach((c, i) => c.classList.toggle("drop-target", to !== null && i === to && i !== from));
  };

  const onUp = (e) => {
    // pointer 与 mouse 两套都摘掉，避免残留监听
    document.removeEventListener("pointermove", onMove);
    document.removeEventListener("pointerup", onUp);
    document.removeEventListener("pointercancel", onUp);
    document.removeEventListener("mousemove", onMove);
    document.removeEventListener("mouseup", onUp);
    cellsOf().forEach((c) => c.classList.remove("dragging", "drop-target"));
    if (!active) { st.dragging = false; return; }   // 没动过，交给正常点击逻辑
    const to = mriCellAt(box, e.clientX, e.clientY);
    st.dragging = false;
    if (to === null || to === from) { paintMulti(node); return; }
    const moved = st.items[from];
    if (moved === undefined) { paintMulti(node); return; }
    st.items.splice(from, 1);
    st.items.splice(Math.min(to, st.items.length), 0, moved);
    st.items = st.items.slice(0, DRMI_MAX);
    mriSync(node);
    console.log(`[多图载入] 拖拽排序 ${from + 1} -> ${to + 1}，当前顺序=${JSON.stringify(st.items)}`);
  };

  // 有些环境（含 CDP 驱动的截图/自动化）只发 pointerdown，后续是 mouse 事件，
  // 所以两套都监听；onMove/onUp 都是幂等的，重复进来不会出错。
  document.addEventListener("pointermove", onMove);
  document.addEventListener("pointerup", onUp);
  document.addEventListener("pointercancel", onUp);
  document.addEventListener("mousemove", onMove);
  document.addEventListener("mouseup", onUp);
}

// 复刻后端 DramaMultiImageLoader._fit 的算法：界面显示的输出尺寸必须和实际输出一致，
// 所以这里不另写一套「大概估算」，两个公式要同步改。
function mriFitSize(w, h, scale, align) {
  let nw = w, nh = h;
  if (scale > 0) {
    const ratio = Math.sqrt((scale * 1000000) / Math.max(1, w * h));
    nw = Math.max(1, Math.round(w * ratio));
    nh = Math.max(1, Math.round(h * ratio));
  }
  if (align > 1) {
    nw = Math.max(align, Math.floor(nw / align) * align);
    nh = Math.max(align, Math.floor(nh / align) * align);
  }
  return [nw, nh];
}

// 单张图该显示什么字：没缩放就写原图尺寸，被缩放就写输出尺寸（带 → 前缀）
function mriResInfo(node, rel) {
  const st = mriState(node);
  const wh = st.sizes?.[rel];
  if (!wh) return { text: "…", scaled: false, title: "正在读取图片尺寸" };
  const [ow, oh] = wh;
  const scale = Number(widgetValue(node, "scale")) || 0;
  const align = parseInt(widgetValue(node, "align"), 10) || 1;
  const [nw, nh] = mriFitSize(ow, oh, scale, align);
  const changed = nw !== ow || nh !== oh;
  return {
    text: changed ? `→${nw}×${nh}` : `${ow}×${oh}`,
    scaled: changed,
    title: `原图 ${ow}×${oh}` + (changed ? ` → 输出 ${nw}×${nh}` : "（当前缩放不改变尺寸）"),
  };
}

// 只刷新格子下沿的分辨率，不重建 DOM、不重取图片（拖缩放滑杆时每一下都会调到这里）
function mriPaintRes(node) {
  const st = mriState(node);
  for (const c of st.cells || []) {
    if (!c.res || !c.rel) continue;
    const info = mriResInfo(node, c.rel);
    if (c.res.textContent !== info.text) c.res.textContent = info.text;
    c.res.classList.toggle("scaled", !!info.scaled);
    c.res.title = info.title;
  }
}

function paintMulti(node) {
  const d = node.__drmi?.box;
  if (!d) return;
  const st = mriState(node);
  if (!st.sizes) st.sizes = {};
  const n = st.items.length;
  d.count.textContent = `参考图 ${n}/${DRMI_MAX}`;
  d.hint.textContent = n === 0
    ? "还没有图片，点下面的框或把图片拖进来"
    : (n >= DRMI_MAX ? "已满 9 张，删掉一张才能再加"
                     : "拖动缩略图可调整顺序，点右上角 × 删除");
  d.grid.innerHTML = "";
  st.cells = [];

  // 渐进显示：0 张 -> 1 个空框；每加 1 张多 1 个空框；满 9 张就不再多画格子
  const cells = Math.min(DRMI_MAX, n + 1);
  for (let i = 0; i < cells; i++) {
    const cell = document.createElement("div");
    cell.className = "drmi-cell";
    const rel = st.items[i];
    if (rel) {
      cell.classList.add("filled");
      const img = document.createElement("img");
      img.draggable = false;
      img.src = "/drama3/api/multi/media?path=" + encodeURIComponent(rel) + "&t=" + Date.now();
      cell.appendChild(img);
      cell.title = rel + "（拖动可调整顺序，点右上角 × 删除）";

      // 图片框下沿：分辨率。真实像素只能等图片解码完才知道（naturalWidth/Height），
      // 读到就缓存进 st.sizes，后面换缩放参数直接算，不用再等图
      const res = document.createElement("div");
      res.className = "drmi-res";
      cell.appendChild(res);
      const entry = { rel, res };
      st.cells.push(entry);
      const info0 = mriResInfo(node, rel);
      res.textContent = info0.text;
      res.classList.toggle("scaled", !!info0.scaled);
      res.title = info0.title;
      const applySize = () => {
        const w = img.naturalWidth || 0, h = img.naturalHeight || 0;
        if (!w || !h) return;
        st.sizes[rel] = [w, h];
        mriPaintRes(node);
      };
      if (img.complete && img.naturalWidth) applySize();
      else img.addEventListener("load", applySize, { once: true });

      const x = document.createElement("span");
      x.className = "x";
      x.textContent = "×";
      x.title = "从节点里移除";
      x.addEventListener("pointerdown", (e) => e.stopPropagation());
      x.addEventListener("click", (e) => {
        e.stopPropagation();
        st.items.splice(i, 1);
        mriSync(node);
        console.log(`[多图载入] 删除第 ${i + 1} 张，剩 ${st.items.length} 张`);
      });
      cell.appendChild(x);

      cell.addEventListener("pointerdown", (e) => {
        if (e.button !== 0) return;
        mriDragSort(node, e, i);
      });
    } else {
      cell.classList.add("empty");
      cell.textContent = "+";
      cell.title = "点击添加图片";
      cell.addEventListener("click", () => d.file.click());
    }
    d.grid.appendChild(cell);
  }
}
async function mriUpload(node, files) {
  if (!files || !files.length) return;
  const fd = new FormData();
  // 只进节点自己的上传目录（input/_多图载入上传，等同 LoadImage 的 input）：
  // 不写素材库分类、也不写 output（否则成品目录会被参考图堆满）
  for (const f of files) fd.append("file", f, f.name || "upload.png");
  // 进度提示放左上角计数上，别去改「素材库」按钮的文字（那个按钮是开素材库页的）
  const cnt = mriState(node).box?.count;
  const oldCnt = cnt?.textContent;
  if (cnt) cnt.textContent = "上传中…";
  try {
    const r = await fetch("/drama3/api/multi/upload", { method: "POST", body: fd })
      .then((x) => x.json()).catch(() => null);
    if (!r?.ok) throw new Error(r?.error || "上传失败");
    const st = mriState(node);
    const room = DRMI_MAX - st.items.length;
    if (room <= 0) return;
    st.items = st.items.concat(r.items.slice(0, room).map((it) => it.rel));
    mriSync(node);
    console.log(`[多图载入] 添加 ${Math.min(r.items.length, room)} 张 -> ${st.items.length}/${DRMI_MAX}`);
  } catch (err) {
    console.warn("[多图载入] 上传失败", err);
    window.alert("图片上传失败：" + (err?.message || err));
  } finally {
    if (cnt) cnt.textContent = oldCnt || "";
  }
}

function buildMultiImageBox(node) {
  const box = document.createElement("div");
  box.className = "drmi";

  const hd = document.createElement("div");
  hd.className = "drmi-hd";
  const count = document.createElement("span");
  count.className = "drmi-count";
  const hint = document.createElement("span");
  hint.className = "drmi-hint";
  const btns = document.createElement("div");
  btns.className = "drmi-btns";

  const lib = document.createElement("button");
  lib.className = "drmi-btn lib";
  lib.type = "button";
  lib.textContent = "素材库";
  lib.title = "打开素材库，挑人物 / 场景 / 道具加到这个节点";

  const clear = document.createElement("button");
  clear.className = "drmi-btn";
  clear.type = "button";
  clear.textContent = "清空";

  btns.append(lib, clear);
  hd.append(count, hint, btns);

  const grid = document.createElement("div");
  grid.className = "drmi-grid";
  const foot = document.createElement("div");
  foot.className = "drmi-foot";
  foot.textContent = "9 个图像输出 · 缩放 0=原图 / 1=1MP · 对齐 32";

  const file = document.createElement("input");
  file.type = "file";
  file.accept = "image/*";
  file.multiple = true;
  file.style.display = "none";
  file.addEventListener("change", () => {
    mriUpload(node, Array.from(file.files || []));
    file.value = "";
  });

  const st = mriState(node);
  st.box = { count, hint, lib, grid, file };

  for (const el of [lib, clear]) {
    el.addEventListener("pointerdown", (e) => e.stopPropagation());
    el.addEventListener("click", (e) => e.stopPropagation());
  }
  lib.addEventListener("click", () => {
    window.__drama3PickerTarget = node;
    // 素材库现在内嵌在 ComfyUI 里（父页扩展提供打开函数），没有就退回弹窗
    const fn = window.__drama3_openLibrary;
    if (typeof fn === "function") fn("/drama3/library");
    else window.open("/drama3/library", "drama3_library", "width=1180,height=820");
  });
  clear.addEventListener("click", () => {
    st.items = [];
    mriSync(node, true);
  });

  box.addEventListener("dragover", (e) => { e.preventDefault(); e.stopPropagation(); });
  box.addEventListener("drop", (e) => {
    e.preventDefault(); e.stopPropagation();
    mriUpload(node, Array.from(e.dataTransfer?.files || []));
  });

  box.append(hd, grid, foot, file);
  // 高度给到 290：4 列 × 3 行（9 张）铺满时每格约 94×72，和截图一致。
  // 小于这个值时网格会被压扁成细条（创建瞬间 Vue 只给 minHeight，不会自动撑满节点）
  const dw = addDomWidget(node, "drmi_ui", box, 290);

  /* 新版节点内部是 CSS grid（col-span-2 grid-cols-subgrid）：9 个输出端口各占一行，
     会把 DOM 区整块挤到端口下方，节点头上留一大片空。
     这里做两件事把图格区顶回标题下、和端口并排：
       1. 负 margin-top 抵掉端口区高度；
       2. 宽度收窄到「节点宽 - 端口列」，不遮住右侧 image1…image9；
       3. 高度跟着 widget 分配到的空间走（Vue 给的行高不会自己变）。 */
  const host = box.parentElement;
  let lastKey = "";
  const syncLayout = () => {
    const hostNow = box.parentElement || host;
    if (!hostNow || !node.size) return;
    const hh = Math.round(dw.computedHeight || 250);
    const off = Math.max(0, Math.round((dw.y || 0) - 34));
    const ww = Math.max(200, Math.round(node.size[0] - 96));
    const key = `${hh}|${off}|${ww}`;
    if (key === lastKey) return;
    lastKey = key;
    hostNow.style.height = `${hh}px`;
    if (off > 0) hostNow.style.marginTop = `-${off}px`;
    hostNow.style.width = `${ww}px`;
    dbgMulti(`布局同步 高度=${hh} 上移=${off} 宽=${ww}`);
  };
  const dbgMulti = (msg) => console.log(`[多图载入] ${msg}`);
  setTimeout(syncLayout, 60);
  setTimeout(syncLayout, 300);

  const origResize = node.onResize;
  node.onResize = function (size) {
    origResize?.apply(this, arguments);
    setTimeout(syncLayout, 0);
  };
  const origDraw = node.onDrawForeground;
  let resTick = 0;
  node.onDrawForeground = function (ctx) {
    origDraw?.apply(this, arguments);
    if (this.flags?.collapsed) return;
    syncLayout();
    // 兜底：老工作流载入 / 脚本直接改参数时 widget.callback 可能不走，
    // 每 400ms 校一次格子下沿的尺寸文字（文字没变时 mriPaintRes 内部不做任何写入）
    const now = performance.now();
    if (now - resTick > 400) { resTick = now; mriPaintRes(this); }
  };
  // DOM 区必须排在「缩放 / align」这两个原生参数之前：
  // 否则它会被布局挤到节点最底部，缩略图跑到参数下面还溢出到节点外。
  const ws = node.widgets || [];
  const at = ws.indexOf(dw);
  if (at >= 0) {
    ws.splice(at, 1);
    const before = ws.findIndex((x) => x.name === "scale");
    ws.splice(before < 0 ? ws.length : before, 0, dw);
  }
  // 缩放 / align 一改就立刻把每格下沿换成缩放后的尺寸，不用等节点重绘或轮到下一张
  for (const w of node.widgets || []) {
    if (w.name !== "scale" && w.name !== "align") continue;
    const cb = w.callback;
    w.callback = function (...args) {
      const out = cb?.apply(this, args);
      mriPaintRes(node);
      return out;
    };
  }
  paintMulti(node);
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
    if (type !== "DramaLoadAssetImage" && type !== "DramaSaveVideo" && type !== "DramaMultiImageLoader") return;

    const onCreated = nodeType.prototype.onNodeCreated;
    nodeType.prototype.onNodeCreated = function () {
      const r = onCreated?.apply(this, arguments);
      const node = this;

      if (type === "DramaMultiImageLoader") {
        buildMultiImageBox(node);
        // 初始尺寸放宽放高（用户 2026-12-07 按截图定）：4 列缩略图一格约 94×72，
        // 3 行铺满 9 张刚好，不用一进来就手动拉大
        node.setSize?.([495, 385]);
        const iw = (node.widgets || []).find((x) => x.name === "images");
        if (iw) {
          iw.hidden = true;   // 只标记隐藏，别调 node.hideWidget —— 新版会把参数转成输入槽，节点上多出一个「图片」口
          // 新版前端布局只认 _visibility（visibility 是只读 getter，不能赋值）：
          // 只设 hidden 时这个隐藏输入框仍会在画布上占一整行，把图格区挤到节点下半截。
          try {
            const v = iw._visibility;
            if (v) {
              v.suppression.byExtension = true;
              v.suppression.byConnection = true;
              // 三个面全关：canvas 是画布、vueNode 是新版节点面板、panel 是侧栏面板
              v.surfaces.canvas = "never";
              v.surfaces.vueNode = "never";
              v.surfaces.panel = "never";
            }
          } catch (e) { /* 老前端没有 _visibility，hidden 已够 */ }
          // 新版给每个参数都建了一个输入槽，删掉这个才不会有「图片 ○」挂在节点上；
          // widget 本身保留，值照样按 widgets_values 序列化、随提示词提交。
          const dropSlot = () => {
            const at = (node.inputs || []).findIndex((x) => x && x.name === "images");
            if (at >= 0) {
              try { node.removeInput(at); } catch (e) { /* 有的版本没有 removeInput */ }
            }
          };
          dropSlot();
          setTimeout(dropSlot, 120);
        }
        setTimeout(() => {
          try {
            const arr = JSON.parse(iw?.value || "[]");
            if (Array.isArray(arr)) { mriState(node).items = arr.slice(0, DRMI_MAX); paintMulti(node); }
          } catch (e) { /* 空值正常 */ }
        }, 80);
      } else if (type === "DramaLoadAssetImage") {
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
      if (type === "DramaMultiImageLoader") {
        // 老工作流存的还是老默认尺寸（430×372）就放大到新默认；
        // 用户自己拉过的尺寸不动，免得每次打开都被改回去
        const s = this.size || [];
        if (Math.round(s[0]) === 430 && Math.round(s[1]) === 372) {
          this.setSize?.([495, 385]);
          this.setDirtyCanvas?.(true, true);
        }
        setTimeout(() => {
          try {
            const w = (this.widgets || []).find((x) => x.name === "images");
            const arr = JSON.parse(w?.value || "[]");
            if (Array.isArray(arr)) { mriState(this).items = arr.slice(0, DRMI_MAX); paintMulti(this); }
          } catch (e) {}
        }, 80);
      }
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


// 调试出口：控制台 __drmi.paint(node) 强制重绘、__drmi.state(node) 看图片顺序
window.__drmi = { paint: paintMulti, sync: mriSync, state: mriState, max: DRMI_MAX };

// 素材库页挑完图后 postMessage 回来，加到发起打开的节点上
window.addEventListener("message", (ev) => {
  const d = ev.data;
  if (!d || d.type !== "drama3_library_pick" || !Array.isArray(d.paths) || !d.paths.length) return;
  const node = window.__drama3PickerTarget;
  if (!node || !node.graph) return;
  const st = mriState(node);
  const room = DRMI_MAX - st.items.length;
  if (room <= 0) return;
  st.items = st.items.concat(d.paths.slice(0, room));
  mriSync(node);
  console.log(`[多图载入] 素材库加入 ${Math.min(d.paths.length, room)} 张 -> ${st.items.length}/${DRMI_MAX}`);
});
