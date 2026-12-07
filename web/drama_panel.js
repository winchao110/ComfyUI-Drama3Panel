/**
 * ComfyUI-Drama3Panel · 前端入口
 *
 * 干两件事：
 *   1) 在 ComfyUI 顶部菜单栏加一个「短剧」按钮（插在设置那组按钮前面）；
 *   2) 点它弹一个覆盖在 ComfyUI 之上的全屏 iframe（/drama3/ui）。
 *
 * 为什么用 iframe 而不是直接塞 DOM：
 *   面板自己有整套样式和脚本，直接注入会跟 ComfyUI 的 litegraph / 主题 CSS 打架；
 *   iframe 里是独立文档，互不污染，关掉也不留残余监听。
 *
 * 面板打开哪一页、看哪个项目，全在 iframe 内部自己管；外面只负责开关和传初始项目。
 *
 * 窗口形态（2026-12-06 用户要求）：浮窗可以拖拉改大小。
 *   容器用绝对定位 + 显式 px 几何，八条边/角各挂一个拖拽热区；
 *   松手时把 w/h/left/top 记下来，下次打开还是这个大小、这个位置。
 *   记忆存两份（2026-12-07 用户要求「每次使用都记住」）：
 *     · localStorage —— 打开时同步读到，先把窗口摆好，不闪一下；
 *     · 后端 /drama3/api/win（插件目录 win_geom.json）—— 换端口/换浏览器/清缓存也不丢。
 *   拖动过程中把 iframe 的 pointer-events 关掉，否则鼠标一进 iframe 父页就收不到 mousemove。
 */
import { app } from "../../scripts/app.js";

const ROUTE = "/drama3";
const STORE_KEY = "drama3.lastProject";
const STORE_SIZE = "drama3.winSize";
const MIN_W = 880;
const MIN_H = 560;
const EDGE = 8;          // 窗口离视口至少留这么多

let overlay = null;
let frame = null;
let wrapEl = null;
let btnEl = null;
let geom = null;         // {w,h,left,top,ts}
let maxed = false;       // 面板是否处于「铺满」状态
let geomBeforeMax = null;// 铺满之前的窗口几何，还原时用
// 面板刚打开/还在加载时 postMessage 可能丢，先记下来等 iframe onload 补发
let pendingProject = "";

/* ───────────── 几何持久化：localStorage（即时） + 后端（跨端口/浏览器） ───────────── */

const WIN_API = "/drama3/api/win";
let srvWin = { panel: null, lib: null };   // 后端存的那两份，页面加载后拉一次

function geomTs(g) {
  return Number(g && g.ts) || 0;
}

/** 从 localStorage 与后端两份里挑新的那份；都没有 → null。 */
function newestGeom(localKey, srv) {
  let local = null;
  try { local = JSON.parse(localStorage.getItem(localKey) || "null"); } catch (e) { local = null; }
  const okLocal = local && Number(local.w) > 0 && Number(local.h) > 0 ? local : null;
  const okSrv = srv && Number(srv.w) > 0 && Number(srv.h) > 0 ? srv : null;
  if (okLocal && okSrv) return geomTs(okLocal) >= geomTs(okSrv) ? okLocal : okSrv;
  return okLocal || okSrv;
}

/** 页面加载时拉一次后端几何（老后端没这个接口就静默跳过，只用 localStorage）。 */
async function pullWindowGeom() {
  try {
    const r = await fetch(WIN_API, { cache: "no-store" });
    if (!r.ok) return;
    const j = await r.json();
    srvWin = { panel: j.panel || null, lib: j.lib || null };
    if (window.__D3_DEBUG) console.log("[drama3] 后端窗口几何", srvWin);
  } catch (e) { /* 忽略 */ }
}

/** 把一份几何推到后端；beacon=true 时用 sendBeacon（关页面时也能发出去）。 */
function pushWindowGeom(which, g, beacon) {
  if (!g) return;
  const body = JSON.stringify({
    which,
    geom: { w: g.w, h: g.h, left: g.left, top: g.top, ts: geomTs(g) || Date.now() },
  });
  try {
    if (beacon && navigator.sendBeacon) {
      navigator.sendBeacon(WIN_API, new Blob([body], { type: "application/json" }));
      return;
    }
    fetch(WIN_API, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body,
      keepalive: true,
    }).catch(() => { /* 存不上就只靠 localStorage */ });
  } catch (e) { /* 同上 */ }
}

