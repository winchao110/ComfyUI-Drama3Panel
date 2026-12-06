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
 */
import { app } from "../../scripts/app.js";

const ROUTE = "/drama3";
const STORE_KEY = "drama3.lastProject";

let overlay = null;
let frame = null;
let btnEl = null;
// 面板刚打开/还在加载时 postMessage 可能丢，先记下来等 iframe onload 补发
let pendingProject = "";

function panelUrl(project) {
  const q = project ? `?project=${encodeURIComponent(project)}` : "";
  return `${ROUTE}/ui${q}`;
}

function buildOverlay() {
  overlay = document.createElement("div");
  overlay.id = "drama3-overlay";
  overlay.style.cssText = [
    "position:fixed", "inset:0", "z-index:2147483000",
    "background:rgba(22,26,33,.42)",
    "backdrop-filter:blur(6px)",
    "display:none", "align-items:center", "justify-content:center",
  ].join(";");

  const wrap = document.createElement("div");
  wrap.style.cssText = [
    "position:relative", "width:min(1520px,96vw)", "height:min(940px,94vh)",
    "background:#f4f5f7", "border:1px solid #dfe3e9", "border-radius:12px",
    "box-shadow:0 28px 90px rgba(16,24,40,.28)", "overflow:hidden",
    "display:flex", "flex-direction:column",
  ].join(";");

  frame = document.createElement("iframe");
  frame.style.cssText = "flex:1;width:100%;border:0;background:#f4f5f7;display:block";
  frame.setAttribute("allow", "clipboard-write");

  // 加载完成后补发一次切换（面板刚开、iframe 还没就绪时消息会丢）
  frame.addEventListener("load", () => {
    if (!pendingProject) return;
    const p = pendingProject;
    pendingProject = "";
    postToFrame({ type: "drama3-set-project", project: p });
  });

  wrap.appendChild(frame);
  overlay.appendChild(wrap);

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
  overlay.style.display = "flex";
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
});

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
  },
});

console.log("[Drama3Panel] 前端扩展已注册");
