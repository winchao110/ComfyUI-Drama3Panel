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
 *   松手时把 w/h/left/top 存进 localStorage（drama3.winSize），下次打开还是这个大小。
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
let geom = null;         // {w,h,left,top}
// 面板刚打开/还在加载时 postMessage 可能丢，先记下来等 iframe onload 补发
let pendingProject = "";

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

/** 尺寸/位置全夹到视口里：够不着的地方拉回来，最小尺寸兜底。 */
function clampGeom(g) {
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const maxW = Math.max(MIN_W, vw - EDGE * 2);
  const maxH = Math.max(MIN_H, vh - EDGE * 2);
  const w = Math.min(Math.max(Math.round(g.w) || MIN_W, Math.min(MIN_W, maxW)), maxW);
  const h = Math.min(Math.max(Math.round(g.h) || MIN_H, Math.min(MIN_H, maxH)), maxH);
  const left = Math.min(Math.max(Math.round(g.left ?? 0), EDGE), Math.max(EDGE, vw - w - EDGE));
  const top = Math.min(Math.max(Math.round(g.top ?? 0), EDGE), Math.max(EDGE, vh - h - EDGE));
  return { w, h, left, top };
}

function loadGeom() {
  const d = defaultGeom();
  try {
    const s = JSON.parse(localStorage.getItem(STORE_SIZE) || "null");
    if (s && Number(s.w) > 0 && Number(s.h) > 0) {
      return clampGeom({
        w: s.w, h: s.h,
        left: Number.isFinite(Number(s.left)) ? s.left : d.left,
        top: Number.isFinite(Number(s.top)) ? s.top : d.top,
      });
    }
  } catch (e) { /* 存的坏了就当没存过 */ }
  return clampGeom(d);
}

function applyGeom() {
  if (!wrapEl || !geom) return;
  wrapEl.style.width = geom.w + "px";
  wrapEl.style.height = geom.h + "px";
  wrapEl.style.left = geom.left + "px";
  wrapEl.style.top = geom.top + "px";
}

function saveGeom() {
  try { localStorage.setItem(STORE_SIZE, JSON.stringify(geom)); } catch (e) {}
}

/* ───────────── 八向拖拽改大小 ───────────── */

const DIRS = ["n", "s", "e", "w", "ne", "nw", "se", "sw"];

function startResize(dir, ev) {
  if (ev.button !== 0 || !geom) return;
  ev.preventDefault();
  ev.stopPropagation();

  const start = { x: ev.clientX, y: ev.clientY, ...geom };
  // 关键：不让 iframe 抢走 mousemove
  if (frame) frame.style.pointerEvents = "none";
  const prevSelect = document.body.style.userSelect;
  document.body.style.userSelect = "none";
  document.body.style.cursor = getComputedStyle(ev.currentTarget).cursor;

  const onMove = (e) => {
    const dx = e.clientX - start.x;
    const dy = e.clientY - start.y;
    let { w, h, left, top } = start;

    if (dir.includes("e")) w = start.w + dx;
    if (dir.includes("w")) { w = start.w - dx; left = start.left + dx; }
    if (dir.includes("s")) h = start.h + dy;
    if (dir.includes("n")) { h = start.h - dy; top = start.top + dy; }

    // 撞到最小尺寸时把对边钉住，别让窗口整体跟着漂
    if (dir.includes("w") && w < MIN_W) { left = start.left + (start.w - MIN_W); w = MIN_W; }
    if (dir.includes("n") && h < MIN_H) { top = start.top + (start.h - MIN_H); h = MIN_H; }

    geom = clampGeom({ w, h, left, top });
    applyGeom();
  };

  const onUp = () => {
    document.removeEventListener("mousemove", onMove);
    document.removeEventListener("mouseup", onUp);
    if (frame) frame.style.pointerEvents = "";
    document.body.style.userSelect = prevSelect;
    document.body.style.cursor = "";
    saveGeom();
  };

  document.addEventListener("mousemove", onMove);
  document.addEventListener("mouseup", onUp);
}