/** 记一份几何：localStorage 立刻写；soft=true（拖动/改大小过程中）只写本地，
 *  松手/关闭时才发后端 —— 免得每动一像素打一次接口。 */
function persistGeom(localKey, which, g, soft) {
  if (!g) return;
  g.ts = Date.now();
  try { localStorage.setItem(localKey, JSON.stringify(g)); } catch (e) { /* 隐私模式 */ }
  if (soft) return;
  srvWin[which] = { ...g };
  pushWindowGeom(which, g, false);
}

// 拖动/改大小过程中的节流软存：最多每 200ms 落一次 localStorage（防止浏览器被强杀丢最后一下）
const liveAt = { panel: 0, lib: 0 };
function liveSave(which, fn) {
  const now = Date.now();
  if (now - liveAt[which] < 200) return;
  liveAt[which] = now;
  fn(true);
}

function panelUrl(project) {
  const q = project ? `?project=${encodeURIComponent(project)}` : "";
  return `${ROUTE}/ui${q}`;
}

/* ───────────── 窗口几何：默认居中铺大，之后记用户拖出来的尺寸 ───────────── */

function defaultGeom() {
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const w = Math.min(1520, Math.round(vw * 0.96));
  const h = Math.min(940, Math.round(vh * 0.94));
  return { w, h, left: Math.round((vw - w) / 2), top: Math.round((vh - h) / 2) };
}

/** 尺寸/位置夹一夹：最小尺寸兜底。
 *
 * loose=false（改大小、初次摆位）→ 窗口必须完整留在视口内，四边留 EDGE 间距；
 * loose=true（按住顶栏拖动）→ 允许往视口外溢出，但**始终留一块能抓回来**：
 *   横向至少 160px 可见、纵向整条顶栏（56px）可见。
 * 之所以要宽松版：窗口默认就铺到视口的 94%，严格夹的话左右只剩几十像素可动，
 * 手感上就是「拖不动」。
 */
function clampGeom(g, minW = MIN_W, minH = MIN_H, loose = false) {
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const maxW = Math.max(minW, vw - EDGE * 2);
  const maxH = Math.max(minH, vh - EDGE * 2);
  const w = Math.min(Math.max(Math.round(g.w) || minW, Math.min(minW, maxW)), maxW);
  const h = Math.min(Math.max(Math.round(g.h) || minH, Math.min(minH, maxH)), maxH);
  if (loose) {
    const keepW = Math.min(160, w);      // 横向至少露 160px，够抓住
    const keepH = Math.min(56, h);       // 纵向至少露顶栏，够抓住
    const left = Math.min(Math.max(Math.round(g.left ?? 0), keepW - w), Math.max(keepW - w, vw - keepW));
    const top = Math.min(Math.max(Math.round(g.top ?? 0), 0), Math.max(0, vh - keepH));
    return { w, h, left, top };
  }
  const left = Math.min(Math.max(Math.round(g.left ?? 0), EDGE), Math.max(EDGE, vw - w - EDGE));
  const top = Math.min(Math.max(Math.round(g.top ?? 0), EDGE), Math.max(EDGE, vh - h - EDGE));
  return { w, h, left, top };
}

function loadGeom() {
  const d = defaultGeom();
  const s = newestGeom(STORE_SIZE, srvWin.panel);
  if (s) {
    // 位置用宽松夹：用户拖到边上的位置，下次打开还应该在原处
    return clampGeom({
      w: s.w, h: s.h,
      left: Number.isFinite(Number(s.left)) ? s.left : d.left,
      top: Number.isFinite(Number(s.top)) ? s.top : d.top,
    }, MIN_W, MIN_H, true);
  }
  return clampGeom(d);
}

function applyGeom() {
  if (!wrapEl || !geom) return;
  wrapEl.style.width = geom.w + "px";
  wrapEl.style.height = geom.h + "px";
  wrapEl.style.left = geom.left + "px";
  wrapEl.style.top = geom.top + "px";
}

/** soft=true → 只写 localStorage（拖动过程中，防崩就先记一份）。 */
function saveGeom(soft) {
  persistGeom(STORE_SIZE, "panel", geom, soft);
}

/* ───────────── 最大化：铺满父窗口，再点还原回去 ─────────────
 * 浮窗默认只占视口 ~94%，看剧本/素材时嫌小；顶栏「✕」左边那个方块按钮切这里。
 * 铺满时不留边距、去掉圆角和阴影（贴着窗口边才不别扭），八向热区和抓手一并藏掉，
 * 免得在满屏状态下误拖。还原尺寸取最大化之前那份 geom，不写 localStorage —— 
 * 下次打开还是用户自己调好的窗口大小。 */

