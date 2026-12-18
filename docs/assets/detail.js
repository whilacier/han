
/* 汉字字典 · 单字详解（全站唯一页面）
   用法：detail.html?char=4E88  或  detail.html?char=予
   数据按需读取 data/<码点>.json；本地直接双击打开（file://）时浏览器不允许读 json，
   会自动回退加载同名的 data/<码点>.js。字形合并图与笔顺矢量都只在点开
   「字源字形」栏以后才请求，没点开的字不消耗这部分流量。 */
(function () {
"use strict";

/* ===== 基本解释 / 详细解释：把轻量文本标记渲染成原站风格 ===== */
function _dxEn(s){
  var h = inlineImgs(s);
  h = h.replace(/\u27e6(.*?)\u27e7/g, function(_, t){
    var w = t.replace(/^\[|\]$/g, "");
    return '<span class="dx-en">[' + w + ']</span>';
  });
  return h;
}
function isDictText(text){
  return typeof text === "string" && /(^|\n)@(head|gyread|read|pos|no|sense|ex|cit|also)\t/.test(text);
}
function renderDictText(text, kind){
  kind = kind === "dict" ? "dict" : "detail";
  if(!text) return '<p class="empty">暂无收录</p>';
  var lines = text.split("\n"), out = [], i = 0, listOpen = false, curNo = "";
  var listCls = "dx-list" + (kind === "dict" ? " dx-list--gy" : "");
  function closeList(){ if(listOpen){ out.push('</ol>'); listOpen = false; } }
  function citWrap(items){
    if(!items.length) return;
    if(kind === "dict"){
      out.push('<div class="dx-citwrap"><span class="dx-tag">书证</span>'
        + '<ul class="dx-cit dx-cit--gy">' + items.join("") + '</ul></div>');
    } else {
      out.push('<ul class="dx-cit">' + items.join("") + '</ul>');
    }
  }
  while(i < lines.length){
    var line = lines[i];
    if(!line){ i++; continue; }
    var tab = line.indexOf("\t");
    var tag = tab >= 0 ? line.slice(0,tab) : "";
    var rest = tab >= 0 ? line.slice(tab+1) : line;
    if(tag === "@head"){
      closeList();
      out.push('<div class="dx-read"><span class="ch">'+inlineImgs(rest)+'</span></div>');
      i++;
    } else if(tag === "@gyread"){
      closeList();
      var gp = rest.split("\t");
      var gh = '<div class="dx-read">';
      if(gp[0]) gh += '<span class="ch">'+inlineImgs(gp[0])+'</span>';
      if(gp[1]) gh += '<span class="py">'+esc(gp[1])+'</span>';
      if(gp[2]) gh += '<span class="zy">'+esc(gp[2])+'</span>';
      out.push(gh+'</div>');
      i++;
    } else if(tag === "@read"){
      closeList();
      var parts = rest.split("\t");
      var h = '<div class="dx-read"><span class="py">'+esc(parts[0]||"")+'</span>';
      if(parts[1]) h += '<span class="zy">'+esc(parts[1])+'</span>';
      out.push(h+'</div>');
      i++;
    } else if(tag === "@no"){
      curNo = rest;
      i++;
    } else if(tag === "@pos"){
      closeList();
      out.push('<span class="dx-pos">'+esc(rest)+'</span>');
      out.push('<ol class="'+listCls+'">'); listOpen = true;
      i++;
    } else if(tag === "@sense"){
      if(!listOpen){ out.push('<ol class="'+listCls+'">'); listOpen = true; }
      var noAttr = curNo ? ' data-no="'+esc(curNo).replace(/"/g,"&quot;")+'"' : '';
      out.push('<li class="dx-item"><div class="dx-def"'+noAttr+'>'+_dxEn(rest)+'</div>');
      curNo = "";
      var j = i+1, citItems = [];
      while(j < lines.length){
        var l2 = lines[j], t2 = l2.indexOf("\t"), g2 = t2>=0?l2.slice(0,t2):"";
        if(g2 === "@cit"){
          var seg = l2.slice(t2+1), ti = seg.indexOf("\t");
          var q = ti>=0?seg.slice(0,ti):seg, srcn = ti>=0?seg.slice(ti+1):"";
          if(kind === "dict"){
            citItems.push('<li>'+(srcn?'<span class="src">'+inlineImgs(srcn)+'</span>'
              +'<span class="dash">：</span>':'')+'<span class="txt">'+inlineImgs(q)+'</span></li>');
          } else {
            citItems.push('<li><span class="txt">'+inlineImgs(q)+'</span>'
              +'<span class="dash">——</span><span class="src">'+inlineImgs(srcn)+'</span></li>');
          }
          j++;
        } else if(g2 === "@also"){
          citWrap(citItems); citItems = [];
          out.push('<div class="dx-tagwrap"><span class="dx-tag">例如</span> '
            +'<span class="dx-also">'+inlineImgs(l2.slice(t2+1))+'</span></div>');
          j++;
        } else if(g2 === "@ex"){
          out.push('<div class="dx-eg"><span class="eglab">例如</span>'
            +'<span class="egtxt">'+inlineImgs(l2.slice(t2+1))+'</span></div>');
          j++;
        } else break;
      }
      citWrap(citItems);
      out.push('</li>');
      i = j;
    } else if(tag === "@ex"){
      out.push('<div class="dx-tagwrap"><div class="dx-eg"><span class="eglab">例如</span>'
        +'<span class="egtxt">'+inlineImgs(rest)+'</span></div></div>');
      i++;
    } else {
      closeList();
      out.push('<p class="line">'+inlineImgs(rest)+'</p>');
      i++;
    }
  }
  closeList();
  return out.join("\n");
}

var IMG_TOKEN = "[[img]]";
var INLINE_TOKEN = "[[imgi]]";
var INLINE_END = "[[/imgi]]";
/* 句中小字图：随文字行内显示，同样走懒加载。
   令牌形如 [[imgi]]地址::替代字[[/imgi]]，结束标记之后的才是正文。
   旧数据没有结束标记时按"首个码点是否生僻字"回退，宁可多显示也绝不吞掉正文。 */
function inlineImgs(s) {
  if (s.indexOf(INLINE_TOKEN) < 0) return esc(s);
  var out = "", rest = s;
  for (;;) {
    var i = rest.indexOf(INLINE_TOKEN);
    if (i < 0) { out += esc(rest); break; }
    out += esc(rest.slice(0, i));
    var body = rest.slice(i + INLINE_TOKEN.length);
    var e = body.indexOf(INLINE_END);
    var seg = e < 0 ? body : body.slice(0, e);
    rest = e < 0 ? "" : body.slice(e + INLINE_END.length);
    var k = seg.indexOf("::");
    var url = (k >= 0 ? seg.slice(0, k) : seg).trim();
    var alt = (k >= 0 ? seg.slice(k + 2) : "").trim();
    if (e < 0) {
      var tail = k >= 0 ? seg.slice(k + 2) : seg;
      var cp = Array.from(tail)[0] || "";
      var cc = cp ? cp.codePointAt(0) : 0;
      if (cc >= 0x20000 && cc <= 0x3ffff) {
        alt = cp; rest = tail.slice(cp.length) + rest;
      } else {
        alt = ""; rest = tail + rest;
      }
    }
    var sa = esc(alt).replace(/"/g, "&quot;");
    out += '<img class="ichar" data-src="' + url.replace(/"/g, "%22") + '" alt="' + sa
      + '" title="' + sa + '" referrerpolicy="no-referrer" onerror="this.style.display=\'none\'">';
    if (e < 0 && !alt) break;
  }
  return out;
}
var APP = "detail.html";
var Q = new URLSearchParams(location.search);
var ARG = (Q.get("char") || Q.get("c") || Q.get("q") || "").trim();
var PANES = [["基本解释","basic",0],["详细解释","detail",0],["笔划五行","parts",0],
  ["國語辭典","dict",0],["康熙字典","kangxi",0],["说文解字","shuowen",0],
  ["字源字形","glyph",0],["组词","words",1],["成语","idioms",1]];
var LABELS = /^(书证|例如|常用词组|同本义|本义|又如|另见|方言读音|音系简文|音标 & 周边语言|字源演变|字形对比|各书体字形实例|异体字|说文解字注|▼.*)$/;
var app = document.getElementById("app");
var esc = function (s) {
  return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
};
function toCp(s) {
  if (!s) return "";
  if (/^[0-9A-Fa-f]{4,6}$/.test(s)) return s.toUpperCase();
  var c = s.codePointAt(0);
  return c ? c.toString(16).toUpperCase().padStart(4, "0") : "";
}
function fetchJson(path) {
  return fetch(path, {cache: "no-cache"}).then(function (r) {
    if (!r.ok) throw new Error("http " + r.status);
    return r.json();
  }).catch(function () {
    return new Promise(function (res, rej) {
      var s = document.createElement("script");
      s.src = path.replace(/\.json/, ".js");
      s.onload = function () {
        var d = window.__HD__;
        if (d) { try { delete window.__HD__; } catch (e) { window.__HD__ = null; } res(d); }
        else { rej(new Error("empty")); }
      };
      s.onerror = function () { rej(new Error("script")); };
      document.head.appendChild(s);
    });
  });
}

/* ---- 图片：真实地址先放 data-src，点开栏目并滚到视口附近才写进 src ---- */
function imgFigure(tok) {
  var body = tok.slice(IMG_TOKEN.length);
  var i = body.indexOf("::");
  var url = (i >= 0 ? body.slice(0, i) : body).trim();
  var alt = (i >= 0 ? body.slice(i + 2) : "").trim();
  var big = /^glyphs\//.test(url);
  var sa = esc(alt).replace(/"/g, "&quot;");
  return '<figure class="' + (big ? "sheetfig" : "glyphfig") + '"><img class="'
    + (big ? "sheetimg" : "glyphimg") + '" data-src="' + url.replace(/"/g, "%22")
    + '" alt="' + sa + '" title="' + sa + '" referrerpolicy="no-referrer"'
    + ' onerror="this.parentNode.style.display=\'none\'">'
    + (!big && alt ? '<figcaption class="imgcap">' + sa + '</figcaption>' : "") + '</figure>';
}
var glyphObserver = null;
var _fitTimer = null;
var SHEET_MAX_W = 0;   /* 该字合并图的最大原始宽度，由 data 下发，保证各栏缩放一致 */
/* 一批图陆续加载完再统一算一次缩放，避免只看到部分图片时算出不一致的比例 */
function scheduleFit(pane) {
  if (_fitTimer) clearTimeout(_fitTimer);
  _fitTimer = setTimeout(function () { fitSheets(pane); }, 260);
}
/* 各组合并图的原始宽度不同，浏览器只缩不放，会让不同栏目的字形大小不一致。
   这里按同一缩放比统一尺寸，保证同一字下所有合并图里的字形大小一致。 */
function fitSheets(pane) {
  if (!pane) return;
  var imgs = pane.querySelectorAll("img.sheetimg");
  if (!imgs.length) return;
  var avail = (pane.clientWidth || 0) - 10;
  var maxW = SHEET_MAX_W, i, nw;
  if (!maxW) {
    for (i = 0; i < imgs.length; i++) { nw = imgs[i].naturalWidth || 0; if (nw > maxW) maxW = nw; }
  }
  if (avail < 40 || !maxW) return;
  var scale = avail / maxW;
  for (i = 0; i < imgs.length; i++) {
    nw = imgs[i].naturalWidth || 0;
    if (!nw) continue;
    imgs[i].style.maxWidth = "none";
    imgs[i].style.width = Math.round(nw * scale) + "px";
    imgs[i].style.height = Math.round((imgs[i].naturalHeight || 0) * scale) + "px";
  }
}
function loadPaneImages(pane) {
  if (!pane) return;
  var imgs = pane.querySelectorAll("img.glyphimg[data-src], img.sheetimg[data-src], img.ichar[data-src]");
  if (!imgs.length) return;
  function load(im) {
    if (im.getAttribute("src")) return;
    im.setAttribute("src", im.getAttribute("data-src"));
    /* 观察器只建一次，不能记着第一次那个栏目；按图片自己所在栏目取，缩放才落到对的地方 */
    var home = (im.closest && im.closest(".pane")) || pane;
    if (/(^|\s)sheetimg(\s|$)/.test(im.className)) {
      if (im.complete && im.naturalWidth) fitSheets(home);
      else im.addEventListener("load", function () { fitSheets(home); });
      scheduleFit(home);
    }
  }
  if (typeof IntersectionObserver === "undefined") {
    Array.prototype.forEach.call(imgs, load);
    return;
  }
  if (!glyphObserver) {
    glyphObserver = new IntersectionObserver(function (entries) {
      entries.forEach(function (en) { if (en.isIntersecting) { load(en.target); glyphObserver.unobserve(en.target); } });
    }, {rootMargin: "240px 0px"});
  }
  Array.prototype.forEach.call(imgs, function (im) { glyphObserver.observe(im); });
}
if (typeof window !== "undefined") {
  var _fitT = null;
  window.addEventListener("resize", function () {
    if (_fitT) clearTimeout(_fitT);
    _fitT = setTimeout(function () {
      Array.prototype.forEach.call(document.querySelectorAll(".pane"), fitSheets);
    }, 160);
  });
}
function toHtml(text, chipMode) {
  if (!text) return '<p class="empty">暂无收录</p>';
  var out = [], grp = [], lastCap = null;
  function flush() { if (grp.length) { out.push('<div class="imgrow">' + grp.join("") + "</div>"); grp = []; } }
  text.split("\n").forEach(function (l) {
    var s = l.trim(); if (!s) return;
    if (s.indexOf(IMG_TOKEN) === 0) {
      grp.push(imgFigure(s));
      lastCap = s.indexOf("::") >= 0 ? s.slice(s.indexOf("::") + 2).trim() : "";
      return;
    }
    if (/^\[图\]/.test(s)) return;
    if (lastCap !== null && s === lastCap) { lastCap = null; return; }
    lastCap = null;
    flush();
    var e = inlineImgs(s);
    if (chipMode) { out.push('<span class="word">' + e + "</span>"); return; }
    if (LABELS.test(s)) out.push('<p class="line label">' + e + "</p>");
    else if (/^[（(]?[①-⑩]?\d{1,2}[）)]/.test(s)) out.push('<p class="line num">' + e + "</p>");
    else if (/^【[^】]{1,8}】/.test(s) || /^「.*」的(组词|成语)$/.test(s)) out.push('<p class="line head">' + e + "</p>");
    else out.push('<p class="line">' + e + "</p>");
  });
  flush();
  return out.join("\n");
}

/* ---- 顶部字头笔顺：默认显示宋体大字，点圆钮才按需拉取笔画矢量并循环播放 ---- */
var HW_SVG = '<svg viewBox="0 0 24 24" width="24" height="24" aria-hidden="true">'
  + '<path d="M8 5.5v13l11-6.5z" fill="currentColor"/></svg>';
var PAUSE_SVG = '<svg viewBox="0 0 24 24" width="24" height="24" aria-hidden="true">'
  + '<rect x="6.5" y="5" width="3.6" height="14" rx="1" fill="currentColor"/>'
  + '<rect x="13.9" y="5" width="3.6" height="14" rx="1" fill="currentColor"/></svg>';
var SPIN_SVG = '<svg class="hwspin" viewBox="0 0 24 24" width="22" height="22" aria-hidden="true">'
  + '<circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" stroke-width="2.6" opacity=".35"/>'
  + '<path d="M21 12a9 9 0 0 0-9-9" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round"/></svg>';
var hw = null, hwState = "idle", hwData = null, hwCp = null, hwWord = "", hwBusy = false, hwLoop = null;
function hwBtn() { return document.getElementById("hwPlay"); }
function hwBox() { return document.getElementById("hwAnim"); }
function hwStatic() { return document.getElementById("hwStatic"); }
function hwReady() {
  return !!(hwData && hwData.strokes && hwData.strokes.length && typeof HanziWriter !== "undefined");
}
function hwShowAnim(on) {
  var st = hwStatic(), an = hwBox();
  if (st) st.style.display = on ? "none" : "";
  if (an) an.style.display = on ? "" : "none";
}
function hwSetIcon(kind, disabled) {
  var b = hwBtn();
  if (!b) return;
  b.innerHTML = kind === "pause" ? PAUSE_SVG : HW_SVG;
  b.classList.toggle("is-playing", kind === "pause");
  b.classList.toggle("is-loading", kind === "loading");
  if (kind === "loading") b.innerHTML = SPIN_SVG;
  b.disabled = !!disabled;
}
function hwClearLoop() { if (hwLoop) { clearTimeout(hwLoop); hwLoop = null; } }
function hwReset() {
  hwClearLoop();
  if (hw) { try { hw.cancelAnimation(); } catch (e) {} }
  hwState = "idle";
  hwShowAnim(false);
  hwSetIcon("play", false);
}
/* 从头播一遍，播完停顿片刻自动从头再来，形成循环 */
function hwStart() {
  if (!hwReady()) return;
  hwClearLoop();
  try { hw.hideCharacter({duration: 0}); } catch (e) {}
  hwShowAnim(true);
  hwState = "playing";
  hwSetIcon("pause", false);
  hw.animateCharacter({
    onComplete: function () {
      if (hwState !== "playing") return;
      hwLoop = setTimeout(hwStart, 900);
    }
  });
}
function hwToggle() {
  if (hwBusy) return;
  if (hwState === "playing") {
    hwClearLoop();
    try { hw.pauseAnimation(); } catch (e) {}
    hwState = "paused";
    hwSetIcon("play", false);
    return;
  }
  if (hwState === "paused") {
    try { hw.resumeAnimation(); } catch (e) {}
    hwState = "playing";
    hwSetIcon("pause", false);
    return;
  }
  /* 首次点击：先拉笔画矢量，再循环播放 */
  if (hwReady()) { hwStart(); return; }
  if (typeof HanziWriter === "undefined" || hwCp === null) { hwSetIcon("play", true); return; }
  hwBusy = true;
  hwSetIcon("loading", true);
  fetchJson("strokes/" + hwCp + ".json").then(function (sd) {
    hwBusy = false;
    if (!sd || !sd.strokes || !sd.strokes.length) {
      hwData = null;
      var b = hwBtn();
      if (b) b.style.display = "none";
      return;
    }
    hwData = sd;
    var box = hwBox();
    if (!box) return;
    hw = HanziWriter.create(box, hwWord, {
      width: 120, height: 120, padding: 4,
      showCharacter: false, showOutline: true,
      strokeColor: "#1d1712", outlineColor: "#d9ccb0", radicalColor: "#1d4e5f",
      strokeAnimationSpeed: 1, delayBetweenStrokes: 260, strokeFadeDuration: 160,
      charDataLoader: function (c, onLoad) { onLoad({strokes: sd.strokes, medians: sd.medians || []}); }
    });
    box.removeAttribute("data-char");
    hwStart();
  }).catch(function () {
    hwBusy = false;
    var b = hwBtn();
    if (b) b.style.display = "none";
  });
}
/* 渲染字头后调用：决定播放钮显隐并绑定一次点击；切字时复位动画 */
function initHeadStroke(cp, word, count) {
  hw = null; hwData = null; hwCp = cp; hwWord = word; hwBusy = false; hwClearLoop(); hwState = "idle";
  var b = hwBtn(), an = hwBox();
  if (an) an.innerHTML = "";
  hwShowAnim(false);
  if (!b) return;
  b.onclick = hwToggle;
  var can = !!(count && typeof HanziWriter !== "undefined");
  b.style.display = can ? "" : "none";
  if (can) hwSetIcon("play", false);
}

/* ===== 部件拆分：结构 / 一级部件 / 基础部件 / 拆解层级 / 全部拆法 =====
   拆解数据由使用方自行放入站点 data/ 目录，页面只按需读取、不改动这些文件：
     data/meta.js        -> window.__HZM__ = {abbr:{}, cm:{}, ps:{}}
     data/wuxing.js      -> window.__HZW__ = {木:…, 火:…, 土:…, 金:…, 水:…, 待定:…}
     data/<码点前两位>.js -> window.__HZD__[前两位] = { "码点": {s,p,b,t,a}, … }
   只在点开「部件拆分」栏时才请求，没点开的字不消耗这部分流量。 */
var PT_SCRIPTS = {};
function ptScript(src) {
  if (PT_SCRIPTS[src]) return PT_SCRIPTS[src];
  PT_SCRIPTS[src] = new Promise(function (res) {
    var s = document.createElement("script");
    s.src = src;
    s.onload = function () { res(true); };
    s.onerror = function () { res(false); };
    document.head.appendChild(s);
  });
  return PT_SCRIPTS[src];
}
var PT_WX = {}, PT_WX_ORDER = ["木", "火", "土", "金", "水", "待定"];
var PT_WX_COLOR = {"木": "#417a5a", "火": "#b4432e", "土": "#a97e22",
  "金": "#0000FF", "水": "#2f5d8a", "待定": "#9a9184"};
/* 整字的五行取 JSON 的 wuxing 字段，颜色沿用部件五行的同一套配色 */
function wxColor(w) { return PT_WX_COLOR[w] || PT_WX_COLOR["待定"]; }
function ptEsc(s) {
  return String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;")
    .replace(/>/g, "&gt;").replace(/"/g, "&quot;");
}
function ptBuildWx(groups) {
  PT_WX = {};
  PT_WX_ORDER.forEach(function (g) {
    var cs = Array.from(((groups && groups[g]) || ""));
    for (var i = 0; i < cs.length; i++) { if (!(cs[i] in PT_WX)) PT_WX[cs[i]] = g; }
  });
}
function ptWxOf(ch) { return (PT_WX[ch] || "") || "待定"; }
function ptWxColor(ch) { return PT_WX_COLOR[ptWxOf(ch)] || PT_WX_COLOR["待定"]; }
function ptPartBox(name, cls, cnt) {
  return '<span class="' + cls + '" style="--pt-wxc:' + ptWxColor(name) + '">'
    + '<span class="pt-g">' + ptEsc(name) + '</span>'
    + '<span class="pt-w">' + ptEsc(ptWxOf(name)) + '</span>'
    + (cnt == null ? "" : '<i class="pt-cnt">' + ptEsc(cnt) + '</i>')
    + '</span>';
}
function ptSec(title, note) {
  return '<div class="pt-sec"><i></i><span>' + ptEsc(title) + '</span><b></b>'
    + (note ? '<span class="pt-n">' + ptEsc(note) + '</span>' : "") + '</div>';
}
function ptDepth(node) {
  if (typeof node === "string") return 0;
  var kids = (node && node[1]) || [];
  if (!kids.length) return 1;
  return 1 + Math.max.apply(null, kids.map(ptDepth));
}
function ptIsOne(name) { return Array.from(String(name == null ? "" : name)).length === 1; }
function ptWxAttr(name) { return ptIsOne(name) ? ' style="--pt-wxc:' + ptWxColor(name) + '"' : ''; }
function ptWxSpan(name) { return ptIsOne(name) ? '<span class="pt-w">' + ptEsc(ptWxOf(name)) + '</span>' : ''; }
function ptTree(node, isRoot) {
  if (typeof node === "string") {
    return '<div class="pt-node"><span class="pt-chip pt-leaf"' + ptWxAttr(node) + '>'
      + '<span class="pt-g">' + ptEsc(node) + '</span>' + ptWxSpan(node) + '</span></div>';
  }
  var raw = node[0], kids = (node && node[1]) || [];
  var chip = '<span class="pt-chip' + (isRoot ? ' pt-root' : '') + '"'
    + (isRoot ? '' : ptWxAttr(raw)) + '>'
    + '<span class="pt-g">' + ptEsc(raw) + '</span>'
    + (isRoot ? '' : ptWxSpan(raw))
    + '</span>';
  var box = kids.length
    ? '<div class="pt-kids">' + kids.map(function (k) { return ptTree(k, false); }).join("") + '</div>'
    : '';
  return '<div class="pt-node">' + chip + box + '</div>';
}
function ptUniq(arr) {
  var m = new Map();
  (arr || []).forEach(function (x) { m.set(x, (m.get(x) || 0) + 1); });
  return Array.from(m.entries());
}
function ptStruct(meta, s) {
  if (!s || s === "null") return "未知结构";
  return ((meta && meta.cm) || {})[s] || s;
}
function ptRender(pane, meta, rec, cp, ch, wx) {
  var p = rec.p || [], b = rec.b || [], a = rec.a || null, t = rec.t || null;
  var uq = ptUniq(b), h = "";
  h += '<div class="pt-top"><span class="pt-tag">' + ptEsc(ptStruct(meta, rec.s))
    + '</span><span class="pt-code">U+' + ptEsc(cp) + '</span>'
    + (wx ? '<span class="pt-rootwx" style="color:' + wxColor(wx) + '">整字五行 <b>'
        + ptEsc(wx) + '</b></span>' : '')
    + '</div>';
  h += '<div class="pt-box">' + ptSec("一级部件", p.length ? p.length + " 个" : "");
  h += p.length
    ? '<div class="pt-parts">' + p.map(function (x) { return ptPartBox(x, "pt-part", null); }).join("") + '</div>'
    : '<p class="pt-hint">未给出可拆部件，通常为独体字或笔画字，本身即最小单元。</p>';
  h += '</div>';
  h += '<div class="pt-box">' + ptSec("基础部件（去重）",
    b.length ? "共 " + b.length + " 个，去重后 " + uq.length + " 种" : "");
  h += uq.length
    ? '<div class="pt-parts">' + uq.map(function (x) {
        return ptPartBox(x[0], "pt-part pt-base pt-sm", x[1] > 1 ? "×" + x[1] : null);
      }).join("") + '</div>'
    : '<p class="pt-hint">未记录基础部件。</p>';
  h += '</div>';
  h += '<div class="pt-box">' + ptSec("拆解层级", t ? "最深 " + (ptDepth(t) || 1) + " 层" : "");
  h += t ? '<div class="pt-tree">' + ptTree(t, true) + '</div>'
    : '<p class="pt-hint">未记录递归树，可用上方一级部件查看。</p>';
  h += '</div>';
  var same = a && a.length === 1 && a[0].length === p.length
    && a[0].every(function (x, i) { return x === p[i]; });
  if (a && a.length && !same) {
    h += '<div class="pt-box">' + ptSec("字库中的全部拆法", a.length + " 种");
    a.forEach(function (one) {
      h += '<div class="pt-parts">'
        + one.map(function (x) { return ptPartBox(x, "pt-part pt-sm", null); }).join("")
        + '</div>';
    });
    h += '</div>';
  }
  pane.innerHTML = h;
}
function ptMissing(pane, title, hintHtml, wx) {
  pane.innerHTML = (wx ? '<div class="pt-top"><span class="pt-rootwx" style="color:'
      + wxColor(wx) + '">整字五行 <b>' + ptEsc(wx) + '</b></span></div>' : '')
    + '<div class="pt-msg"><div class="pt-t">' + ptEsc(title) + '</div>'
    + '<p class="pt-hint">' + hintHtml + '</p></div>';
}
function ptInit(pane, cp, ch, wx) {
  if (pane.getAttribute("data-pt-ready")) return;
  pane.setAttribute("data-pt-ready", "1");
  cp = String(cp || "").toUpperCase();
  if (!cp) { ptMissing(pane, "暂无部件数据", "本字没有可用的码点，无法定位拆解数据。", wx); return; }
  var pre = cp.slice(0, 2);
  pane.innerHTML = '<p class="empty">正在加载「' + ptEsc(ch) + '」的拆解数据…</p>';
  Promise.all([
    window.__HZM__ ? Promise.resolve(true) : ptScript("data/meta.js"),
    window.__HZW__ ? Promise.resolve(true) : ptScript("data/wuxing.js"),
    (window.__HZD__ && window.__HZD__[pre]) ? Promise.resolve(true) : ptScript("data/" + pre + ".js"),
  ]).then(function (loaded) {
    ptBuildWx(window.__HZW__);
    var meta = window.__HZM__ || {abbr: {}, cm: {}, ps: {}};
    var shard = (window.__HZD__ && window.__HZD__[pre]) || null;
    var rec = shard ? shard[cp] : null;
    if (rec) {
      try { ptRender(pane, meta, rec, cp, ch, wx); }
      catch (e) {
        ptMissing(pane, "拆解数据格式不符合预期",
          "已读到 <code>data/" + ptEsc(pre) + ".js</code> 中 <code>U+" + ptEsc(cp)
          + "</code> 的记录，但字段结构无法渲染，请核对部件、层级字段是否为数组。", wx);
      }
      return;
    }
    if (!loaded[2]) {
      ptMissing(pane, "没有读到部件拆解数据",
        '请在站点 <code>data/</code> 目录下放入拆解数据：<code>data/meta.js</code>、'
        + '<code>data/wuxing.js</code>，以及本字所在分片 <code>data/' + ptEsc(pre) + '.js</code>。', wx);
    } else {
      ptMissing(pane, "该字在拆解数据中未收录",
        '分片 <code>data/' + ptEsc(pre) + '.js</code> 里没有 <code>U+' + ptEsc(cp)
        + '</code>（' + ptEsc(ch) + '）的记录。', wx);
    }
  });
}

/* ---- 渲染单字 ---- */
function renderChar(d, cp) {
  SHEET_MAX_W = d.sheetMaxW || 0;
  var S = d.sections || {};
  var playable = !!(d.strokeCount && typeof HanziWriter !== "undefined");
  app.innerHTML = '<section class="card rise" style="padding:20px">'
    + '<div style="display:flex;gap:24px;align-items:center;flex-wrap:wrap">'
    + '<div class="hwcard" id="hwCard" title="' + (playable ? "点播放钮看笔顺动画" : "") + '">'
    + '<div class="hwstatic serif" id="hwStatic">' + esc(d.word) + '</div>'
    + '<div class="hwanim" id="hwAnim" style="display:none"></div>'
    + '<button type="button" class="hwplay" id="hwPlay" aria-label="播放笔顺动画"'
    + ' style="' + (playable ? "" : "display:none") + '">' + HW_SVG + '</button>'
    + '</div>'
    + '<div style="flex:1;min-width:240px">'
    + '<div style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:10px">'
    + '<span class="chip">拼音 <b>' + esc(d.pinyin || "—") + '</b></span>'
    + '<span class="chip">部首 <b>' + esc(d.radicals || "—") + '</b></span>'
    + '<span class="chip">笔画 <b>' + esc(d.strokes || "—") + '</b></span>'
    + '<span class="chip">五行 <b style="color:' + wxColor(d.wuxing) + '">' + esc(d.wuxing || "—") + '</b></span>'
    + '<span class="chip">统一码 <b>' + esc(d.code || "—") + '</b></span>'
    + '</div>'
    + '<div class="kv"><div class="k">字头</div><div class="v">' + esc(d.word) + '</div></div>'
    + '<div class="kv"><div class="k">异体/古字</div><div class="v">' + esc(d.oldword || "—") + '</div></div>'
    + '<div class="kv"><div class="k">部件</div><div class="v">' + esc((d.components || []).join("・") || "—") + '</div></div>'
    + '</div></div></section>'
    + '<div class="card rise" style="margin-top:18px;padding:14px 16px"><div id="tabs" style="display:flex;flex-wrap:wrap;gap:6px"></div></div>'
    + '<section class="card rise" id="paneWrap" style="margin-top:14px;padding:18px 20px 24px"></section>'
    + '';
  initHeadStroke(cp, d.word, d.strokeCount);
  var tabs = document.getElementById("tabs"), paneWrap = document.getElementById("paneWrap");
  PANES.forEach(function (p, i) {
    var b = document.createElement("button");
    b.className = "tab"; b.textContent = p[0]; b.setAttribute("aria-selected", i === 0 ? "true" : "false");
    b.onclick = function () {
      Array.prototype.forEach.call(tabs.children, function (x) { x.setAttribute("aria-selected", "false"); });
      b.setAttribute("aria-selected", "true");
      Array.prototype.forEach.call(paneWrap.children, function (x) { x.classList.remove("on"); });
      var pane = document.getElementById("pane-" + p[1]);
      pane.classList.add("on");
      loadPaneImages(pane);
      if (p[1] === "parts") ptInit(pane, cp, d.word, d.wuxing);
    };
    tabs.appendChild(b);
    var div = document.createElement("div");
    div.className = "pane" + (i === 0 ? " on" : ""); div.id = "pane-" + p[1];
    div.innerHTML = (p[1] === "parts")
      ? '<p class="empty">点开本栏后，按需加载这个字的部件拆解数据。</p>'
      : (((p[1]==="basic"||p[1]==="detail"||p[1]==="dict")&&isDictText(S[p[1]])) ? renderDictText(S[p[1]], p[1]) : toHtml(S[p[1]], p[2]));
    paneWrap.appendChild(div);
  });
  loadPaneImages(document.querySelector("#paneWrap .pane.on"));
  document.title = d.word + " " + (d.pinyin || "") + " · 汉字字典";
}
function showChar(cp) {
  fetchJson("data/" + cp + ".json").then(function (d) {
    renderChar(d, cp);
  }).catch(function () {
    app.innerHTML = '<div class="card rise" style="padding:24px">'
      + '<p class="empty">没有找到这个字（' + esc(ARG) + '）的数据，请确认 data/ 目录下有对应的 json。</p>'
      + '<p style="margin-top:14px"><a href="detail.html">返回字表</a></p></div>';
  });
}

/* ---- 无参数时显示字表与搜索 ---- */
var IDX = null;
function pyNorm(s) {
  s = (s || "").toLowerCase();
  s = s.replace(/[üǖǘǚǜ]/g, "v");
  return s.normalize("NFD").replace(/[\u0300-\u036f]/g, "");
}
function renderList(q) {
  var list = document.getElementById("ilist"), more = document.getElementById("imore");
  if (!IDX) return;
  var raw = (q || "").trim();
  var q = pyNorm(raw);
  var hit = IDX.chars.filter(function (r) {
    if (!raw) return true;
    return (r.word || "").indexOf(raw) >= 0
      || (r.rad || "").indexOf(raw) >= 0
      || pyNorm(r.py).indexOf(q) >= 0
      || (r.cp || "").toLowerCase().indexOf(q) >= 0;
  });
  document.getElementById("ihint").textContent = "共 " + IDX.count + " 字，当前显示 " + hit.length + " 个";
  var PAGE = 160, shown = 0;
  more.innerHTML = "";
  function strip(n) {
    var buf = [];
    for (var i = shown; i < Math.min(shown + n, hit.length); i++) {
      var r = hit[i];
      buf.push('<a class="idxitem" href="detail.html?char=' + r.cp + '"><span class="c">' + esc(r.word)
        + '</span><span class="p">' + esc(r.py || "—") + '</span></a>');
    }
    list.insertAdjacentHTML("beforeend", buf.join(""));
    shown = Math.min(shown + n, hit.length);
    if (shown >= hit.length) more.innerHTML = "";
  }
  list.innerHTML = "";
  strip(PAGE);
  more.innerHTML = shown < hit.length ? '<button class="stbtn" id="imorebtn">继续显示</button>' : "";
  var btn = document.getElementById("imorebtn");
  if (btn) btn.onclick = function () { strip(PAGE); };
}
function showIndex() {
  app.innerHTML = '<div class="card rise" style="padding:20px">'
    + '<div style="font-size:15px;font-weight:600;margin-bottom:10px">查一个字</div>'
    + '<div style="display:flex;gap:10px;flex-wrap:wrap">'
    + '<input id="iq" class="inp" placeholder="汉字 / 拼音 / 部首，如 予、yu、亅">'
    + '<button id="ib" class="stbtn primary">查询</button></div>'
    + '<div id="ihint" class="empty" style="margin-top:10px">正在载入字表…</div>'
    + '<div id="ilist" class="idxgrid"></div><div id="imore" class="idxmore"></div></div>';
  function go() {
    var v = document.getElementById("iq").value.trim();
    if (!v) { renderList(""); return; }
    if (/^[0-9A-Fa-f]{4,6}$/.test(v)) { location.search = "?char=" + v.toUpperCase(); return; }
    if (v.length === 1) { location.search = "?char=" + toCp(v); return; }
    renderList(v);
  }
  document.getElementById("ib").onclick = go;
  document.getElementById("iq").addEventListener("keydown", function (e) { if (e.key === "Enter") go(); });
  fetchJson("data/index.json").then(function (d) {
    IDX = d; renderList("");
    document.getElementById("iq").addEventListener("input", function () { renderList(this.value); });
  }).catch(function () {
    document.getElementById("ihint").textContent = "暂时读不到字表（data/index.json）。本地打开请先起一个本地服务器，或确认 data 目录存在。";
  });
}

if (ARG) { showChar(toCp(ARG)); } else { showIndex(); }
})();