function injectStyle() {
  if (document.getElementById("drama3-win-style")) return;
  const st = document.createElement("style");
  st.id = "drama3-win-style";
  st.textContent = `
#drama3-wrap{position:absolute;background:#15181d;border:1px solid rgba(150,170,200,.30);
  border-radius:12px;box-shadow:0 28px 90px rgba(0,0,0,.45);
  display:flex;flex-direction:column;box-sizing:border-box}
#drama3-wrap iframe{flex:1;width:100%;border:0;border-radius:11px;background:#151a21;display:block}
#drama3-wrap .dz{position:absolute;z-index:5;user-select:none;-webkit-user-select:none}
#drama3-wrap .dz-n{left:14px;right:14px;top:-4px;height:9px;cursor:ns-resize}
#drama3-wrap .dz-s{left:14px;right:14px;bottom:-4px;height:9px;cursor:ns-resize}
#drama3-wrap .dz-w{top:14px;bottom:14px;left:-4px;width:9px;cursor:ew-resize}
#drama3-wrap .dz-e{top:14px;bottom:14px;right:-4px;width:9px;cursor:ew-resize}
#drama3-wrap .dz-nw{left:-4px;top:-4px;width:18px;height:18px;cursor:nwse-resize}
#drama3-wrap .dz-ne{right:-4px;top:-4px;width:18px;height:18px;cursor:nesw-resize}
#drama3-wrap .dz-sw{left:-4px;bottom:-4px;width:18px;height:18px;cursor:nesw-resize}
#drama3-wrap .dz-se{right:-4px;bottom:-4px;width:18px;height:18px;cursor:nwse-resize}
#drama3-wrap .grip{position:absolute;right:1px;bottom:1px;width:18px;height:18px;z-index:6;
  pointer-events:none;border-bottom-right-radius:11px;border:1px solid rgba(255,255,255,.16);
  background:rgba(110,126,150,.55) url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='18' height='18'><g stroke='%23ffffff' stroke-opacity='.92' stroke-width='1.3' stroke-linecap='round' fill='none'><path d='M6 15L15 6M11 15L15 11'/></g></svg>") no-repeat center/contain;
  opacity:.62;transition:opacity .15s}
#drama3-wrap:hover .grip{opacity:1}`;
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
  DIRS.forEach((dir) => {
    const h = document.createElement("div");
    h.className = "dz dz-" + dir;
    h.title = "拖动改变窗口大小";
    h.addEventListener("mousedown", (ev) => startResize(dir, ev));
    wrapEl.appendChild(h);
  });
  const grip = document.createElement("div");
  grip.className = "grip";
  wrapEl.appendChild(grip);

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
  geom = loadGeom();   // 每次打开按视口重新夹一遍（浏览器窗口可能变了）
  applyGeom();
  if (btnEl) btnEl.classList.add("drama3-on");
}

function closePanel() {
  if (!overlay) return;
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
});

/* ───────────── 素材库：也内嵌在 ComfyUI 里（不再弹浏览器窗口） ─────────────
 * 短剧面板资产卡的「打开素材库」、多图载入节点的「素材库」都调用
 * window.__drama3_openLibrary(url)，由这里统一开一个覆盖在画布上的 iframe。
 * 素材库页面自己会判断 window.parent 有 __drama3_closeLibrary → 内嵌模式。
 */

let libOverlay = null;
let libFrame = null;

function buildLibraryOverlay() {
  libOverlay = document.createElement("div");
  libOverlay.id = "drama3-lib-overlay";
  libOverlay.style.cssText = [
    "position:fixed", "inset:0", "z-index:2147483001",
    "background:rgba(16,20,26,.55)", "backdrop-filter:blur(6px)",
    "display:none", "padding:14px", "box-sizing:border-box",
  ].join(";");

  libFrame = document.createElement("iframe");
  libFrame.setAttribute("allow", "clipboard-write");
  libFrame.style.cssText = [
    "width:100%", "height:100%", "border:0", "border-radius:12px",
    "background:#151a21", "display:block", "box-shadow:0 28px 90px rgba(0,0,0,.5)",
  ].join(";");

  libOverlay.appendChild(libFrame);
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
  libOverlay.style.display = "block";
}

function closeLibrary() {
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

    // 浏览器窗口变小了，把浮窗拉回视口内
    window.addEventListener("resize", () => {
      if (!panelIsOpen() || !geom) return;
      geom = clampGeom(geom);
      applyGeom();
    });
  },
});

console.log("[Drama3Panel] 前端扩展已注册");