function fullGeom() {
  return { w: window.innerWidth, h: window.innerHeight, left: 0, top: 0 };
}

function maxedOf(which) {
  return which === "panel" ? maxed : libMaxed;
}

/** 面板 / 素材库共用：on=true 铺满，false 回到最大化之前的尺寸。 */
function setMaxed(which, on) {
  const isPanel = which === "panel";
  const wrap = isPanel ? wrapEl : libWrapEl;
  if (!wrap) return false;
  if (!!on === maxedOf(which)) return maxedOf(which);

  if (on) {
    if (isPanel) {
      geomBeforeMax = { ...(geom || defaultGeom()) };
      maxed = true;
      geom = fullGeom();
      applyGeom();
    } else {
      libGeomBeforeMax = { ...(libGeom || defaultLibGeom()) };
      libMaxed = true;
      libGeom = fullGeom();
      applyLibGeom();
    }
    wrap.classList.add("drama3-max");
  } else {
    wrap.classList.remove("drama3-max");
    if (isPanel) {
      maxed = false;
      geom = clampGeom(geomBeforeMax || defaultGeom(), MIN_W, MIN_H, true);
      geomBeforeMax = null;
      applyGeom();
    } else {
      libMaxed = false;
      libGeom = clampGeom(libGeomBeforeMax || defaultLibGeom(), LIB_MIN_W, LIB_MIN_H, true);
      libGeomBeforeMax = null;
      applyLibGeom();
    }
  }
  if (window.__D3_DEBUG) console.log(`[drama3] ${which} 最大化=${on}`);
  // 回执给窗口自己换图标（重开面板时 iframe 没重载，靠这条把图标拉回「最大化」）
  const target = isPanel ? frame : libFrame;
  try { target.contentWindow.postMessage({ type: "drama3-win-maxed", maxed: maxedOf(which) }, "*"); } catch (e) {}
  return !!on;
}

/* ───────────── 八向拖拽改大小（面板 / 素材库两个浮窗共用） ───────────── */

const DIRS = ["n", "s", "e", "w", "ne", "nw", "se", "sw"];

// 一个浮窗的几何控制口子：谁在用就传谁的（面板窗口 / 素材库窗口）
const PANEL_WIN = {
  get: () => geom,
  set: (g) => { geom = g; },
  apply: () => applyGeom(),
  save: (soft) => saveGeom(soft),
  live: () => liveSave("panel", saveGeom),
  frame: () => frame,
  minW: MIN_W,
  minH: MIN_H,
};

function startResize(dir, ev, win) {
  const W = win || PANEL_WIN;
  const start0 = W.get();
  if (ev.button !== 0 || !start0) return;
  if (W === LIB_WIN ? libMaxed : maxed) return;   // 铺满状态下不给改大小，点还原再说
  ev.preventDefault();
  ev.stopPropagation();

  const frameEl = W.frame();
  const start = { x: ev.clientX, y: ev.clientY, ...start0 };
  // 关键：不让 iframe 抢走 mousemove
  if (frameEl) frameEl.style.pointerEvents = "none";
  const prevSelect = document.body.style.userSelect;
  document.body.style.userSelect = "none";
  document.body.style.cursor = getComputedStyle(ev.currentTarget).cursor;

  let finished = false;

  const onMove = (e) => {
    if (finished) return;
    if ((e.buttons & 1) === 0) { onUp(); return; }   // 松手了就别再改尺寸
    const dx = e.clientX - start.x;
    const dy = e.clientY - start.y;
    let { w, h, left, top } = start;

    if (dir.includes("e")) w = start.w + dx;
    if (dir.includes("w")) { w = start.w - dx; left = start.left + dx; }
    if (dir.includes("s")) h = start.h + dy;
    if (dir.includes("n")) { h = start.h - dy; top = start.top + dy; }

    // 撞到最小尺寸时把对边钉住，别让窗口整体跟着漂
    if (dir.includes("w") && w < W.minW) { left = start.left + (start.w - W.minW); w = W.minW; }
    if (dir.includes("n") && h < W.minH) { top = start.top + (start.h - W.minH); h = W.minH; }

    W.set(clampGeom({ w, h, left, top }, W.minW, W.minH));
    W.apply();
    W.live();      // 过程中先落一份本地，防浏览器被强杀
  };

  const onUp = () => {
    if (finished) return;
    finished = true;
    document.removeEventListener("mousemove", onMove);
    document.removeEventListener("mouseup", onUp);
    if (frameEl) frameEl.style.pointerEvents = "";
    document.body.style.userSelect = prevSelect;
    document.body.style.cursor = "";
    W.save();
  };

  document.addEventListener("mousemove", onMove);
  document.addEventListener("mouseup", onUp);
}

/** 按住窗口「头部」拖动位置：位移直接加到 left/top，尺寸不变。
 *
 * **千万别再想着「关掉 iframe 的 pointer-events，让父页接 mousemove」**（2026-12-07 实测踩坑）：
 * 真实鼠标按下后，浏览器会把整段手势的 mousemove/mouseup 继续派给「按下时的那个文档」，
 * 也就是 iframe 内部文档；父页把 iframe 的 pointer-events 关了也收不到任何 mousemove，
 * 表现就是「按住拖，窗口一动不动」。用合成事件手动往父页 document 派发是测不出这个问题的。
 *
 * 所以改成：**iframe 自己接整段手势**，每次移动把坐标换成顶层页面坐标发过来，
 * 这边只算位移（anchor 是 mousedown 时的顶层坐标）。iframe 内坐标 + iframe 自身偏移
 * = 指针在顶层页面里的绝对位置，窗口移动时两者同步变化，不会自反馈。
 * 父页自己的 document 监听留作兜底：指针被拖到 iframe 外面时事件会回到父页这边。
 *
 * 只认「按住不放 + 真的移动」：
 *   · 按下后位移不足 DRAG_THRESHOLD 一律当点击，窗口一动不动；
 *   · 每次移动都查 buttons，左键已经松开就当场收尾；
 *   · 两个来源（iframe 转发 / 父页兜底）都用绝对坐标算，重复应用不会叠加错位。
 */
const DRAG_THRESHOLD = 3;   // 按下后挪够这么多像素才算「拖」

// 同一时刻只允许一个窗口在拖；上一次没收尾的话先强制结束
let activeDrag = null;

function startDrag(win, pageX, pageY) {
  const W = win || PANEL_WIN;
  const g0 = W.get();
  if (!g0 || !Number.isFinite(pageX) || !Number.isFinite(pageY)) return;
  if (W === LIB_WIN ? libMaxed : maxed) return;   // 铺满状态下不给拖，点还原再说

  if (activeDrag) activeDrag.end();   // 残留的旧拖动先清掉

  const prevSelect = document.body.style.userSelect;
  document.body.style.userSelect = "none";
  document.body.style.cursor = "move";

  const start = { x: pageX, y: pageY, left: g0.left, top: g0.top, w: g0.w, h: g0.h };
  let moved = false;        // 真的移动过没有（没动过就不算拖，别写回几何）
  let finished = false;

  // 用顶层绝对坐标定位：同一坐标重复来多少次结果都一样
  const applyPage = (x, y) => {
    if (finished || !Number.isFinite(x) || !Number.isFinite(y)) return;
    const dx = x - start.x;
    const dy = y - start.y;
    if (!moved) {
      // 按下后的小抖动 / 单纯点一下：不动
      if (Math.abs(dx) < DRAG_THRESHOLD && Math.abs(dy) < DRAG_THRESHOLD) return;
      moved = true;
    }
    W.set(clampGeom({
      w: start.w, h: start.h,
      left: start.left + dx, top: start.top + dy,
    }, W.minW, W.minH, true));
    W.apply();
    W.live();      // 同上：拖动过程中先落本地
  };

  // 兜底：指针跑到 iframe 外面（窗口被拖小/拖出框）时事件回到父页
  const onParentMove = (e) => {
    if (finished) return;
    if ((e.buttons & 1) === 0) { end(); return; }   // 左键松了 → 立刻收尾
    applyPage(e.clientX, e.clientY);
  };

  const end = () => {
    if (finished) return;
    finished = true;
    document.removeEventListener("mousemove", onParentMove);
    document.removeEventListener("mouseup", end);
    window.removeEventListener("blur", end);
    document.body.style.userSelect = prevSelect;
    document.body.style.cursor = "";
    if (activeDrag === session) activeDrag = null;
    if (moved) W.save();             // 拖到哪儿就记哪儿；纯点击不覆盖上次位置
    if (window.__D3_DEBUG) console.log(`[drama3] 拖动结束 moved=${moved}`);
  };

  const session = { end, move: applyPage };
  activeDrag = session;

  document.addEventListener("mousemove", onParentMove);
  document.addEventListener("mouseup", end);
  window.addEventListener("blur", end);   // 切窗口/失焦也别卡在拖动状态
  if (window.__D3_DEBUG) {
    console.log(`[drama3] 开始拖动 锚点=${Math.round(pageX)},${Math.round(pageY)} ` +
                `left=${start.left} top=${start.top}`);
  }
}

/** 给任意浮窗挂八条边/角热区 + 右下角小抓手。 */
function bindResizeHandles(wrap, win) {
  DIRS.forEach((dir) => {
    const h = document.createElement("div");
    h.className = "dz dz-" + dir;
    h.title = "拖动改变窗口大小";
    h.addEventListener("mousedown", (ev) => startResize(dir, ev, win));
    wrap.appendChild(h);
  });
  const grip = document.createElement("div");
  grip.className = "grip";
  wrap.appendChild(grip);
}

function injectStyle() {
  if (document.getElementById("drama3-win-style")) return;
  const st = document.createElement("style");
  st.id = "drama3-win-style";
  st.textContent = `
.drama3-win{position:absolute;background:#15181d;border:1px solid rgba(150,170,200,.30);
  border-radius:12px;box-shadow:0 28px 90px rgba(0,0,0,.45);
  display:flex;flex-direction:column;box-sizing:border-box}
.drama3-win iframe{flex:1;width:100%;border:0;border-radius:11px;background:#151a21;display:block}
.drama3-win .dz{position:absolute;z-index:5;user-select:none;-webkit-user-select:none}
.drama3-win .dz-n{left:14px;right:14px;top:-4px;height:6px;cursor:ns-resize}
.drama3-win .dz-s{left:14px;right:14px;bottom:-4px;height:9px;cursor:ns-resize}
.drama3-win .dz-w{top:14px;bottom:14px;left:-4px;width:9px;cursor:ew-resize}
.drama3-win .dz-e{top:14px;bottom:14px;right:-4px;width:9px;cursor:ew-resize}
.drama3-win .dz-nw{left:-4px;top:-4px;width:18px;height:18px;cursor:nwse-resize}
.drama3-win .dz-ne{right:-4px;top:-4px;width:18px;height:18px;cursor:nesw-resize}
.drama3-win .dz-sw{left:-4px;bottom:-4px;width:18px;height:18px;cursor:nesw-resize}
.drama3-win .dz-se{right:-4px;bottom:-4px;width:18px;height:18px;cursor:nwse-resize}
.drama3-win .grip{position:absolute;right:1px;bottom:1px;width:18px;height:18px;z-index:6;
  pointer-events:none;border-bottom-right-radius:11px;border:1px solid rgba(255,255,255,.16);
  background:rgba(110,126,150,.55) url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='18' height='18'><g stroke='%23ffffff' stroke-opacity='.92' stroke-width='1.3' stroke-linecap='round' fill='none'><path d='M6 15L15 6M11 15L15 11'/></g></svg>") no-repeat center/contain;
  opacity:.62;transition:opacity .15s}
.drama3-win:hover .grip{opacity:1}
/* 铺满：贴边不留圆角/边框/阴影，拖拽热区和右下抓手一并藏掉（还原后自动回来） */
.drama3-win.drama3-max{border-radius:0;border-color:transparent;box-shadow:none}
.drama3-win.drama3-max iframe{border-radius:0}
.drama3-win.drama3-max .dz,.drama3-win.drama3-max .grip{display:none}`;
  document.head.appendChild(st);
}

function buildOverlay() {
  injectStyle();

  overlay = document.createElement("div");
  overlay.id = "drama3-overlay";
  overlay.style.cssText = [
    "position:fixed", "inset:0", "z-index:2147483000",
    "background:rgba(22,26,33,.42)",
    "backdrop-filter:blur(6px)",
    "display:none",
  ].join(";");

  wrapEl = document.createElement("div");
  wrapEl.id = "drama3-wrap";
  wrapEl.className = "drama3-win";

  frame = document.createElement("iframe");
  frame.setAttribute("allow", "clipboard-write");

  // 加载完成后补发一次切换（面板刚开、iframe 还没就绪时消息会丢）
  frame.addEventListener("load", () => {
    if (!pendingProject) return;
    const p = pendingProject;
    pendingProject = "";
    postToFrame({ type: "drama3-set-project", project: p });
  });

  wrapEl.appendChild(frame);

  // 八条边/角都是热区，最右下角再画一个小抓手提示能拖
  bindResizeHandles(wrapEl, PANEL_WIN);

  overlay.appendChild(wrapEl);

  // 点遮罩空白处关闭；点面板内部不关
  overlay.addEventListener("mousedown", (ev) => {
    if (ev.target === overlay) closePanel();
  });

  document.body.appendChild(overlay);
}

function panelIsOpen() {
  return !!(overlay && overlay.style.display !== "none");
}

/** 面板开着才往后发消息；关着就算了（用户自己点「短剧」时会按 localStorage 打开正确的项目）。 */
function postToFrame(msg) {
  if (!panelIsOpen() || !frame) return false;
  try {
    frame.contentWindow.postMessage(msg, "*");
    return true;
  } catch (e) {
    return false;
  }
}

function openPanel(project) {
  if (!overlay) buildOverlay();
  const proj = project || localStorage.getItem(STORE_KEY) || "";
  const url = panelUrl(proj);
  if (frame.dataset.url !== url) {
    frame.dataset.url = url;
    frame.src = url;
  } else {
    try {
      frame.contentWindow.postMessage({ type: "drama3-refresh" }, "*");
    } catch (e) { /* 跨域不会发生，忽略 */ }
  }
  overlay.style.display = "block";
  if (maxed) setMaxed("panel", false);   // 关掉时是铺满的，再打开回到用户自己的窗口尺寸
  geom = loadGeom();   // 每次打开按视口重新夹一遍（浏览器窗口可能变了）
  applyGeom();
  if (btnEl) btnEl.classList.add("drama3-on");
}

function closePanel() {
  if (!overlay) return;
  // 关之前把当前几何落一份（拖动/改大小若在 mouseup 前就关了，也不至于丢）
  if (!maxed && geom) saveGeom(false);
  overlay.style.display = "none";
  if (btnEl) btnEl.classList.remove("drama3-on");
}

function togglePanel(project) {
  if (overlay && overlay.style.display !== "none") closePanel();
  else openPanel(project);
}

// iframe 里切换项目 / 关闭面板时同步给外面
window.addEventListener("message", (ev) => {
  const data = ev.data;
  if (!data || typeof data !== "object") return;
  if (data.type === "drama3-project" && data.project) {
    localStorage.setItem(STORE_KEY, data.project);
  }
  if (data.type === "drama3-close") closePanel();
  // 素材库 iframe 的关闭请求 / 替换完成回执
  if (data.type === "drama3-close-library") closeLibrary();
  if (data.type === "drama3_asset_replaced") postToFrame(data);
  // iframe 顶栏的「最大化 / 还原」：几何在父页改，改完由 setMaxed 回执换图标
  if (data.type === "drama3-win-max") {
    const srcLib = !!(libFrame && ev.source === libFrame.contentWindow);
    const srcPanel = !!(frame && ev.source === frame.contentWindow);
    if (!srcLib && !srcPanel) return;
    const which = srcLib ? "lib" : "panel";
    setMaxed(which, !maxedOf(which));
  }
  // 按住顶栏拖动窗口：按消息来源判断是哪个 iframe，别让素材库拖错面板
  if (data.type === "drama3-win-drag") {
    const fromLib = libFrame && ev.source === libFrame.contentWindow;
    const fromPanel = frame && ev.source === frame.contentWindow;
    if (fromLib) startDrag(LIB_WIN, Number(data.x), Number(data.y));
    else if (fromPanel) startDrag(PANEL_WIN, Number(data.x), Number(data.y));
  }
  // iframe 里鼠标已经松开 → 立即收尾（快速点一下时松手可能比这条拖动消息先到）
  if (data.type === "drama3-win-drag-end" && activeDrag) activeDrag.end();
  // iframe 转发来的移动（已是顶层页面坐标）
  if (data.type === "drama3-win-drag-move" && activeDrag) activeDrag.move(Number(data.x), Number(data.y));
});

/* ───────────── 素材库：也内嵌在 ComfyUI 里（不再弹浏览器窗口） ─────────────
 * 短剧面板资产卡的「打开素材库」、多图载入节点的「素材库」都调用
 * window.__drama3_openLibrary(url)，由这里统一开一个覆盖在画布上的 iframe。
 * 素材库页面自己会判断 window.parent 有 __drama3_closeLibrary → 内嵌模式。
 */

let libOverlay = null;
let libFrame = null;
let libWrapEl = null;
let libGeom = null;              // {w,h,left,top}
let libMaxed = false;
let libGeomBeforeMax = null;

const STORE_LIB_SIZE = "drama3.libWinSize";   // 跟面板窗口分开记，各存各的
const LIB_MIN_W = 760;
const LIB_MIN_H = 500;

const LIB_WIN = {
  get: () => libGeom,
  set: (g) => { libGeom = g; },
  apply: () => applyLibGeom(),
  save: (soft) => saveLibGeom(soft),
  live: () => liveSave("lib", saveLibGeom),
  frame: () => libFrame,
  minW: LIB_MIN_W,
  minH: LIB_MIN_H,
};

function defaultLibGeom() {
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const w = Math.min(1180, Math.round(vw * 0.94));
  const h = Math.min(820, Math.round(vh * 0.92));
  return { w, h, left: Math.round((vw - w) / 2), top: Math.round((vh - h) / 2) };
}

function loadLibGeom() {
  const d = defaultLibGeom();
  const s = newestGeom(STORE_LIB_SIZE, srvWin.lib);
  if (s) {
    return clampGeom({
      w: s.w, h: s.h,
      left: Number.isFinite(Number(s.left)) ? s.left : d.left,
      top: Number.isFinite(Number(s.top)) ? s.top : d.top,
    }, LIB_MIN_W, LIB_MIN_H, true);
  }
  return clampGeom(d, LIB_MIN_W, LIB_MIN_H);
}

function applyLibGeom() {
  if (!libWrapEl || !libGeom) return;
  libWrapEl.style.width = libGeom.w + "px";
  libWrapEl.style.height = libGeom.h + "px";
  libWrapEl.style.left = libGeom.left + "px";
  libWrapEl.style.top = libGeom.top + "px";
}

/** soft=true → 只写 localStorage（拖动过程中）。 */
function saveLibGeom(soft) {
  persistGeom(STORE_LIB_SIZE, "lib", libGeom, soft);
}

function buildLibraryOverlay() {
  injectStyle();

  libOverlay = document.createElement("div");
  libOverlay.id = "drama3-lib-overlay";
  libOverlay.style.cssText = [
    "position:fixed", "inset:0", "z-index:2147483001",
    "background:rgba(16,20,26,.55)", "backdrop-filter:blur(6px)",
    "display:none",
  ].join(";");

  libWrapEl = document.createElement("div");
  libWrapEl.id = "drama3-lib-wrap";
  libWrapEl.className = "drama3-win";

  libFrame = document.createElement("iframe");
  libFrame.setAttribute("allow", "clipboard-write");
  libWrapEl.appendChild(libFrame);

  // 和短剧面板一样：八条边/角都能拖，右下角有小抓手
  bindResizeHandles(libWrapEl, LIB_WIN);

  libOverlay.appendChild(libWrapEl);
  // 点四周留白处关闭（点素材库页面内部不关）
  libOverlay.addEventListener("mousedown", (ev) => {
    if (ev.target === libOverlay) closeLibrary();
  });
  document.body.appendChild(libOverlay);
}

function openLibrary(url) {
  if (!libOverlay) buildLibraryOverlay();
  const target = url || "/drama3/library";
  if (libFrame.dataset.url !== target) {
    libFrame.dataset.url = target;
    libFrame.src = target;
  } else {
    try { libFrame.contentWindow.postMessage({ type: "drama3-refresh" }, "*"); } catch (e) {}
    // 同一个地址再打开：重新 load 一遍，确保看到最新素材
    libFrame.contentWindow.location.reload();
  }
  if (libMaxed) setMaxed("lib", false);   // 同上：重新打开回到普通窗口
  libGeom = loadLibGeom();     // 每次打开按视口重新夹一遍（浏览器窗口可能变了）
  applyLibGeom();
  libOverlay.style.display = "block";
}

function closeLibrary() {
  // 同面板：关之前把几何落一份
  if (!libMaxed && libGeom) saveLibGeom(false);
  if (libOverlay) libOverlay.style.display = "none";
}

// 给 iframe 内部（短剧面板）和节点前端直接调用
window.__drama3_openLibrary = openLibrary;
window.__drama3_closeLibrary = closeLibrary;


function makeButton() {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.id = "drama3-topbtn";
  btn.title = "短剧面板：剧本 / 提示词 / 资产 / 视频";
  btn.innerHTML = '<span style="margin-right:6px">🎬</span>短剧';
  btn.style.cssText = [
    "display:inline-flex", "align-items:center", "height:32px", "padding:0 14px",
    "border-radius:8px", "border:1px solid rgba(120,170,255,.45)",
    "background:linear-gradient(180deg,#233047,#18202e)",
    "color:#cfe0ff", "font-size:13px", "font-weight:600", "cursor:pointer",
    "letter-spacing:.5px", "transition:all .15s",
  ].join(";");
  btn.addEventListener("mouseenter", () => {
    btn.style.background = "linear-gradient(180deg,#2c3c58,#1d2738)";
    btn.style.borderColor = "rgba(140,190,255,.8)";
  });
  btn.addEventListener("mouseleave", () => {
    btn.style.background = "linear-gradient(180deg,#233047,#18202e)";
    btn.style.borderColor = "rgba(120,170,255,.45)";
  });
  btn.addEventListener("click", () => togglePanel());
  return btn;
}

function mountButton() {
  if (btnEl && document.body.contains(btnEl)) return true;

  // 新版前端：菜单右侧那组按钮（设置/帮助…）前面插一个
  try {
    const group = app?.menu?.settingsGroup?.element;
    if (group && group.parentElement) {
      btnEl = btnEl || makeButton();
      group.parentElement.insertBefore(btnEl, group);
      return true;
    }
  } catch (e) { /* 往下试老位置 */ }

  // 兜底：老版 .comfy-menu。位置不完美，但至少能用
  const menu = document.querySelector(".comfy-menu");
  if (menu) {
    btnEl = btnEl || makeButton();
    menu.appendChild(btnEl);
    return true;
  }
  return false;
}

app.registerExtension({
  name: "Drama3.Panel",
  async setup() {
    // 先把后端记的窗口几何拉回来（两个浮窗打开时要按这份摆位）
    pullWindowGeom();

    // 关页面 / 刷新前最后落一份（sendBeacon，能发出去）
    window.addEventListener("pagehide", () => {
      try {
        if (geom && !maxed) { geom.ts = Date.now(); localStorage.setItem(STORE_SIZE, JSON.stringify(geom)); pushWindowGeom("panel", geom, true); }
        if (libGeom && !libMaxed) { libGeom.ts = Date.now(); localStorage.setItem(STORE_LIB_SIZE, JSON.stringify(libGeom)); pushWindowGeom("lib", libGeom, true); }
      } catch (e) { /* 关页面了，失败也就算了 */ }
    });

    // 菜单栏要等一轮渲染才在，最多重试 40 次（约 8 秒）
    let tries = 0;
    const timer = setInterval(() => {
      tries += 1;
      if (mountButton() || tries > 40) clearInterval(timer);
    }, 200);

    // 后端推这个事件过来，两种用法：
    //   open !== false → 直接把面板弹出来（用户执行「短剧面板」节点 = 他要看）
    //   open === false → 只把「当前项目」切成这部剧，**不弹面板**
    //     （用户 2026-12-05 要求：技能建资产/视频工作流时别把短剧页面顶出来，
    //      他什么时候想看自己点顶部「短剧」按钮；面板本来就开着就就地切项目）
    if (app.api?.addEventListener) {
      app.api.addEventListener("drama3.open", (ev) => {
        const detail = ev?.detail || {};
        const project = detail.project || "";
        const wantOpen = detail.open !== false;
        if (project) {
          localStorage.setItem(STORE_KEY, project);
          // iframe 里自己读的是这个键（同源，能直接写）；下次打开就算没带 ?project 也对得上
          localStorage.setItem("drama3.project", project);
        }
        if (!wantOpen) {
          const ok = postToFrame({ type: "drama3-set-project", project });
          pendingProject = ok ? "" : project;   // 没发出去就等 iframe onload 补
          return;
        }
        openPanel(project);
      });
    }

    // 快捷键：Alt+D
    window.addEventListener("keydown", (ev) => {
      if (ev.altKey && (ev.key === "d" || ev.key === "D")) {
        ev.preventDefault();
        togglePanel();
      }
    });

    // 浏览器窗口变小了，把两个浮窗拉回视口内；铺满中的跟着重新铺满
    window.addEventListener("resize", () => {
      if (panelIsOpen() && geom) { geom = maxed ? fullGeom() : clampGeom(geom); applyGeom(); }
      if (libGeom && libOverlay && libOverlay.style.display !== "none") {
        libGeom = libMaxed ? fullGeom() : clampGeom(libGeom, LIB_MIN_W, LIB_MIN_H);
        applyLibGeom();
      }
    });
  },
});

console.log("[Drama3Panel] 前端扩展已注册");
