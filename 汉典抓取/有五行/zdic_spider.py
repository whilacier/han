#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
汉字字典抓取 + 展示页生成脚本  (zdic_spider.py)

流程：
  1. 读取目录中的 files.txt（Windows `dir` 导出），得到全部汉字 json 文件名
     文件名 = 该字 Unicode 码点的十六进制大写，如 4E88.json → 予
  2. 逐字访问 https://zdic.net/hans/<汉字>，解析八个板块：
        基本解释 / 详细解释 / 國語辭典 / 康熙字典 / 说文解字 /
        字源字形 / 组词 / 成语
  3. 抓到的内容写回 json 的 explanation 与 more 两个字段，其余字段原样保留：
        explanation = 「基本解释」+「详细解释」
        more        = 其余六项
     两者用 "===== 板块名 =====" 作分隔标记，展示页据此切分成八个标签页。
     其中「字源字形」栏只保留「字源演变」一组的图片，其余分组（字形对比、各书体
     字形实例、异体字）不再展示。
  4. 字形图片默认不合并，逐张下载到 <目录>/images/，仍放在原文中的位置；
     展示页引用本地文件（汉典对字形图做了来源校验，直接引用远程地址会被拒）。
     已下载且内容完整的图片直接跳过，不重复请求；清理阶段只保留页面实际引用的图片，
     其余删除，原目录先备份为 <目录>/images.bak/。
     加 --merge-images 可开启旧版的「同组合并成一张网格 SVG」（落到 <目录>/glyphs/）。
  5. 默认多线程并发抓取（--workers，默认 4 线程）；设为 1 可退回单线程顺序抓取。
     多个字同时抓取可成倍缩短总耗时，线程数过大可能被汉典限流，按需下调。
  6. 逐笔回放：笔顺矢量取自 hanzi-writer-data，缓存于 <目录>/strokes_cache/，
     发布时按字落到 <目录>/strokes/<码点>.json，只有点开「字源字形」栏才读取；
     播放库 hanzi-writer.min.js 缺失时自动下载到脚本目录 vendor/。
  7. 默认只生成一个 <目录>/detail.html（全站唯一页面），按 ?char=<码点> 取数据，
     不再为每个字生成一个 html：
        detail.html?char=4E88  →  data/4E88.json + images/*.svg + strokes/4E88.json
     公共的 CSS / JS / 播放库放 <目录>/assets/，全站只存一份；
     加 --no-detail 可改回「每字一个 html」，加 --data-js 另写一份 .js 数据
     （浏览器不允许本地页面读 json，本地双击 file:// 打开时靠它回退）。

常用命令：
  python zdic_spider.py --dir <目录> --render                  # 抓取 + 下载字形图 + 生成 detail.html
  python zdic_spider.py --dir <目录> --workers 8 --render      # 8 线程并发抓取（更快）
  python zdic_spider.py --dir <目录> --workers 1 --render      # 单线程顺序抓取（最温和）
  python zdic_spider.py --dir <目录> --limit 20 --render        # 先小批试跑
  python zdic_spider.py --dir <目录> --char 予 --render         # 只处理某字
  python zdic_spider.py --dir <目录> --only-render --data-js    # 不联网重出页面（含本地直开用的 .js）
  python zdic_spider.py --dir <目录> --no-detail --render       # 改回每字一个 html
  python zdic_spider.py --dir <目录> --force --render           # 忽略已有内容，强制重抓

依赖：pip install requests beautifulsoup4 lxml
"""

import os
import re
import json
import time
import random
import logging
import hashlib
import argparse
import shutil
import threading
import urllib.parse
import concurrent.futures
from pathlib import Path

import requests
from bs4 import BeautifulSoup, NavigableString, Tag

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
logger = logging.getLogger("zdic")

BASE_URL = "https://zdic.net/hans/{char}"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9",
    "Referer": "https://zdic.net/",
}

EXPLANATION_SECTIONS = ["基本解释", "详细解释"]
MORE_SECTIONS = ["國語辭典", "康熙字典", "说文解字", "字源字形", "组词", "成语"]

SEP = "===== {} ====="

# ---- 笔顺（逐笔回放）相关：数据来自 hanzi-writer-data，播放库为 hanzi-writer ----
STROKE_DATA_SOURCES = [
    "https://cdn.jsdelivr.net/npm/hanzi-writer-data@2.0.1/{name}.json",
    "https://unpkg.com/hanzi-writer-data@2.0.1/{name}.json",
    "https://fastly.jsdelivr.net/npm/hanzi-writer-data@2.0.1/{name}.json",
]
HANZI_WRITER_JS_URL = "https://cdn.jsdelivr.net/npm/hanzi-writer@3.7.1/dist/hanzi-writer.min.js"
STROKE_CACHE_DIRNAME = "strokes_cache"
STROKE_JSON_FIELD = "stroke_data"   # 仅在 --strokes-in-json 时写入的 json 新增字段

BLOCK_TAGS = {"div", "p", "ol", "ul", "li", "header", "footer", "section", "article",
              "blockquote", "dl", "tr", "td", "th", "table", "thead", "tbody",
              "h1", "h2", "h3", "h4", "h5", "h6", "br", "pre", "hr"}
SKIP_TAGS = {"svg", "script", "style", "audio", "input", "noscript", "iframe"}

# ---- 图片：字形图等远程资源保留地址（渲染时按远程图片显示）；
#      站内图标、相对路径图片一律丢弃（不显示），避免页面出现打不开的图 ----
IMG_TOKEN = "[[img]]"
INLINE_IMG_TOKEN = "[[imgi]]"   # 句中小字图（原站用它顶替生僻字），随文字行内显示、不参与合并
INLINE_IMG_END = "[[/imgi]]"    # 行内小字图令牌的结束标记：
                                # 令牌后面紧跟着同一行的正文，没有结束标记就分不清
                                # "替代的那个字"到哪里为止，会把整段正文一起吞掉。
INLINE_IMG_MAX_W = 40           # 原站把宽度 ≤40px 的图当作"字"嵌在句中
IMG_HOST_PREFIX = "https://img.zdic.net/"
IMAGES_DIRNAME = "images"       # 字形图本地存放目录（默认，不合并时逐张落盘）
ASSETS_DIRNAME = "assets"       # 公共 CSS/JS/播放库目录（全站共用一份）
GLYPHS_DIRNAME = "glyphs"       # 每栏一张的合并字形图（发布用，替代成百上千张散图）
GLYPH_SRC_DIRNAME = "glyph_src"  # 合并素材缓存（汉典原图，跨字共享，不对外发布）
DATA_DIRNAME = "data"           # 单字数据目录（detail.html 按参数按需读取）
STROKES_DIRNAME = "strokes"     # 笔顺矢量目录（点开「字源字形」栏才加载）
DETAIL_NAME = "detail.html"     # 唯一的数据驱动页面（?char=码点）
INDEX_NAME = "index.json"       # 字表索引，供首页与 detail.html 搜索用
INDEX_PAGE_NAME = "index.html"   # 站点首页（检索入口，与 detail.html 同一套风格）
INDEX_JS_NAME = "index.js"       # 首页脚本（按汉字/部首/部件检索）
# 合并字形图的排布与尺寸（SVG 内部坐标，展示时按容器等比缩放）
SHEET_COLS = 4                  # 带分类小标题时每行几个字形
SHEET_COLS_BANDED = 5           # 分类实例较多时每行几个（格子略小，避免整张图过高）
SHEET_COLS_ROW = 8              # 不带分类小标题时一排最多几个（如字源演变 7 个排一行）
SHEET_CELL = 200                # 单格字形显示边长（整排字形）
SHEET_GAP = 10                  # 格间距
SHEET_CAP = 46                  # 单格下方图注占用的高度
SHEET_BAND = 30                 # 分类小标题占用的高度
SHEET_FONT = 15                 # 图注字号
SHEET_CELL_BANDED = 150         # 带分类小标题时单格边长（更接近原站缩略图大小）
SHEET_BAND_FONT = 16            # 分类小标题字号
SHEET_LINE_H = 17               # 图注行高
SHEET_LABEL_MAX = 24            # 图注最多显示的字数
SHEET_WRAP = 12                 # 图注每行最多几个字（超出换行，最多两行）
SHEET_WRAP_BANDED = 11          # 带分类小标题时的换行字数

# 栏目顺序：中文名 -> 数据键（detail.html 与单字页共用）
SECTION_KEYS = [("基本解释", "basic"), ("详细解释", "detail"), ("國語辭典", "dict"),
                ("康熙字典", "kangxi"), ("说文解字", "shuowen"),
                ("字源字形", "glyph"), ("组词", "words"), ("成语", "idioms")]
KEY_LABELS = {k: l for l, k in SECTION_KEYS}


# ============================================================ 文件名 <-> 汉字
def read_json_filenames(files_txt: Path) -> list:
    """从 dir 导出的 files.txt 中提取 4E00.json 之类的文件名"""
    pat = re.compile(r"([0-9A-Fa-f]{4,5})\.json\b")
    raw = files_txt.read_bytes()
    for enc in ("gbk", "utf-8-sig", "utf-8"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("gbk", errors="ignore")
    names = set()
    for line in text.splitlines():
        m = pat.search(line)
        if m:
            names.add(m.group(1).upper() + ".json")
    return sorted(names)


def char_of(filename: str) -> str:
    """4E88.json -> 予"""
    return chr(int(Path(filename).stem, 16))


def code_of(char: str) -> str:
    return "%04X" % ord(char)


# ============================================================ 页面解析
def _smart_space(s: str) -> str:
    """CJK 与拉丁/数字/注音相邻处补一个空格"""
    s = re.sub(r"([\u3400-\u9fff])([A-Za-z0-9\u3100-\u312f\u31a0-\u31bf])", r"\1 \2", s)
    s = re.sub(r"([A-Za-z0-9\u3100-\u312f])([\u3400-\u9fff])", r"\1 \2", s)
    return s


def _inline_char_of(img):
    """小字图旁边那个"透明后备字"，就是这张图顶替的生僻字"""
    p = img.parent
    if p is None or getattr(p, "name", None) != "span":
        return None
    for sp in p.find_all("span"):
        if "transparent" in (sp.get("style") or ""):
            t = sp.get_text(strip=True)
            if t:
                return t
    return None


def _img_token(img):
    """img 元素 -> (占位标记, 是否句中小字图)

    远程字形图记为 '[[img]]URL::说明'；句中顶替生僻字的小字图记为 '[[imgi]]URL::该字'。
    非远程图片（站内图标、相对路径）返回空标记。
    """
    src = (img.get("src") or img.get("data-src") or "").strip()
    if not src.startswith(IMG_HOST_PREFIX):
        return "", False
    alt = (img.get("alt") or img.get("title") or "").strip()
    alt = re.sub(r"[ \t\u00a0]+", " ", alt)
    inline = False
    try:
        w = img.get("width")
        inline = w is not None and float(w) <= INLINE_IMG_MAX_W
    except (TypeError, ValueError):
        inline = False
    if inline:
        ch = _inline_char_of(img)
        if ch:
            alt = ch
    if inline:
        # 行内令牌必须自带结束标记：它后面紧跟同一行的正文，否则正文会被当成图片说明吞掉
        return INLINE_IMG_TOKEN + src + "::" + alt + INLINE_IMG_END, True
    return IMG_TOKEN + src + "::" + alt, False


def local_image_name(url: str) -> str:
    """远程图片地址 -> 本地文件名（按 URL 路径生成，同一张图跨字共享）"""
    path = urllib.parse.urlparse(url).path.lstrip("/")
    name = path.replace("/", "_")
    if not name.lower().endswith((".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp")):
        name += ".svg"
    return name


def collect_img_urls(json_path: Path) -> list:
    """从 json 的 explanation / more 中取出全部字形图地址"""
    data = json.loads(Path(json_path).read_text(encoding="utf-8"))
    txt = (data.get("explanation") or "") + "\n" + (data.get("more") or "")
    urls = []
    for ln in txt.splitlines():
        for m in _INLINE_TOK_RE.finditer(ln):
            u = m.group(1).strip()
            if u and u not in urls:
                urls.append(u)
        s = ln.strip()
        if not s.startswith(IMG_TOKEN):
            continue
        u = s[len(IMG_TOKEN):].split("::", 1)[0].strip()
        if u and u not in urls:
            urls.append(u)
    return urls


def _fix_svg_prolog(text: str, url: str = "") -> str:
    """把不合法的 XML 声明 version="1" 规范化成 1.0（浏览器按 XML 解析才不报错）"""
    if text and 'version="1"' in text[:200]:
        logger.info(f"修正 SVG 的 XML 声明：{url or ''}")
        return text.replace('version="1"', 'version="1.0"', 1)
    return text


def _fix_svg_bytes(data: bytes, url: str = "") -> bytes:
    """修正汉典部分 SVG 里不合法的 XML 声明。

    个别字形图（如说文解字栏的 Adobe Illustrator 导出件）写成
    ``<?xml version="1" ...?>``，version 不是 "1.0"，浏览器按 XML 解析会直接报错、
    图片加载失败。这里把声明规范化为 1.0，缺失时保持原样。
    """
    if not data:
        return data
    if b"<?xml" not in data[:200]:
        return data
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return data
    fixed = _fix_svg_prolog(text, url)
    return fixed.encode("utf-8") if fixed != text else data


_IMG_LOCK = threading.Lock()          # 保护「查存在 + 落盘」这段临界区
_thread_local = threading.local()     # 每个抓取线程各自持有一个 Session


def thread_session() -> requests.Session:
    """取当前线程专属的 requests.Session（Session 不是线程安全的，不能跨线程共用）"""
    sess = getattr(_thread_local, "session", None)
    if sess is None:
        sess = requests.Session()
        _thread_local.session = sess
    return sess


def _valid_image_file(f: Path) -> bool:
    """本地图片是否已经完整可用：非空，且 svg 里确实含 <svg 根元素。

    用于「已下载就不重复下载」的判断，顺带挡掉上次中断留下的半截文件。
    """
    try:
        if f.stat().st_size <= 0:
            return False
        if f.suffix.lower() == ".svg":
            with open(f, "rb") as fp:
                head = fp.read(4096)
            return b"<svg" in head.lower()
        return True
    except OSError:
        return False


def download_images_for(json_path: Path, img_dir: Path, session: requests.Session,
                        delay=(0.2, 0.5)):
    """把该字的字形图下载到本地目录（请求带汉典来源，可避开防盗链）。

    已下载且内容有效的图片直接跳过：不再发起请求、也不进入延时，重复运行几乎不耗时。
    落盘用「临时文件 + 原子替换」，多线程并发抓取时同一张共享图不会被写坏。

    返回 (本次新下载张数, 复用本地张数)。汉典对字形图做了来源校验，外部页面直接引用
    远程地址会被拒，因此默认下载到本地，由展示页引用本地文件。
    """
    img_dir = Path(img_dir)
    img_dir.mkdir(parents=True, exist_ok=True)
    new = reused = 0
    for u in collect_img_urls(json_path):
        f = img_dir / local_image_name(u)
        with _IMG_LOCK:
            if _valid_image_file(f):
                reused += 1
                continue                      # 已经有了，直接跳过，不请求也不再延时
        try:
            r = session.get(u, headers=HEADERS, timeout=20)
        except requests.RequestException as e:
            logger.warning(f"字形图下载异常 {u}：{e}")
            continue
        if r.status_code == 200 and r.content:
            with _IMG_LOCK:
                if _valid_image_file(f):
                    reused += 1               # 别的线程刚下好同一张
                else:
                    tmp = f.with_name(f.name + ".part")
                    try:
                        tmp.write_bytes(_fix_svg_bytes(r.content, u))
                        os.replace(tmp, f)
                        new += 1
                    except OSError as e:
                        logger.warning(f"字形图写入失败 {f.name}：{e}")
                        continue
            time.sleep(random.uniform(*delay))
        else:
            logger.warning(f"字形图下载失败 {u}：HTTP {r.status_code}")
            time.sleep(random.uniform(*delay))
    return new, reused


def _localize_tokens(text: str, img_dir):
    """把图片标记里的远程地址换成已下载的本地文件（展示页与 images 目录同级）"""
    lines, used = [], 0
    for ln in (text or "").splitlines():
        s = ln.strip()
        if s.startswith(IMG_TOKEN):
            body = s[len(IMG_TOKEN):]
            u, _sep, alt = body.partition("::")
            f = Path(img_dir) / local_image_name(u.strip())
            if f.exists() and f.stat().st_size > 0:
                ln = f"{IMG_TOKEN}images/{f.name}::{alt}"
                used += 1
        if INLINE_IMG_TOKEN in ln:
            def _rep(m):
                nonlocal used
                f2 = Path(img_dir) / local_image_name(m.group(1))
                if f2.exists() and f2.stat().st_size > 0:
                    used += 1
                    return "%simages/%s::" % (INLINE_IMG_TOKEN, f2.name)
                return m.group(0)
            ln = _INLINE_TOK_RE.sub(_rep, ln)
        lines.append(ln)
    return "\n".join(lines), used


def _dedup_img_lines(lines: list) -> list:
    """只合并「相邻的完全相同」图片行。

    不做跨位置去重：同一张图在「字源演变」和「各书体字形实例」里本就各出现一次，
    全局去重会把后一处连图注一起抹掉，导致分类标题写着 N 例、格子里却少几格。
    """
    out = []
    for ln in lines:
        if ln.startswith(IMG_TOKEN) and out and out[-1] == ln:
            continue
        out.append(ln)
    return out


def _lines(node, out: list) -> None:
    """把 DOM 展平成一组行：块级元素各成一行，同一块内的文本合并"""
    buf = []

    def flush():
        if buf:
            s = "".join(buf)
            s = re.sub(r"[ \t\u00a0]+", " ", s)
            s = _smart_space(s).strip()
            if s:
                out.append(s)
            buf.clear()

    for child in node.children:
        if isinstance(child, NavigableString):
            buf.append(str(child))
        elif isinstance(child, Tag):
            if child.name == "img":
                # 图片单独成行，便于渲染成一排远程图片
                tok, inline = _img_token(child)
                if inline:
                    buf.append(tok)          # 句中小字图：并入本行文字
                else:
                    flush()
                    if tok and (not out or out[-1] != tok):
                        out.append(tok)
                continue
            if child.name in SKIP_TAGS:
                continue
            cls = child.get("class") or []
            if "img-tok" in cls:
                # 图片占位标记单独成行，渲染成一排远程图片
                tok = child.get("data-token") or ""
                if tok.startswith(INLINE_IMG_TOKEN):
                    buf.append(tok)          # 句中小字图：并入本行文字
                else:
                    flush()
                    if tok and (not out or out[-1] != tok):
                        out.append(tok)
                continue
            if child.name in BLOCK_TAGS or "zc" in cls:
                flush()
                _lines(child, out)
                flush()
            elif child.find(class_="img-tok"):
                # 容器里嵌着图片：大图单独成行；句中小字图并入本行文字
                inner = child.find(class_="img-tok")
                tok2 = inner.get("data-token") or ""
                if (tok2.startswith(INLINE_IMG_TOKEN) and child.name == "span"
                        and "inline-block" in (child.get("style") or "")):
                    buf.append(tok2)
                else:
                    flush()
                    _lines(child, out)
                    flush()
            else:
                txt = child.get_text()
                if child.name == "button" and txt.strip():
                    buf.append(" " + txt.strip() + " ")
                else:
                    buf.append(txt)
    flush()


def _plain_with_tokens(el) -> str:
    """取纯文本，但保留句中小字图占位标记，规范空白。"""
    if el is None:
        return ""
    buf = []
    for n in el.descendants:
        if getattr(n, "name", None) == "span" and "img-tok" in (n.get("class") or []):
            tok = n.get("data-token") or ""
            if tok not in buf:
                buf.append(tok)
            continue
        if n.name:
            continue
        t = str(n)
        if t:
            buf.append(t)
    txt = "".join(buf)
    txt = re.sub(r"[ \t\u3000]*\n[ \t\u3000]*", " ", txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    # 原站把化学式上下标拆成子节点，取文本会得到 "H 2 O"，还原为 "H2O"
    txt = re.sub(r"(?<=[A-Za-z])\s+(\d)\s+(?=[A-Za-z])", r"\1", txt)
    txt = re.sub(r"(?<=[A-Za-z])\s+(\d)(?![0-9])", r"\1", txt)
    return txt.strip()


def _strip_cjk_space(s: str) -> str:
    """去掉汉字与中文标点之间的多余空格（汉典把目标字单独成 span，取文本会带出空格）"""
    if not s:
        return s
    cjk = r"[\u3400-\u9fff\u3000-\u303f\uff00-\uffef]"
    return re.sub(rf"(?<={cjk})[ \t]+(?={cjk})", "", s)


def _ck_text(el) -> str:
    """取节点文本：保留句中小字图占位，并清掉汉字之间的多余空格"""
    return _strip_cjk_space(_plain_with_tokens(el)) if el is not None else ""


_EN_L, _EN_R = "\u27e6", "\u27e7"   # 行内英文释义定界符 ⟦ ⟧


def _extract_jbjs(sec) -> str:
    """基本解释：读音头 + 有序义项（含『例如』）。"""
    out = []
    ch = sec.select_one(".jbjs-reading__char")
    py = sec.select_one(".jbjs-reading__py")
    zy = sec.select_one(".jbjs-reading__zy")
    if ch:
        out.append("@head\t" + _plain_with_tokens(ch))
    if py or zy:
        out.append("@read\t" + (py.get_text(strip=True) if py else "")
                   + ("\t" + zy.get_text(strip=True) if zy and zy.get_text(strip=True) else ""))
    for li in sec.select(".jbjs-list > li.jbjs-item, ol.jbjs-list > li"):
        d = li.select_one(".jbjs-item__def") or li
        t = _plain_with_tokens(d)
        if t:
            out.append("@sense\t" + t)
        eg = li.select_one(".jbjs-item__eg")
        if eg:
            out.append("@ex\t" + _plain_with_tokens(eg))
    return "\n".join(out)


def _extract_xxjs(sec) -> str:
    """详细解释：读音头 + 按词性分组的有序义项，义项下含书证/例如、行内英文。"""
    out = []
    ch = sec.select_one(".xxjs-reading__char")
    py = sec.select_one(".xxjs-reading__py")
    if ch:
        out.append("@head\t" + _plain_with_tokens(ch))
    if py and py.get_text(strip=True):
        out.append("@read\t" + py.get_text(strip=True))

    reading = sec.select_one(".xxjs-reading") or sec
    pos_sections = reading.select(".xxjs-pos-section")
    groups = pos_sections if pos_sections else [reading]
    for g in groups:
        badge = g.select_one(".xxjs-pos-badge")
        if badge and badge.get_text(strip=True):
            out.append("@pos\t" + badge.get_text(strip=True))
        items = g.select(".xxjs-list > li.xxjs-item")
        if not items and not badge:
            items = g.select("li")
        for li in items:
            d = li.select_one(".xxjs-item__def")
            if d is not None:
                parts = []
                for node in d.children:
                    if getattr(node, "name", None) == "span" and "encs" in (node.get("class") or []):
                        en = node.get_text(strip=True)
                        if en:
                            parts.append(_EN_L + en + _EN_R)
                    elif getattr(node, "name", None) == "span" and "img-tok" in (node.get("class") or []):
                        parts.append(node.get("data-token") or "")
                    elif node.name:
                        parts.append(_plain_with_tokens(node))
                    else:
                        parts.append(str(node))
                t = re.sub(r"\s+", " ", "".join(parts)).strip()
                if t:
                    out.append("@sense\t" + t)
            cit = li.select_one(".xxjs-citation")
            if cit is not None:
                for it in cit.select(".xxjs-citation__item"):
                    q = it.select_one(".xxjs-citation__text")
                    s = it.select_one(".xxjs-citation__source")
                    qt = _plain_with_tokens(q) if q else ""
                    st = _plain_with_tokens(s) if s else ""
                    if qt:
                        out.append("@cit\t" + qt + "\t" + st)
            also = li.select_one(".xxjs-also__text")
            if also:
                at = _plain_with_tokens(also)
                if at:
                    out.append("@also\t" + at)
    return "\n".join(out)


def _extract_guoyu(sec) -> str:
    """國語辭典：读音行 + 按词性分组的义项（含『例如』与书证），供前端还原原站样式"""
    out = []
    group = sec.select_one(".sense-group--guoyu") or sec
    readings = group.select(".gy-reading") or [group]
    for rd in readings:
        head = rd.select_one(".gy-reading__head")
        ch = head.select_one(".gy-reading__char") if head else None
        py = head.select_one(".gy-reading__py") if head else None
        zy = head.select_one(".gy-reading__zy") if head else None
        ct = _ck_text(ch)
        pt = py.get_text(strip=True) if py else ""
        zt = zy.get_text(strip=True) if zy else ""
        if ct or pt or zt:
            out.append("@gyread\t" + ct + "\t" + pt + "\t" + zt)
        for pos in rd.select(".gy-pos"):
            badge = pos.select_one(".gy-pos__badge")
            if badge is not None and badge.get_text(strip=True):
                out.append("@pos\t" + badge.get_text(strip=True))
            for sn in pos.select(".gy-sense"):
                num = sn.select_one(".gy-sense__num")
                if num is not None and num.get_text(strip=True):
                    out.append("@no\t" + _ck_text(num))
                body = sn.select_one(".gy-sense__body") or sn
                d = body.select_one(".gy-sense__def")
                if d is not None:
                    t = _ck_text(d)
                    if t:
                        out.append("@sense\t" + t)
                eg = body.select_one(".gy-sense__eg")
                if eg is not None:
                    egt = eg.select_one(".gy-sense__eg-text")
                    t = _ck_text(egt) if egt is not None else _ck_text(eg)
                    if t:
                        out.append("@ex\t" + t)
                cit = body.select_one(".gy-sense__cit")
                if cit is not None:
                    for it in cit.select(".gy-sense__cit-item"):
                        src = _ck_text(it.select_one(".jbjs-book"))
                        full = _ck_text(it)
                        if src and full.startswith(src):
                            full = full[len(src):]
                        q = full.lstrip("：: \u3000").strip()
                        if q:
                            out.append("@cit\t" + q + "\t" + src)
    return "\n".join(out)


STRUCTURED_EXTRACTORS = {"基本解释": _extract_jbjs, "详细解释": _extract_xxjs,
                         "國語辭典": _extract_guoyu}


def parse_sections(html: str) -> dict:
    """返回 {data-section 值: 正文文本}"""
    soup = BeautifulSoup(html, "lxml")
    result = {}
    for sec in soup.select("section.dict-section"):
        name = (sec.get("data-section") or "").strip()
        if not name:
            continue
        # 去掉页脚"反馈"等无内容链接
        for node in sec.select(".feedback-link, .dict-section__footer, .zc-block__more"):
            node.decompose()
        # 去掉板块自带的大标题，避免正文里重复
        for h in sec.find_all("h2"):
            if h.get("class") and any(c.startswith("dict-section__title") or c == "zc-block__title"
                                      for c in h.get("class")):
                h.decompose()
        # 图片统一转成占位标记：远程字形图保留图片地址，其它图片（站内图标等）标记为空不显示
        for img in sec.find_all("img"):
            tok, inline = _img_token(img)
            if inline:
                # 该图顶替的那个字已经写进 alt，把透明后备字去掉，避免重复显示
                pp = img.parent
                if pp is not None and getattr(pp, "name", None) == "span":
                    for sp0 in pp.find_all("span"):
                        if "transparent" in (sp0.get("style") or ""):
                            sp0.decompose()
                            break
            sp = soup.new_tag("span")
            sp["class"] = "img-tok"
            sp["data-token"] = tok
            img.replace_with(sp)
        # 基本解释 / 详细解释：按原站语义结构提取成轻量文本标记，前端用自有 CSS 还原样式
        if name in STRUCTURED_EXTRACTORS:
            result[name] = STRUCTURED_EXTRACTORS[name](sec)
            continue
        lines = []
        _lines(sec, lines)
        lines = _dedup_img_lines(lines)
        # 压缩连续空行（这里各块已自成行，只做去重）
        result[name] = "\n".join(lines)
    return result


def fetch_char(char: str, session: requests.Session, timeout: int = 30) -> str:
    url = BASE_URL.format(char=urllib.parse.quote(char))
    r = session.get(url, headers=HEADERS, timeout=timeout)
    r.raise_for_status()
    r.encoding = "utf-8"
    return r.text


def build_field(sections: dict, keys: list) -> str:
    parts = []
    for label in keys:
        parts.append(SEP.format(label))
        parts.append(sections.get(label) or "暂无收录")
        parts.append("")
    return "\n".join(parts).strip()


# ============================================================ 笔顺（逐笔回放）
def stroke_cache_file(cache_dir: Path, char: str) -> Path:
    return Path(cache_dir) / (code_of(char) + ".json")


def fetch_strokes_remote(char: str, session: requests.Session, timeout: int = 20):
    """取 hanzi-writer-data 字形数据（多个镜像并发竞速，谁先返回有效数据就用谁）。

    单个 CDN 偶发数秒长尾，顺序重试会把这些长尾全吃进来；并发竞速后，最慢的那个源
    在后台自行结束，不再拖住整体速度。

    返回 dict（有数据）/ {}（所有数据源都明确 404，确认未收录）/ None（网络不通，未知）
    """
    name = urllib.parse.quote(char)

    def try_one(tpl: str):
        s = thread_session()
        try:
            r = s.get(tpl.format(name=name), headers=HEADERS, timeout=timeout)
        except requests.RequestException:
            return "err", None                      # 网络异常：结果未知
        if r.status_code == 404:
            return "404", None                      # 该源明确未收录
        if r.status_code != 200:
            return "bad", None
        try:
            return "ok", r.json()
        except ValueError:
            return "bad", None

    srcs = list(STROKE_DATA_SOURCES)
    ex = concurrent.futures.ThreadPoolExecutor(max_workers=len(srcs))
    states, got = [], None
    try:
        futs = [ex.submit(try_one, t) for t in srcs]
        for fut in concurrent.futures.as_completed(futs):
            try:
                state, d = fut.result()
            except Exception:
                states.append("err")
                continue
            states.append(state)
            if state == "ok" and got is None:
                strokes = (d or {}).get("strokes") or []
                if strokes:
                    got = {"strokes": strokes, "medians": d.get("medians") or []}
                    break                           # 已拿到，剩下的源不再等
    finally:
        try:
            ex.shutdown(wait=False, cancel_futures=True)
        except TypeError:                           # Python < 3.9
            ex.shutdown(wait=False)
    if got:
        return got
    if states and all(st == "404" for st in states):
        return {}                                   # 各源一致 404 才算确认未收录
    return None


def ensure_stroke_data(json_path: Path, cache_dir: Path, session: requests.Session,
                       refresh: bool = False, delay=(0.5, 1.2),
                       into_json: bool = False):
    """按字准备笔顺数据：优先读缓存，其次联网抓取并写缓存。

    缓存文件里写入 {} 表示「该字确认没有矢量笔顺」，避免反复请求。
    返回 {"strokes": [...], "medians": [...]} 或 None。
    """
    char = char_of(json_path.name)
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    cf = stroke_cache_file(cache_dir, char)

    data = None
    if cf.exists() and not refresh:
        try:
            raw = json.loads(cf.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and raw.get("strokes"):
                data = {"strokes": raw["strokes"], "medians": raw.get("medians") or []}
        except Exception:
            data = None
    else:
        logger.info(f"抓取笔顺 {char}")
        try:
            res = fetch_strokes_remote(char, session)
        except Exception as e:
            logger.warning(f"{char} 笔顺抓取异常：{e}")
            res = None
        if res is None:
            logger.warning(f"{char} 笔顺抓取失败（网络未通），本次不写缓存，下次运行会重试")
            data = None
        else:
            data = res or None
            cf.write_text(json.dumps(data or {}, ensure_ascii=False), encoding="utf-8")
        time.sleep(random.uniform(*delay))

    if into_json and data:
        try:
            jd = json.loads(json_path.read_text(encoding="utf-8"))
            if jd.get(STROKE_JSON_FIELD) != data:
                jd[STROKE_JSON_FIELD] = data
                json_path.write_text(json.dumps(jd, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as e:
            logger.warning(f"{char} 笔顺写入 json 失败：{e}")
    return data


def load_stroke_data(char: str, cache_dir=None, json_data: dict = None):
    """渲染时取笔顺数据：缓存目录优先，其次 json 里的 stroke_data 字段"""
    if cache_dir:
        cf = stroke_cache_file(cache_dir, char)
        if cf.exists():
            try:
                raw = json.loads(cf.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and raw.get("strokes"):
                    return {"strokes": raw["strokes"], "medians": raw.get("medians") or []}
            except Exception:
                pass
    if json_data:
        sd = json_data.get(STROKE_JSON_FIELD)
        if isinstance(sd, dict) and sd.get("strokes"):
            return {"strokes": sd["strokes"], "medians": sd.get("medians") or []}
    return None


def ensure_vendor_js(vendor_path: Path, session: requests.Session) -> Path:
    """确保本地有 hanzi-writer 播放库，供展示页离线内嵌"""
    vendor_path = Path(vendor_path)
    if vendor_path.exists() and vendor_path.stat().st_size > 10000:
        return vendor_path
    vendor_path.parent.mkdir(parents=True, exist_ok=True)
    logger.info("下载笔顺播放库 hanzi-writer.min.js")
    r = session.get(HANZI_WRITER_JS_URL, headers=HEADERS, timeout=60)
    r.raise_for_status()
    vendor_path.write_text(r.text, encoding="utf-8")
    return vendor_path


# ============================================================ 单字处理
def process(json_path: Path, session: requests.Session,
            force: bool = False, delay=(1.5, 3.0)) -> str:
    char = char_of(json_path.name)
    data = json.loads(json_path.read_text(encoding="utf-8"))
    if not force and "===== 基本解释 =====" in (data.get("explanation") or "") \
            and "[图]" not in (data.get("explanation") or "") + (data.get("more") or ""):
        # 旧格式把图片存成“[图] 说明”，无法还原图片地址，自动重抓一次换成远程图片
        logger.info(f"{char}  已抓取过，跳过")
        return "skip"

    url = BASE_URL.format(char=urllib.parse.quote(char))
    logger.info(f"抓取 {char}  <-  {url}")
    html = fetch_char(char, session)
    sections = parse_sections(html)
    if not any(sections.get(k) for k in EXPLANATION_SECTIONS + MORE_SECTIONS):
        logger.warning(f"{char}  未解析到任何板块内容")
        return "fail"

    sections.pop("音韵方言", None)                       # 不再收录「音韵方言」栏
    if sections.get("字源字形"):                          # 字源字形栏只留「字源演变」一组
        sections["字源字形"] = filter_glyph_section(sections["字源字形"])

    data["explanation"] = build_field(sections, EXPLANATION_SECTIONS)
    data["more"] = build_field(sections, MORE_SECTIONS)
    json_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info(f"{char}  已写入 explanation({len(data['explanation'])} 字) / more({len(data['more'])} 字)")
    time.sleep(random.uniform(*delay))
    return "ok"


# ============================================================ 展示页
def split_field(text: str) -> dict:
    """把 '===== X =====' 分隔的文本拆成 {X: 正文}"""
    blocks, cur, buf = {}, None, []
    for ln in (text or "").splitlines():
        m = re.match(r"^=====\s*(.+?)\s*=====$", ln.strip())
        if m:
            if cur is not None:
                blocks[cur] = "\n".join(buf).strip()
            cur, buf = m.group(1), []
        elif cur is not None:
            buf.append(ln)
    if cur is not None:
        blocks[cur] = "\n".join(buf).strip()
    return blocks


COMMON_CSS = r"""
:root{--ink:#221e1b;--ink-2:#4a433c;--ink-3:#7c7268;--paper:#f8f4ea;--paper-2:#fffdf7;
--line:#e3dac9;--brand:#1d4e5f;--seal:#b4342a;--gold:#a98643}
*{box-sizing:border-box}
body{margin:0;color:var(--ink);font-family:'PingFang SC','HarmonyOS Sans SC','Microsoft YaHei',sans-serif;
background-color:var(--paper);
background-image:radial-gradient(circle at 12% 18%,rgba(29,78,95,.05),transparent 42%),
radial-gradient(circle at 88% 8%,rgba(180,52,42,.05),transparent 38%),
repeating-linear-gradient(90deg,rgba(160,140,110,.055) 0 1px,transparent 1px 7px),
repeating-linear-gradient(0deg,rgba(160,140,110,.045) 0 1px,transparent 1px 7px);
background-attachment:fixed}
.serif{font-family:'Songti SC','STSong','SimSun','Noto Serif CJK SC',serif}
.wrap{max-width:1080px;margin:0 auto;padding:0 16px}
.card{background:var(--paper-2);border:1px solid var(--line);border-radius:6px;
box-shadow:0 1px 2px rgba(60,45,25,.05),0 8px 24px -18px rgba(60,45,25,.28)}
.chip{display:inline-flex;align-items:center;gap:4px;border:1px solid var(--line);background:#fff;
border-radius:999px;padding:3px 10px;font-size:12px;color:var(--ink-2)}
.chip b{color:var(--ink);font-weight:600}
.kv{display:flex;gap:8px;padding:7px 0;border-bottom:1px dashed var(--line);font-size:15px;line-height:1.65}
.kv:last-child{border-bottom:0}
.kv .k{flex:0 0 88px;color:var(--ink-3);font-size:13px;padding-top:2px}
.kv .v{flex:1;min-width:0;word-break:break-word}
.tab{position:relative;border:1px solid transparent;border-radius:4px;padding:8px 12px;font-size:14px;
color:var(--ink-2);background:transparent;cursor:pointer;white-space:nowrap;transition:all .18s}
.tab:hover{background:#efe8da;color:var(--ink)}
.tab[aria-selected="true"]{background:var(--brand);border-color:var(--brand);color:#fff;
box-shadow:0 2px 10px -4px rgba(29,78,95,.6)}
.word{display:inline-block;border:1px solid var(--line);border-radius:3px;background:#fff;
padding:2px 8px;font-size:14px;color:var(--ink-2);margin:0 4px 6px 0}
.line{margin:0 0 .85em;font-size:15px;line-height:1.9;color:var(--ink-2);word-break:break-word}
.line.num{color:var(--ink);font-weight:500}
.line.head{color:var(--brand);font-weight:600}
.line.label{color:var(--ink-3);font-size:12.5px;letter-spacing:.06em;margin-bottom:.4em;font-weight:600}
.empty{color:var(--ink-3);font-size:14px}
.seal{display:inline-flex;align-items:center;justify-content:center;background:var(--seal);color:#fff;
border-radius:4px;font-family:'Songti SC','STSong','SimSun',serif;letter-spacing:.1em}
a{color:var(--brand);text-decoration:none}
a:hover{color:var(--seal)}
.pane{display:none}
.pane.on{display:block}
.stcard{display:flex;gap:20px;align-items:center;flex-wrap:wrap;border:1px solid var(--line);
border-radius:6px;background:#fff;padding:16px;margin-bottom:18px}
.stcard-none{gap:16px}
.stcanvas{width:230px;height:230px;flex:0 0 auto;border:1px solid var(--line);border-radius:4px;
background-color:#fffdf7;
background-image:linear-gradient(to right,transparent calc(50% - 1px),rgba(180,160,130,.35) 50%,transparent calc(50% + 1px)),
linear-gradient(to bottom,transparent calc(50% - 1px),rgba(180,160,130,.35) 50%,transparent calc(50% + 1px)),
linear-gradient(45deg,transparent calc(50% - 1px),rgba(180,160,130,.2) 50%,transparent calc(50% + 1px)),
linear-gradient(-45deg,transparent calc(50% - 1px),rgba(180,160,130,.2) 50%,transparent calc(50% + 1px))}
.stside{flex:1;min-width:190px}
.stcount{font-size:14px;color:var(--ink-2);margin-bottom:10px}
.stcount b{font-size:20px;color:var(--brand);margin:0 2px}
.stbtns{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px}
.stbtn{border:1px solid var(--line);background:#fff;border-radius:4px;padding:7px 14px;font-size:14px;
color:var(--ink-2);cursor:pointer;transition:all .18s}
.stbtn:hover{border-color:var(--brand);color:var(--brand)}
.stbtn.primary{background:var(--brand);border-color:var(--brand);color:#fff}
.stbtn.primary:hover{background:var(--seal);border-color:var(--seal);color:#fff}
.sttip{font-size:12.5px;color:var(--ink-2);line-height:1.75}
.stglyph{font-size:58px;line-height:1;color:var(--ink-3);flex:0 0 auto}
/* ---- 顶部字头卡：米白圆角方块 + 左上播放圆钮，播放时切换为逐笔动画 ---- */
.hwcard{position:relative;flex:0 0 auto;width:132px;height:132px;border:1px solid var(--line);
border-radius:10px;background:#fbf7ee;overflow:hidden;
box-shadow:inset 0 0 0 1px rgba(255,255,255,.6),0 2px 10px -8px rgba(60,45,25,.5)}
.hwstatic{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;
font-size:104px;line-height:1;font-weight:700;color:#16110d;padding-bottom:4px}
.hwanim{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;background:#fbf7ee}
.hwanim svg{display:block}
.hwplay{position:absolute;top:8px;left:8px;z-index:2;width:38px;height:38px;border:0;
border-radius:50%;padding:0;cursor:pointer;color:#fff;background:rgba(178,150,128,.78);
display:flex;align-items:center;justify-content:center;
box-shadow:0 1px 4px rgba(80,60,35,.35);transition:background .18s,transform .1s}
.hwplay:hover{background:rgba(150,120,96,.92)}
.hwplay:active{transform:scale(.94)}
.hwplay svg{display:block;margin-left:2px}
.hwplay.is-playing{background:rgba(29,78,95,.82)}
.hwplay.is-playing svg{margin-left:0}
.hwplay:disabled{cursor:default}
.hwplay .hwspin{margin-left:0;animation:hwrot 1s linear infinite}
@keyframes hwrot{to{transform:rotate(360deg)}}
.imgrow{display:flex;flex-wrap:wrap;gap:10px;margin:4px 0 14px}
.glyphfig{margin:0;flex:0 0 auto;text-align:center;border:1px solid var(--line);border-radius:4px;
background:#fff;padding:6px 8px 4px}
.glyphimg{display:block;width:74px;height:74px;object-fit:contain;background:#fffdf7}
.glyphimg:not([src]){background-image:repeating-linear-gradient(45deg,#fbf8f0 0 6px,#f3ecdc 6px 12px)}
.ichar{display:inline-block;height:1.15em;width:auto;vertical-align:-.2em;margin:0 1px;
background:#fffdf7}
.ichar:not([src]){background-image:repeating-linear-gradient(45deg,#fbf8f0 0 4px,#f3ecdc 4px 8px)}
.imgcap{margin:4px auto 0;font-size:11px;color:var(--ink-3);max-width:92px;line-height:1.35;
word-break:break-all}
@keyframes fadeUp{from{opacity:.94;transform:translateY(6px)}to{opacity:1;transform:none}}
.rise{animation:fadeUp .5s cubic-bezier(.2,.8,.2,1) both}
@media (prefers-reduced-motion:reduce){.rise{animation:none}}
.sheetfig{flex:1 1 100%;margin:0 0 16px;text-align:center;border:1px solid var(--line);border-radius:4px;
background:#fff;padding:10px 12px}
.sheetimg{display:block;margin:0 auto;max-width:100%;height:auto;background:#fffdf7}
.inp{flex:1 1 220px;min-width:180px;border:1px solid var(--line);border-radius:4px;padding:9px 12px;
font-size:14px;color:var(--ink);background:#fff;font-family:inherit}
.inp:focus{outline:none;border-color:var(--brand)}
.idxgrid{display:flex;flex-wrap:wrap;gap:8px;margin-top:12px}
.idxitem{display:inline-flex;flex-direction:column;align-items:center;border:1px solid var(--line);
border-radius:4px;background:#fff;padding:6px 10px;min-width:58px;text-decoration:none}
.idxitem:hover{border-color:var(--brand);background:#f7f3ea;color:var(--brand)}
.idxitem .c{font-family:'Songti SC','STSong','SimSun',serif;font-size:22px;line-height:1.1;color:var(--ink)}
.idxitem .p{font-size:11px;color:var(--ink-3);margin-top:3px}
.idxmore{margin-top:12px;text-align:center}
/* ===== 基本解释 / 详细解释：还原原站排版 ===== */
.dx-read{margin:2px 0 14px;display:flex;align-items:baseline;gap:10px;flex-wrap:wrap}
.dx-read .ch{font-family:'Songti SC','STSong','SimSun','Noto Serif CJK SC',serif;font-size:30px;
font-weight:700;color:var(--ink);line-height:1.1}
.dx-read .ch .sym{color:var(--ink-3);font-size:18px;margin-right:4px;font-weight:400}
.dx-read .py{color:var(--gold);font-size:21px;font-weight:600;letter-spacing:.02em}
.dx-read .zy{color:var(--ink-3);font-size:14px}
.dx-pos{display:inline-flex;align-items:center;justify-content:center;background:#7a5b35;color:#fff;
font-size:14px;border-radius:4px;padding:1px 8px;margin:16px 0 4px;font-weight:600}
.dx-list{list-style:none;margin:0;padding:0;counter-reset:dxn}
.dx-item{padding:2px 0 4px}
.dx-def{position:relative;padding-left:42px;min-height:24px;font-size:16px;line-height:1.85;color:var(--ink)}
.dx-def::before{counter-increment:dxn;content:"(" counter(dxn) ")";position:absolute;left:0;top:0;
color:var(--seal);font-weight:700;font-size:16px}
.dx-en{color:#2e8b57;font-weight:600;margin-left:6px;font-family:'Times New Roman',Georgia,serif}
.dx-cit{list-style:none;margin:6px 0 2px;padding:0 0 0 42px}
.dx-cit li{padding:9px 0;border-bottom:1px dashed var(--line);font-size:15px;line-height:1.8;color:var(--ink-2)}
.dx-cit li:last-child{border-bottom:0}
.dx-cit .txt{color:var(--ink)}
.dx-cit .dash{color:var(--ink-3);margin:0 8px}
.dx-cit .src{color:var(--ink-3)}
.dx-tag{display:inline-block;background:#9a8a6f;color:#fff;border-radius:999px;padding:1px 11px;
font-size:12.5px;vertical-align:2px}
.dx-tagwrap{padding-left:42px;margin:6px 0 2px}
.dx-eg{color:var(--ink-2);font-size:15px;line-height:1.85}
.dx-eg .eglab{color:var(--ink-3);margin-right:6px}
.dx-also{color:var(--ink-2);font-size:14.5px;line-height:1.85}
.dx-def img.ichar,.dx-cit img.ichar,.dx-also img.ichar,.dx-eg img.ichar{height:1em;width:auto;
vertical-align:-.12em;margin:0 1px}
/* ===== 國語辭典：还原原站排版（词性徽章 + 义项序号 + 例如 + 书证） ===== */
.dx-list--gy .dx-def::before{counter-increment:dxn;content:attr(data-no)}
.dx-citwrap{margin:8px 0 4px;padding-left:42px}
.dx-citwrap>.dx-tag{display:inline-block;margin-bottom:2px}
.dx-cit--gy{margin:4px 0 0;padding:0}
.dx-cit--gy li{padding:8px 0;font-size:15px;line-height:1.85;color:var(--ink-2)}
.dx-cit--gy .src{color:var(--ink-3)}
.dx-cit--gy .dash{color:var(--ink-3);margin:0 2px}
.dx-cit--gy .txt{color:var(--ink)}
/* ===== 部件拆分栏（数据由使用方放入 data/meta.js、data/wuxing.js、data/<码点前两位>.js） ===== */
.pt-top{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:14px}
.pt-tag{border:1px solid var(--seal);color:var(--seal);background:rgba(180,52,42,.06);
border-radius:999px;padding:3px 12px;font-size:13px}
.pt-code{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:12.5px;color:var(--ink-3);
background:#fff;border:1px solid var(--line);border-radius:999px;padding:3px 10px}
.pt-box{border:1px solid var(--line);border-radius:6px;background:#fff;padding:14px 16px;margin-bottom:14px}
.pt-box:last-child{margin-bottom:0}
.pt-sec{display:flex;align-items:center;gap:9px;margin:0 0 12px;font-size:13px;font-weight:600;
letter-spacing:.14em;color:var(--ink-3)}
.pt-sec i{width:6px;height:6px;background:var(--seal);transform:rotate(45deg);flex:0 0 auto}
.pt-sec b{flex:1;height:1px;background:var(--line);font-weight:400}
.pt-n{letter-spacing:0;font-size:12px;color:var(--ink-3);font-weight:400}
.pt-parts{display:flex;flex-wrap:wrap;gap:10px}
.pt-parts+.pt-parts{margin-top:10px}
.pt-part{position:relative;width:64px;height:70px;border:1px solid var(--line);border-radius:5px;
background:var(--paper-2);display:flex;flex-direction:column;align-items:center;justify-content:center;
gap:3px;font-family:'Songti SC','STSong','SimSun',serif;box-shadow:0 6px 14px -14px rgba(60,45,25,.6)}
.pt-part .pt-g{font-size:26px;line-height:1}
.pt-part .pt-w{font-size:11px;line-height:1;font-family:'PingFang SC','Microsoft YaHei',sans-serif;
font-weight:600;letter-spacing:.06em;color:var(--pt-wxc,var(--ink-3))}
.pt-part::after{content:"";position:absolute;left:-1px;right:-1px;bottom:-1px;height:3px;
background:var(--pt-wxc,var(--ink-3));border-radius:0 0 5px 5px}
.pt-part.pt-base{background:#f2f8f4;border-color:#cadbd0}
.pt-part.pt-sm{width:54px;height:60px}
.pt-part.pt-sm .pt-g{font-size:21px}
.pt-part.pt-sm .pt-w{font-size:10px}
.pt-part .pt-cnt{position:absolute;right:-6px;top:-6px;background:var(--seal);color:#fff;font-size:10px;
font-style:normal;border-radius:999px;padding:1px 6px;line-height:1.35}
.pt-tree{font-size:15px}
.pt-node{position:relative}
.pt-node>.pt-chip{display:inline-flex;flex-direction:column;align-items:center;justify-content:center;
gap:2px;min-width:42px;min-height:44px;padding:4px 12px 5px;border:1px solid var(--line);border-radius:5px;
background:#fff;font-family:'Songti SC','STSong','SimSun',serif}
.pt-node>.pt-chip .pt-g{font-size:20px;line-height:1.1}
.pt-node>.pt-chip .pt-w{font-size:10px;line-height:1;font-family:'PingFang SC','Microsoft YaHei',sans-serif;
letter-spacing:.06em;color:var(--pt-wxc,var(--ink-3))}
.pt-chip.pt-root{flex-direction:row;background:var(--brand);color:#fff;border-color:var(--brand);
min-width:0;height:46px;padding:0 13px;font-size:23px;font-weight:700}
.pt-chip.pt-leaf{background:#f2f8f4;border-color:#cadbd0;color:#3b6a57}
.pt-kids{margin:8px 0 2px 18px;padding-left:24px;border-left:1px dashed var(--line);
display:flex;flex-direction:column;gap:8px}
.pt-kids>.pt-node::before{content:"";position:absolute;left:-24px;top:22px;width:18px;height:1px;background:var(--line)}
.pt-hint{margin:0;font-size:13px;color:var(--ink-3);line-height:1.75}
.pt-msg{border:1px dashed var(--line);border-radius:6px;background:#fff;padding:18px 20px}
.pt-msg .pt-t{font-weight:600;color:var(--ink);font-size:14px;margin-bottom:6px}
.pt-msg code{font-family:ui-monospace,Menlo,Consolas,monospace;background:var(--paper-2);
border:1px solid var(--line);border-radius:4px;padding:1px 6px;color:var(--ink-2);font-size:12.5px}
@media (max-width:640px){
  .pt-part{width:56px;height:62px}
  .pt-part .pt-g{font-size:23px}
  .pt-kids{margin-left:12px;padding-left:16px}
}
"""

HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>__CHAR__ __PINYIN__ · 汉字字典</title>
__CSS_REF__
</head>
<body>
<header style="border-bottom:1px solid var(--line);background:rgba(248,244,234,.9);backdrop-filter:blur(8px)">
  <div class="wrap" style="display:flex;align-items:center;gap:12px;padding:12px 16px">
    <span class="seal" style="width:34px;height:34px;font-size:17px;font-weight:700">典</span>
    <div style="line-height:1">
      <div class="serif" style="font-size:19px;font-weight:700;letter-spacing:.08em">字典</div>
      <div style="font-size:12px;color:var(--ink-3);margin-top:3px">汉字详解 · 单字页</div>
    </div>
  </div>
</header>

<main class="wrap" style="padding:20px 16px 40px">
  <section class="card rise" style="padding:20px">
    <div style="display:flex;gap:24px;align-items:flex-start;flex-wrap:wrap">
      <div class="serif" style="font-size:64px;line-height:1;font-weight:700;color:var(--brand)">__CHAR__</div>
      <div style="flex:1;min-width:240px">
        <div style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:10px">
          <span class="chip">拼音 <b>__PINYIN__</b></span>
          <span class="chip">部首 <b>__RADICALS__</b></span>
          <span class="chip">笔画 <b>__STROKES__</b></span>
          <span class="chip">统一码 <b>__CODE__</b></span>
        </div>
        <div class="kv"><div class="k">字头</div><div class="v">__WORD__</div></div>
        <div class="kv"><div class="k">异体/古字</div><div class="v">__OLDWORD__</div></div>
        <div class="kv"><div class="k">部件</div><div class="v">__COMPONENTS__</div></div>
      </div>
    </div>
  </section>

  <div class="card rise" style="margin-top:18px;padding:14px 16px">
    <div id="tabs" style="display:flex;flex-wrap:wrap;gap:6px"></div>
  </div>

  <section class="card rise" id="paneWrap" style="margin-top:14px;padding:18px 20px 24px"></section>

  <p style="margin-top:16px;font-size:12px;color:var(--ink-3);line-height:1.8">
    释义、国语辞典、康熙字典、说文解字、字源字形、组词与成语抓取自
    <a href="https://zdic.net/hans/__CHAR__" target="_blank" rel="noopener">汉典 zdic.net</a>；
    __IMGNOTE__仅供学习研究使用。
  </p>
</main>

__JS_REF__
</body>
</html>
"""

# ============================================================ 首页：index.html + assets/index.js
INDEX_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=yes" />
    <title>无镜道易学 汉字检索 · 首页</title>
    <style>
        :root {
            --ink: #221e1b;
            --ink-2: #4a433c;
            --ink-3: #7c7268;
            --paper: #f8f4ea;
            --paper-2: #fffdf7;
            --line: #e3dac9;
            --brand: #1d4e5f;
            --seal: #b4342a;
            --gold: #a98643;
            --serif: 'Songti SC', 'STSong', 'SimSun', 'Noto Serif CJK SC', serif;
        }
        * {
            box-sizing: border-box;
            margin: 0;
            padding: 0;
        }
        body {
            font-family: 'PingFang SC', 'HarmonyOS Sans SC', 'Microsoft YaHei', sans-serif;
            color: var(--ink);
            background-color: var(--paper);
            background-image:
                radial-gradient(circle at 12% 18%, rgba(29, 78, 95, .05), transparent 42%),
                radial-gradient(circle at 88% 8%, rgba(180, 52, 42, .05), transparent 38%),
                repeating-linear-gradient(90deg, rgba(160, 140, 110, .055) 0 1px, transparent 1px 7px),
                repeating-linear-gradient(0deg, rgba(160, 140, 110, .045) 0 1px, transparent 1px 7px);
            background-attachment: fixed;
            display: flex;
            justify-content: center;
            align-items: flex-start;
            min-height: 100vh;
            padding: 20px;
        }
        .container {
            max-width: 900px;
            width: 100%;
            background: var(--paper-2);
            border: 1px solid var(--line);
            border-radius: 8px;
            padding: 40px 36px;
            box-shadow: 0 1px 2px rgba(60, 45, 25, .05), 0 8px 24px -18px rgba(60, 45, 25, .28);
            margin: 20px 0;
            position: relative;
            transition: padding 0.2s, border-radius 0.2s;
        }
        /* 顶部标题行 */
        .header-row {
            display: flex;
            justify-content: space-between;
            align-items: center;
            width: 100%;
            margin-bottom: 4px;
        }
        .header-row h1 {
            font-family: var(--serif);
            font-size: 30px;
            font-weight: 700;
            color: var(--ink);
            letter-spacing: 1px;
            margin: 0;
        }
        .header-row .site-link {
            font-size: 14px;
            font-weight: 400;
            color: var(--brand);
            text-decoration: none;
            padding: 5px 14px;
            border-radius: 999px;
            background: #fff;
            border: 1px solid var(--line);
            transition: 0.18s;
            white-space: nowrap;
        }
        .header-row .site-link:hover {
            background: var(--brand);
            border-color: var(--brand);
            color: #fff;
        }
        .sub {
            color: var(--ink-3);
            font-size: 15px;
            margin-bottom: 28px;
        }

        /* 模式切换 */
        .mode-tabs {
            display: flex;
            gap: 4px;
            background: #f1ebdd;
            border: 1px solid var(--line);
            padding: 4px;
            border-radius: 6px;
            margin-bottom: 24px;
            width: fit-content;
            flex-wrap: wrap;
        }
        .mode-tab {
            padding: 9px 22px;
            border: 1px solid transparent;
            border-radius: 4px;
            background: transparent;
            font-size: 15px;
            font-weight: 500;
            cursor: pointer;
            color: var(--ink-2);
            transition: 0.18s;
            white-space: nowrap;
            font-family: inherit;
        }
        .mode-tab.active {
            background: var(--brand);
            border-color: var(--brand);
            color: #fff;
            box-shadow: 0 2px 10px -4px rgba(29, 78, 95, .6);
        }
        .mode-tab:hover:not(.active) {
            color: var(--ink);
            background: #e9e1d0;
        }

        /* 搜索框 */
        .search-area {
            margin-bottom: 20px;
        }
        .search-box {
            display: flex;
            gap: 10px;
            background: #fff;
            border-radius: 6px;
            padding: 6px;
            border: 2px solid var(--line);
            transition: 0.18s;
        }
        .search-box:focus-within {
            border-color: var(--brand);
            box-shadow: 0 0 0 3px rgba(29, 78, 95, .12);
        }
        .search-box input {
            flex: 1;
            padding: 13px 20px;
            border: none;
            background: transparent;
            font-size: 17px;
            outline: none;
            font-weight: 500;
            color: var(--ink);
            min-width: 0;
            font-family: inherit;
        }
        .search-box input::placeholder {
            color: var(--ink-3);
            font-weight: 400;
        }
        .search-box button {
            padding: 13px 28px;
            background: var(--brand);
            color: white;
            border: none;
            border-radius: 4px;
            font-size: 16px;
            font-weight: 600;
            cursor: pointer;
            transition: 0.15s;
            white-space: nowrap;
            flex-shrink: 0;
            font-family: inherit;
        }
        .search-box button:hover {
            background: var(--seal);
            transform: scale(0.97);
        }
        .search-box button:active {
            transform: scale(0.94);
        }
        .hint {
            margin-top: 8px;
            font-size: 13px;
            color: var(--ink-3);
        }
        .hint span {
            background: #f1ebdd;
            padding: 4px 12px;
            border-radius: 999px;
            color: var(--ink-2);
        }

        /* 部件/部首列表 */
        .list-section {
            margin-top: 16px;
            border-top: 1px solid var(--line);
            padding-top: 20px;
        }
        .list-section h3 {
            font-size: 16px;
            color: var(--ink);
            margin-bottom: 12px;
            letter-spacing: 0.4px;
        }
        .item-grid {
            display: flex;
            flex-wrap: wrap;
            gap: 8px;
        }
        .item-chip {
            background: #fff;
            border: 1px solid var(--line);
            border-radius: 4px;
            padding: 7px 14px;
            font-size: 15px;
            font-weight: 500;
            color: var(--ink);
            cursor: pointer;
            transition: 0.16s;
            display: inline-flex;
            align-items: center;
            gap: 8px;
            font-family: inherit;
        }
        .item-chip:hover {
            background: #f7f3ea;
            border-color: var(--brand);
            color: var(--brand);
            transform: translateY(-2px);
            box-shadow: 0 8px 20px -14px rgba(60, 45, 25, .7);
        }
        .item-chip .count-badge {
            background: #f1ebdd;
            color: var(--ink-2);
            font-size: 11px;
            padding: 1px 9px;
            border-radius: 999px;
        }
        .item-chip:hover .count-badge {
            background: #e6dcc9;
            color: var(--ink-2);
        }

        /* 查询结果 */
        .result-area {
            margin-top: 24px;
            border-top: 1px solid var(--line);
            padding-top: 20px;
        }
        .result-stats {
            font-size: 15px;
            color: var(--ink-2);
            margin-bottom: 16px;
        }
        .result-grid {
            display: grid;
            grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
            gap: 14px;
        }
        .result-card {
            background: #fff;
            border: 1px solid var(--line);
            border-radius: 5px;
            padding: 16px 14px;
            cursor: pointer;
            transition: 0.16s;
            text-align: center;
        }
        .result-card:hover {
            background: #f7f3ea;
            border-color: var(--brand);
            transform: translateY(-2px);
            box-shadow: 0 8px 20px -14px rgba(60, 45, 25, .7);
        }
        .result-card .char {
            font-family: var(--serif);
            font-size: 36px;
            font-weight: 600;
            line-height: 1.2;
            color: var(--ink);
        }
        .result-card .pinyin {
            color: var(--gold);
            font-size: 14px;
            margin-top: 2px;
        }
        .result-card .info {
            color: var(--ink-3);
            font-size: 13px;
            margin-top: 4px;
        }
        .empty-message {
            text-align: center;
            padding: 30px 0;
            color: var(--ink-3);
            font-size: 15px;
        }
        .loading-spinner {
            text-align: center;
            padding: 20px 0;
            color: var(--ink-3);
        }
        .loading-spinner::after {
            content: "⏳";
            display: inline-block;
            animation: spin 1s linear infinite;
        }
        @keyframes spin {
            to {
                transform: rotate(360deg);
            }
        }

        /* 返回顶部按钮 */
        #backToTop {
            position: fixed;
            bottom: 32px;
            right: 32px;
            width: 48px;
            height: 48px;
            border-radius: 6px;
            background: var(--brand);
            color: white;
            border: 1px solid var(--brand);
            cursor: pointer;
            box-shadow: 0 4px 16px -8px rgba(29, 78, 95, .7);
            transition: all 0.25s ease;
            opacity: 0;
            visibility: hidden;
            transform: translateY(16px);
            display: flex;
            align-items: center;
            justify-content: center;
            z-index: 999;
        }
        #backToTop.show {
            opacity: 1;
            visibility: visible;
            transform: translateY(0);
        }
        #backToTop:hover {
            background: var(--seal);
            border-color: var(--seal);
            transform: translateY(-3px) scale(1.04);
            box-shadow: 0 8px 28px -12px rgba(180, 52, 42, .6);
        }
        #backToTop:active {
            transform: scale(0.92);
        }
        #backToTop svg {
            width: 24px;
            height: 24px;
            fill: none;
            stroke: white;
            stroke-width: 2.5;
            stroke-linecap: round;
            stroke-linejoin: round;
        }

        /* 底部页脚 */
        .footer {
            margin-top: 40px;
            padding-top: 20px;
            border-top: 1px solid var(--line);
            text-align: center;
            color: var(--ink-3);
            font-size: 13px;
            letter-spacing: 1px;
        }

        /* ============================================================ */
        /* 移动端适配 - 全面占满屏幕 + 紧凑结果卡片 */
        @media (max-width: 600px) {
            body {
                padding: 0;
                background-color: var(--paper);
            }
            .container {
                padding: 16px 12px 24px;
                margin: 0;
                border-radius: 0;
                border-left: 0;
                border-right: 0;
                box-shadow: none;
                max-width: 100%;
                min-height: 100vh;
            }

            .header-row h1 {
                font-size: 24px;
            }
            .header-row .site-link {
                font-size: 13px;
                padding: 4px 10px;
            }
            .sub {
                font-size: 13px;
                margin-bottom: 18px;
            }

            .mode-tabs {
                width: 100%;
                border-radius: 6px;
                gap: 4px;
                padding: 4px;
            }
            .mode-tab {
                flex: 1;
                text-align: center;
                padding: 9px 4px;
                font-size: 14px;
                min-width: 0;
            }

            .search-box {
                flex-direction: column;
                border-radius: 6px;
                background: transparent;
                border-color: var(--line);
                padding: 4px;
                gap: 8px;
            }
            .search-box input {
                padding: 13px 16px;
                font-size: 16px;
                background: #fff;
                border: 1px solid var(--line);
                border-radius: 4px;
                width: 100%;
            }
            .search-box button {
                width: 100%;
                justify-content: center;
                padding: 13px 16px;
                font-size: 16px;
                border-radius: 4px;
            }

            .hint {
                font-size: 13px;
            }
            .hint span {
                padding: 3px 10px;
            }

            .list-section {
                margin-top: 12px;
                padding-top: 14px;
            }
            .list-section h3 {
                font-size: 15px;
            }
            .item-grid {
                gap: 8px;
            }
            .item-chip {
                padding: 9px 13px;
                font-size: 14px;
                border-radius: 4px;
                flex: 0 0 auto;
            }
            .item-chip .count-badge {
                font-size: 11px;
                padding: 1px 7px;
            }

            /* ===== 结果卡片紧凑化 ===== */
            .result-area {
                margin-top: 16px;
                padding-top: 14px;
            }
            .result-stats {
                font-size: 14px;
                margin-bottom: 12px;
            }
            .result-grid {
                grid-template-columns: repeat(auto-fill, minmax(90px, 1fr));
                gap: 10px;
            }
            .result-card {
                padding: 10px 6px;
                border-radius: 5px;
            }
            .result-card .char {
                font-size: 26px;
                line-height: 1.3;
            }
            .result-card .pinyin {
                font-size: 12px;
                margin-top: 1px;
            }
            .result-card .info {
                font-size: 11px;
                margin-top: 2px;
            }

            .empty-message {
                padding: 20px 0;
                font-size: 15px;
            }

            #backToTop {
                bottom: 20px;
                right: 20px;
                width: 46px;
                height: 46px;
            }
            #backToTop svg {
                width: 22px;
                height: 22px;
            }

            .footer {
                margin-top: 28px;
                padding-top: 16px;
                font-size: 13px;
            }
        }

        /* 更小屏幕 (≤400px) 进一步压缩 */
        @media (max-width: 400px) {
            .container {
                padding: 12px 8px 20px;
            }
            .header-row h1 {
                font-size: 20px;
            }
            .header-row .site-link {
                font-size: 12px;
                padding: 3px 8px;
            }
            .mode-tab {
                font-size: 12px;
                padding: 8px 2px;
            }
            .search-box input {
                padding: 12px 14px;
                font-size: 15px;
            }
            .search-box button {
                padding: 12px 14px;
                font-size: 15px;
            }
            .result-grid {
                grid-template-columns: repeat(auto-fill, minmax(75px, 1fr));
                gap: 8px;
            }
            .result-card {
                padding: 8px 4px;
                border-radius: 4px;
            }
            .result-card .char {
                font-size: 22px;
            }
            .result-card .pinyin {
                font-size: 11px;
            }
            .result-card .info {
                font-size: 10px;
            }
            .item-chip {
                padding: 8px 12px;
                font-size: 14px;
            }
        }
    </style>
</head>
<body>
    <div class="container">
        <!-- ====== 顶部标题行 ====== -->
        <div class="header-row">
            <h1>📖 汉字检索</h1>
            <a href="http://yitixin.cn" target="_blank" class="site-link">无镜道易学</a>
        </div>
        <p class="sub">按汉字、部首或部件快速查找</p>

        <!-- 模式切换 -->
        <div class="mode-tabs" id="modeTabs">
            <button class="mode-tab active" data-mode="char">🔤 按汉字</button>
            <button class="mode-tab" data-mode="radical">〓 按部首</button>
            <button class="mode-tab" data-mode="component">🧩 按部件</button>
        </div>

        <!-- 搜索区域 -->
        <div class="search-area">
            <div class="search-box">
                <input type="text" id="searchInput" placeholder="请输入汉字，例如：爱" autofocus />
                <button id="searchBtn">🔍 检索</button>
            </div>
            <div class="hint" id="hintText">
                <span>支持单个汉字</span>
            </div>
        </div>

        <!-- 列表区域（部首或部件） -->
        <div class="list-section" id="listSection" style="display:none;">
            <h3 id="listTitle">📚 所有列表</h3>
            <div class="item-grid" id="listContainer">
                <div class="loading-spinner">加载列表中...</div>
            </div>
        </div>

        <!-- 结果展示区域 -->
        <div class="result-area" id="resultArea" style="display:none;">
            <div class="result-stats" id="resultStats"></div>
            <div class="result-grid" id="resultGrid"></div>
        </div>

        <!-- ====== 底部页脚 ====== -->
        <div class="footer">无镜道易学</div>
    </div>

    <!-- ====== 返回顶部按钮 ====== -->
    <button id="backToTop" aria-label="返回顶部">
        <svg viewBox="0 0 24 24">
            <polyline points="18 15 12 9 6 15" />
        </svg>
    </button>

    <script>
        (function() {
            // DOM 元素
            const modeTabs = document.querySelectorAll('.mode-tab');
            const searchInput = document.getElementById('searchInput');
            const searchBtn = document.getElementById('searchBtn');
            const hintText = document.getElementById('hintText');
            const listSection = document.getElementById('listSection');
            const listContainer = document.getElementById('listContainer');
            const listTitle = document.getElementById('listTitle');
            const resultArea = document.getElementById('resultArea');
            const resultStats = document.getElementById('resultStats');
            const resultGrid = document.getElementById('resultGrid');
            const backToTopBtn = document.getElementById('backToTop');

            // 配置
            const MODES = {
                char: { label: '按汉字', placeholder: '请输入汉字，例如：爱', hint: '支持单个汉字', listDir: null },
                radical: { label: '按部首', placeholder: '输入部首名称或点击下方列表', hint: '点击下方部首快速查询', listDir: 'bushou',
                    title: '所有部首' },
                component: { label: '按部件', placeholder: '输入部件名称或点击下方列表', hint: '点击下方部件快速查询', listDir: 'bujian',
                    title: '所有部件' }
            };

            let currentMode = 'char';
            let currentData = null;

            // ---- 状态保存与恢复 ----
            function saveState(mode, query) {
                try {
                    localStorage.setItem('searchState', JSON.stringify({ mode, query }));
                } catch (e) {}
            }
            function clearState() {
                try {
                    localStorage.removeItem('searchState');
                } catch (e) {}
            }
            function restoreState() {
                try {
                    const raw = localStorage.getItem('searchState');
                    if (!raw) return null;
                    const parsed = JSON.parse(raw);
                    if (parsed.mode && MODES[parsed.mode]) {
                        return parsed;
                    }
                    return null;
                } catch (e) {
                    return null;
                }
            }

            // ---- 切换模式 ----
            function setMode(mode, keepQuery) {
                currentMode = mode;
                const config = MODES[mode];
                modeTabs.forEach(tab => {
                    tab.classList.toggle('active', tab.dataset.mode === mode);
                });
                searchInput.placeholder = config.placeholder;
                hintText.innerHTML = `<span>${config.hint}</span>`;
                if (!keepQuery) {
                    searchInput.value = '';
                }
                if (mode === 'char') {
                    listSection.style.display = 'none';
                    resultArea.style.display = 'none';
                    saveState(mode, searchInput.value || '');
                } else {
                    listSection.style.display = 'block';
                    listTitle.textContent = `📚 ${config.title}`;
                    if (!currentData || currentData.dir !== config.listDir) {
                        loadList(config.listDir);
                    } else {
                        renderList(currentData.data);
                    }
                    resultArea.style.display = 'none';
                }
                searchInput.focus();
            }

            // ---- 加载列表 ----
            function loadList(dir) {
                listContainer.innerHTML = '<div class="loading-spinner">⏳ 加载列表中...</div>';
                const indexUrl = `${dir}/index.json`;
                fetch(indexUrl)
                    .then(res => {
                        if (!res.ok) throw new Error('索引文件不存在');
                        return res.json();
                    })
                    .then(data => {
                        if (!Array.isArray(data) || data.length === 0) {
                            throw new Error('索引数据为空');
                        }
                        data.sort((a, b) => {
                            const nameA = a.radical || a.component || '';
                            const nameB = b.radical || b.component || '';
                            return nameA.localeCompare(nameB, 'zh-CN');
                        });
                        currentData = { dir, data };
                        renderList(data);
                    })
                    .catch(err => {
                        console.warn(`加载 ${dir} 索引失败:`, err);
                        listContainer.innerHTML = `
                                <div class="empty-message">
                                    ⚠️ 未找到索引文件 <code>${dir}/index.json</code><br />
                                    请创建该文件，格式为：<br />
                                    <pre style="background:#f1f5f9;padding:12px;border-radius:8px;text-align:left;display:inline-block;margin-top:8px;font-size:13px;max-width:100%;overflow-x:auto;">
                        [
                          { "radical": "八", "count": 11 },
                          { "component": "口", "count": 50 },
                          ...
                        ]
                                    </pre>
                                    提示：对于部件，字段名为 "component"；部首为 "radical"。
                                    您可以使用脚本扫描 <code>${dir}/</code> 文件夹生成此索引。
                                </div>
                            `;
                    });
            }

            // ---- 渲染列表 ----
            function renderList(data) {
                let html = '';
                data.forEach(item => {
                    const name = item.radical || item.component || '';
                    if (!name) return;
                    const count = item.count || '?';
                    html += `
                            <div class="item-chip" data-name="${name}" data-dir="${currentData.dir}">
                                ${name}
                                <span class="count-badge">${count}字</span>
                            </div>
                        `;
                });
                listContainer.innerHTML = html;
            }

            // ---- 执行查询 ----
            function doListSearch(name, dir) {
                try {
                    resultArea.style.display = 'block';
                    resultStats.textContent = '⏳ 加载中...';
                    resultGrid.innerHTML = '';
                    // const url = `${dir}/${encodeURIComponent(name)}.json`;
					const hexName = charToUnicodeHex(name);
					const url = `${dir}/${hexName}.json`;
                    fetch(url)
                        .then(res => {
                            if (!res.ok) throw new Error('数据不存在');
                            return res.json();
                        })
                        .then(data => {
                            if (!Array.isArray(data) || data.length === 0) {
                                renderResult(name, []);
                            } else {
                                renderResult(name, data);
                            }
                            saveState(currentMode, name);
                            resultArea.scrollIntoView({ behavior: 'smooth', block: 'start' });
                        })
                        .catch(err => {
                            console.warn(`加载 ${dir}/${name}.json 失败:`, err);
                            renderResult(name, null);
                            saveState(currentMode, name);
                            resultArea.scrollIntoView({ behavior: 'smooth', block: 'start' });
                        });
                } catch (e) {
                    console.error('查询异常:', e);
                    alert('查询出错，请查看控制台');
                }
            }

            // ---- 渲染结果 ----
            function renderResult(name, data) {
                if (!data || data.length === 0) {
                    resultStats.textContent = `未找到 “${name}” 的相关数据`;
                    resultGrid.innerHTML = `<div class="empty-message">😕 请检查名称是否正确，或该条目暂无收录。</div>`;
                    return;
                }
                resultStats.textContent = `共 ${data.length} 个汉字 (${name})`;
                let html = '';
                data.forEach(item => {
                    const word = item.word || '';
                    const pinyin = item.pinyin || '';
                    const strokes = item.strokes || '';
                    html += `
                            <div class="result-card" data-char="${word}">
                                <div class="char">${word}</div>
                                <div class="pinyin">${pinyin}</div>
                                <div class="info">笔画 ${strokes}</div>
                            </div>
                        `;
                });
                resultGrid.innerHTML = html;
            }

            // ---- 统一搜索 ----
            function doSearch() {
                const val = searchInput.value.trim();
                if (!val) {
                    alert('请输入内容');
                    return;
                }
                if (currentMode === 'char') {
                    const char = val.charAt(0);
                    saveState(currentMode, char);
                    window.location.href = `detail.html?char=${encodeURIComponent(char)}`;
                } else {
                    const config = MODES[currentMode];
                    if (config.listDir) {
                        doListSearch(val, config.listDir);
                    } else {
                        alert('未知模式');
                    }
                }
            }

            // ---- 返回顶部 ----
            function scrollToTop() {
                window.scrollTo({ top: 0, behavior: 'smooth' });
            }
            function handleScroll() {
                if (window.scrollY > 300) {
                    backToTopBtn.classList.add('show');
                } else {
                    backToTopBtn.classList.remove('show');
                }
            }
			
			// 将单个汉字转为 Unicode 码点的大写十六进制字符串（不含前缀）
			function charToUnicodeHex(char) {
			  const code = char.codePointAt(0);
			  if (code === undefined) return '';
			  return code.toString(16).toUpperCase();
			}

            // ---- 事件绑定 ----
            searchBtn.addEventListener('click', doSearch);
            searchInput.addEventListener('keydown', (e) => {
                if (e.key === 'Enter') {
                    e.preventDefault();
                    doSearch();
                }
            });
            modeTabs.forEach(tab => {
                tab.addEventListener('click', function() {
                    const mode = this.dataset.mode;
                    clearState();
                    setMode(mode, false);
                });
            });
            listContainer.addEventListener('click', function(e) {
                const chip = e.target.closest('.item-chip');
                if (chip) {
                    const name = chip.dataset.name;
                    const dir = chip.dataset.dir;
                    if (name && dir) {
                        searchInput.value = name;
                        doListSearch(name, dir);
                    }
                }
            });
            resultGrid.addEventListener('click', function(e) {
                const card = e.target.closest('.result-card');
                if (card) {
                    const char = card.dataset.char;
                    if (char) {
                        saveState(currentMode, searchInput.value.trim() || '');
                        window.location.href = `detail.html?char=${encodeURIComponent(char)}`;
                    }
                }
            });
            backToTopBtn.addEventListener('click', scrollToTop);

            let ticking = false;
            window.addEventListener('scroll', function() {
                if (!ticking) {
                    window.requestAnimationFrame(function() {
                        handleScroll();
                        ticking = false;
                    });
                    ticking = true;
                }
            });
            window.addEventListener('load', function() {
                handleScroll();
            });

            // ---- 初始化 ----
            const saved = restoreState();
            if (saved) {
                setMode(saved.mode, true);
                if (saved.mode !== 'char' && saved.query) {
                    setTimeout(() => {
                        const config = MODES[saved.mode];
                        if (config && config.listDir) {
                            searchInput.value = saved.query;
                            doListSearch(saved.query, config.listDir);
                        }
                    }, 200);
                } else if (saved.mode === 'char' && saved.query) {
                    searchInput.value = saved.query;
                }
            } else {
                setMode('char', false);
            }
            const urlParams = new URLSearchParams(window.location.search);
            const modeParam = urlParams.get('mode');
            if (modeParam && MODES[modeParam]) {
                clearState();
                setMode(modeParam, false);
            }
        })();
    </script>
</body>
</html>
"""


# ============================================================ 单页模式：detail.html + assets/detail.js
DETAIL_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>汉字字典 · 单字详解</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='6' fill='%23b4342a'/%3E%3Ctext x='16' y='23' font-size='20' text-anchor='middle' fill='%23ffffff'%3E%E5%85%B8%3C/text%3E%3C/svg%3E">
<link rel="stylesheet" href="__ASSETS__/style.css">
</head>
<body>
<header style="border-bottom:1px solid var(--line);background:rgba(248,244,234,.9);backdrop-filter:blur(8px)">
  <div class="wrap" style="display:flex;align-items:center;gap:12px;padding:12px 16px">
    <a class="seal" href="detail.html" style="width:34px;height:34px;font-size:17px;font-weight:700;text-decoration:none">典</a>
    <div style="line-height:1">
      <div class="serif" style="font-size:19px;font-weight:700;letter-spacing:.08em">字典</div>
      <div style="font-size:12px;color:var(--ink-3);margin-top:3px">汉字详解 · 单字页</div>
    </div>
  </div>
</header>

<main class="wrap" style="padding:20px 16px 40px" id="app">
  <div class="card rise" style="padding:24px"><p class="empty">正在加载…</p></div>
</main>

<script src="__ASSETS__/hanzi-writer.min.js"></script>
<script src="__ASSETS__/detail.js"></script>
</body>
</html>
"""

DICT_RENDER_JS = r"""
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
"""

DETAIL_JS = r"""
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
var PANES = [["基本解释","basic",0],["详细解释","detail",0],["部件拆分","parts",0],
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
  "金": "#8d7a46", "水": "#2f5d8a", "待定": "#9a9184"};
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
function ptRender(pane, meta, rec, cp, ch) {
  var p = rec.p || [], b = rec.b || [], a = rec.a || null, t = rec.t || null;
  var uq = ptUniq(b), h = "";
  h += '<div class="pt-top"><span class="pt-tag">' + ptEsc(ptStruct(meta, rec.s))
    + '</span><span class="pt-code">U+' + ptEsc(cp) + '</span></div>';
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
function ptMissing(pane, title, hintHtml) {
  pane.innerHTML = '<div class="pt-msg"><div class="pt-t">' + ptEsc(title) + '</div>'
    + '<p class="pt-hint">' + hintHtml + '</p></div>';
}
function ptInit(pane, cp, ch) {
  if (pane.getAttribute("data-pt-ready")) return;
  pane.setAttribute("data-pt-ready", "1");
  cp = String(cp || "").toUpperCase();
  if (!cp) { ptMissing(pane, "暂无部件数据", "本字没有可用的码点，无法定位拆解数据。"); return; }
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
      try { ptRender(pane, meta, rec, cp, ch); }
      catch (e) {
        ptMissing(pane, "拆解数据格式不符合预期",
          "已读到 <code>data/" + ptEsc(pre) + ".js</code> 中 <code>U+" + ptEsc(cp)
          + "</code> 的记录，但字段结构无法渲染，请核对部件、层级字段是否为数组。");
      }
      return;
    }
    if (!loaded[2]) {
      ptMissing(pane, "没有读到部件拆解数据",
        '请在站点 <code>data/</code> 目录下放入拆解数据：<code>data/meta.js</code>、'
        + '<code>data/wuxing.js</code>，以及本字所在分片 <code>data/' + ptEsc(pre) + '.js</code>。');
    } else {
      ptMissing(pane, "该字在拆解数据中未收录",
        '分片 <code>data/' + ptEsc(pre) + '.js</code> 里没有 <code>U+' + ptEsc(cp)
        + '</code>（' + ptEsc(ch) + '）的记录。');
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
    + '<span class="chip">统一码 <b>' + esc(d.code || "—") + '</b></span>'
    + '</div>'
    + '<div class="kv"><div class="k">字头</div><div class="v">' + esc(d.word) + '</div></div>'
    + '<div class="kv"><div class="k">异体/古字</div><div class="v">' + esc(d.oldword || "—") + '</div></div>'
    + '<div class="kv"><div class="k">部件</div><div class="v">' + esc((d.components || []).join("・") || "—") + '</div></div>'
    + '</div></div></section>'
    + '<div class="card rise" style="margin-top:18px;padding:14px 16px"><div id="tabs" style="display:flex;flex-wrap:wrap;gap:6px"></div></div>'
    + '<section class="card rise" id="paneWrap" style="margin-top:14px;padding:18px 20px 24px"></section>'
    + '<p style="margin-top:16px;font-size:12px;color:var(--ink-3);line-height:1.8">'
    + '释义、国语辞典、康熙字典、说文解字、字源字形、组词与成语抓取自 '
    + '<a href="https://zdic.net/hans/' + encodeURIComponent(d.word) + '" target="_blank" rel="noopener">汉典 zdic.net</a>；'
    + '点字头播放钮可看逐笔笔顺，字形图在点开「字源字形」栏并滚动到时才加载；仅供学习研究使用。</p>';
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
      if (p[1] === "parts") ptInit(pane, cp, d.word);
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
"""

COMMON_JS = r"""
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


const DATA = (window.__HD__||{});
const SD = (DATA.strokes && DATA.strokes.strokes) ? DATA.strokes : null;
const STROKES = SD ? SD.strokes : [];
const PANES = [
  ["基本解释","basic",0],["详细解释","detail",0],["國語辭典","dict",0],
  ["康熙字典","kangxi",0],["说文解字","shuowen",0],
  ["字源字形","glyph",0],["组词","words",1],["成语","idioms",1]
];
const S = DATA.sections || {};
const esc = s => String(s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;");
const LABELS = /^(书证|例如|常用词组|同本义|本义|又如|另见|方言读音|音系简文|音标 & 周边语言|字源演变|字形对比|各书体字形实例|异体字|说文解字注|▼.*)$/;
const INLINE_TOKEN='[[imgi]]';
const INLINE_END='[[/imgi]]';
// 句中小字图：随文字行内显示，同样走懒加载。
// 令牌形如 [[imgi]]地址::替代字[[/imgi]]，结束标记之后的才是正文；
// 旧数据没有结束标记时按"首个码点是否生僻字"回退，宁可多显示也绝不吞掉正文。
function inlineImgs(s){
  if(s.indexOf(INLINE_TOKEN)<0) return esc(s);
  let out='', rest=s;
  for(;;){
    const i=rest.indexOf(INLINE_TOKEN);
    if(i<0){ out+=esc(rest); break; }
    out+=esc(rest.slice(0,i));
    const body=rest.slice(i+INLINE_TOKEN.length);
    const e=body.indexOf(INLINE_END);
    const seg=e<0?body:body.slice(0,e);
    rest=e<0?'':body.slice(e+INLINE_END.length);
    const k=seg.indexOf('::');
    const url=(k>=0?seg.slice(0,k):seg).trim();
    let alt=(k>=0?seg.slice(k+2):'').trim();
    if(e<0){
      const tail=k>=0?seg.slice(k+2):seg;
      const cp=Array.from(tail)[0]||'';
      const cc=cp?cp.codePointAt(0):0;
      if(cc>=0x20000&&cc<=0x3ffff){ alt=cp; rest=tail.slice(cp.length)+rest; }
      else { alt=''; rest=tail+rest; }
    }
    const sa=esc(alt).replace(/"/g,'&quot;');
    out+='<img class="ichar" data-src="'+url.replace(/"/g,'%22')+'" alt="'+sa
      +'" title="'+sa+'" referrerpolicy="no-referrer" onerror="this.style.display=\'none\'">';
    if(e<0&&!alt) break;
  }
  return out;
}
function imgFigure(tok){
  // 图片不直接写 src：真实地址先放进 data-src，等所在栏目被点开、且图片滚动进视口时才真正请求。
  // 未打开过的栏目一张图都不会向服务器发出请求，用于压缩站点的外链流量。
  const body=tok.slice(7);
  const i=body.indexOf('::');
  const url=(i>=0?body.slice(0,i):body).trim();
  const alt=(i>=0?body.slice(i+2):'').trim();
  const safeAlt=esc(alt).replace(/"/g,'&quot;');
  const html='<figure class="glyphfig"><img class="glyphimg" data-src="'+url.replace(/"/g,'%22')+'" alt="'+safeAlt
    +'" title="'+safeAlt+'" referrerpolicy="no-referrer"'
    +' onerror="this.parentNode.style.display=\'none\'">'
    +(alt?'<figcaption class="imgcap">'+safeAlt+'</figcaption>':'')+'</figure>';
  return {html:html, alt:alt};
}
// ---- 图片懒加载：栏目被点开后才开始加载，且只加载滚动到视口附近的图 ----
var glyphObserver=null;
function loadPaneImages(pane){
  if(!pane) return;
  const imgs=pane.querySelectorAll('img.glyphimg[data-src], img.ichar[data-src]');
  if(!imgs.length) return;
  function load(im){ if(!im.getAttribute('src')) im.setAttribute('src', im.getAttribute('data-src')); }
  if(typeof IntersectionObserver==='undefined'){ imgs.forEach(load); return; }
  if(!glyphObserver){
    glyphObserver=new IntersectionObserver(function(entries){
      entries.forEach(function(en){
        if(en.isIntersecting){ load(en.target); glyphObserver.unobserve(en.target); }
      });
    }, {rootMargin:'240px 0px'});
  }
  imgs.forEach(function(im){ glyphObserver.observe(im); });
}
function toHtml(text, chipMode){
  if(!text) return '<p class="empty">暂无收录</p>';
  const out=[], grp=[];
  let lastCap=null;
  const flushGrp=()=>{ if(grp.length){ out.push('<div class="imgrow">'+grp.join('')+'</div>'); grp.length=0; } };
  text.split("\n").forEach(l=>{
    const s=l.trim(); if(!s) return;
    if(s.indexOf('[[img]]')===0){ const f=imgFigure(s); grp.push(f.html); lastCap=f.alt; return; }
    if(/^\[图\]/.test(s)) return;
    if(lastCap!==null && s===lastCap){ lastCap=null; return; }
    lastCap=null;
    flushGrp();
    const e=inlineImgs(s);
    if(chipMode){ out.push('<span class="word">'+e+'</span>'); return; }
    if(LABELS.test(s)) out.push('<p class="line label">'+e+'</p>');
    else if(/^[（(]?[①-⑩]?\d{1,2}[）)]/.test(s)) out.push('<p class="line num">'+e+'</p>');
    else if(/^【[^】]{1,8}】/.test(s) || /^「.*」的(组词|成语)$/.test(s)) out.push('<p class="line head">'+e+'</p>');
    else out.push('<p class="line">'+e+'</p>');
  });
  flushGrp();
  return out.join("\n");
}

function strokeCardHtml(){
  if(!STROKES.length){
    return '<div class="stcard stcard-none"><div class="stglyph serif">'+esc(DATA.word)+'</div>'
      +'<div><div style="font-weight:600;margin-bottom:6px">此字暂无笔顺矢量数据</div>'
      +'<div class="empty">笔顺矢量取自 hanzi-writer-data（覆盖常用字），此字未被收录；'
      +'可到 <a href="https://zdic.net/hans/'+encodeURIComponent(DATA.word)+'" target="_blank" rel="noopener">汉典</a> 看该字笔顺。</div></div></div>';
  }
  if(typeof HanziWriter==='undefined'){
    return '<div class="stcard stcard-none"><div class="stglyph serif">'+esc(DATA.word)+'</div>'
      +'<div><div style="font-weight:600;margin-bottom:6px">笔顺播放库未加载</div>'
      +'<div class="empty">请先让脚本目录下的 vendor/hanzi-writer.min.js 就绪，再重新运行脚本生成页面。</div></div></div>';
  }
  return '<div class="stcard">'
    +'<div class="stcanvas" id="strokeBox"></div>'
    +'<div class="stside">'
    +'<div class="stcount">该字共 <b>'+STROKES.length+'</b> 笔</div>'
    +'<div class="stbtns"><button class="stbtn primary" id="stPlay">逐笔回放</button>'
    +'<button class="stbtn" id="stReplay">重播</button></div>'
    +'<div class="sttip">点「逐笔回放」，按笔顺一笔一笔写出来，中途可暂停、继续。</div>'
    +'<div class="sttip" style="color:var(--ink-3)">笔顺矢量：hanzi-writer-data</div>'
    +'</div></div>';
}
var hw=null, stState='idle';
function initStroke(){
  var box=document.getElementById('strokeBox');
  if(!box || !STROKES.length || typeof HanziWriter==='undefined') return;
  hw=HanziWriter.create(box, DATA.word, {
    width:230, height:230, padding:6,
    showCharacter:false, showOutline:true,
    strokeColor:'#221e1b', outlineColor:'#e6dcc8', radicalColor:'#1d4e5f',
    strokeAnimationSpeed:1, delayBetweenStrokes:300, strokeFadeDuration:180,
    charDataLoader:function(c,onLoad){ onLoad({strokes:STROKES, medians:(SD&&SD.medians)||[]}); }
  });
  var play=document.getElementById('stPlay'), replay=document.getElementById('stReplay');
  function label(t){ if(play) play.textContent=t; }
  function run(){
    try{ hw.resumeAnimation(); }catch(e){}
    try{ hw.hideCharacter({duration:0}); }catch(e){}
    stState='playing'; label('暂停');
    hw.animateCharacter({onComplete:function(){ stState='idle'; label('逐笔回放'); }});
  }
  if(play) play.onclick=function(){
    if(stState==='playing'){ hw.pauseAnimation(); stState='paused'; label('继续'); }
    else if(stState==='paused'){ hw.resumeAnimation(); stState='playing'; label('暂停'); }
    else { run(); }
  };
  if(replay) replay.onclick=run;
}

const tabs=document.getElementById("tabs"), paneWrap=document.getElementById("paneWrap");
PANES.forEach((p,i)=>{
  const b=document.createElement("button");
  b.className="tab"; b.textContent=p[0]; b.setAttribute("aria-selected", i===0?"true":"false");
  b.onclick=()=>{
    [...tabs.children].forEach(x=>x.setAttribute("aria-selected","false"));
    b.setAttribute("aria-selected","true");
    [...paneWrap.children].forEach(x=>x.classList.remove("on"));
    const pane=document.getElementById("pane-"+p[1]);
    pane.classList.add("on");
    loadPaneImages(pane);   // 点开这个栏目，其中的图片才开始按需加载
  };
  tabs.appendChild(b);
  const d=document.createElement("div");
  d.className="pane"+(i===0?" on":""); d.id="pane-"+p[1];
  d.innerHTML=(p[1]==="glyph" ? strokeCardHtml() : "") + (((p[1]==="basic"||p[1]==="detail"||p[1]==="dict")&&isDictText(S[p[1]])) ? renderDictText(S[p[1]], p[1]) : toHtml(S[p[1]], p[2]));
  paneWrap.appendChild(d);
});
initStroke();
loadPaneImages(document.querySelector("#paneWrap .pane.on"));
document.title = DATA.word+" "+DATA.pinyin+" · 汉字字典";
"""


ASSETS_WRITTEN = set()


def write_assets(assets_dir, vendor_js=None) -> list:
    """把公共的 CSS / JS / 笔顺播放库写入 assets 目录，内容未变则跳过写入。

    所有字页面共用同一份，站点整体体积因此大幅下降。
    返回本次实际写入的文件名列表（同一个进程内同一目录只检查一次）。
    """
    key = (str(Path(assets_dir).resolve()), str(vendor_js or ""))
    if key in ASSETS_WRITTEN:
        return []
    assets_dir = Path(assets_dir)
    assets_dir.mkdir(parents=True, exist_ok=True)
    files = {"style.css": COMMON_CSS, "app.js": COMMON_JS}
    if vendor_js:
        try:
            files["hanzi-writer.min.js"] = Path(vendor_js).read_text(encoding="utf-8")
        except Exception as e:
            logger.warning(f"笔顺播放库读取失败（页面会提示未加载）：{e}")
    written = []
    for name, content in files.items():
        f = assets_dir / name
        try:
            if f.exists() and f.read_text(encoding="utf-8") == content:
                continue
        except Exception:
            pass
        f.write_text(content, encoding="utf-8")
        written.append(name)
    ASSETS_WRITTEN.add(key)
    return written



# ============================================================ 字形图合并（大幅减少图片文件数）
def _xml_escape(s: str) -> str:
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def _svg_split(content: str):
    """从 SVG 文本里拆出 viewBox 与内部元素文本"""
    m = re.search(r"<svg([^>]*)>", content, re.DOTALL)
    if not m:
        return "0 0 400 400", content.strip()
    vbm = re.search(r'viewBox="([^"]*)"', m.group(1))
    vb = vbm.group(1).strip() if vbm else "0 0 400 400"
    inner = content[m.end():]
    inner = re.sub(r"</svg>\s*$", "", inner.strip(), flags=re.DOTALL)
    inner = re.sub(r"<\?xml[^>]*\?>", "", inner)
    inner = re.sub(r"<!--.*?-->", "", inner, flags=re.DOTALL)
    return vb, inner.strip()


def _svg_take_styles(inner: str):
    """取出 <style> 内容并把它们从元素里移除，返回 (剩余元素, [样式...])"""
    styles = re.findall(r"<style[^>]*>(.*?)</style>", inner, re.DOTALL)
    rest = re.sub(r"<style[^>]*>.*?</style>", "", inner, flags=re.DOTALL)
    return rest, [s.strip() for s in styles if s.strip()]


def _svg_prefix_ids(inner: str, prefix: str) -> str:
    """给元素 id 及其内部引用加前缀，避免多张图合并后 id 冲突"""
    if 'id="' not in inner:
        return inner
    for i in re.findall(r'id="([^"]+)"', inner):
        inner = inner.replace('id="%s"' % i, 'id="%s%s"' % (prefix, i))
    inner = re.sub(r"url\(#([^)]+)\)", lambda m: "url(#%s%s)" % (prefix, m.group(1)), inner)
    inner = re.sub(r'((?:xlink:)?href)="#([^"]+)"',
                   lambda m: '%s="#%s%s"' % (m.group(1), prefix, m.group(2)), inner)
    return inner


_SVG_MEMO = {}


def read_svg_text(url: str, src_dir, session, cache=True):
    """取字形图文本：先读缓存原图，没有就按汉典来源下载（可选落盘）。失败返回 None。"""
    if url in _SVG_MEMO:
        return _SVG_MEMO[url]
    text = None
    f = (Path(src_dir) / local_image_name(url)) if src_dir else None
    if f is not None and f.exists() and f.stat().st_size > 0:
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except Exception:
            text = None
    if text is None and session is not None:
        try:
            r = session.get(url, headers=HEADERS, timeout=20)
            if r.status_code == 200 and r.content:
                if f is not None and cache:
                    f.parent.mkdir(parents=True, exist_ok=True)
                    f.write_bytes(r.content)
                text = r.text
            else:
                logger.warning(f"字形图获取失败 {url}：HTTP {r.status_code}")
        except requests.RequestException as e:
            logger.warning(f"字形图获取异常 {url}：{e}")
    _SVG_MEMO[url] = _fix_svg_prolog(text, url) if text else text
    return _SVG_MEMO[url]


def section_img_entries(text: str):
    """从栏目文本里取出全部 [[img]] 行 -> [(地址, 说明), ...]"""
    out = []
    for ln in (text or "").splitlines():
        s = ln.strip()
        if not s.startswith(IMG_TOKEN):
            continue
        body = s[len(IMG_TOKEN):]
        u, _sep, alt = body.partition("::")
        u = u.strip()
        if u:
            out.append((u, alt.strip()))
    return out


def _svg_shrink(inner: str, precision: int) -> str:
    """压缩 path 等属性里的坐标小数位（precision=0 表示不处理）；视觉差异不可见，体积明显下降

    注意不能碰 ``<?xml ... ?>`` 声明：那里面的 ``version="1.0"`` 会被压缩成
    ``version="1"``，声明就不合法了，浏览器按 XML 解析会直接报错、图片显示不出来。
    """
    if not precision or precision < 0:
        return inner

    def rep(m):
        t = ("%." + str(precision) + "f") % float(m.group(0))
        if "." in t:
            t = t.rstrip("0").rstrip(".")
        return t or "0"

    prolog, sep, body = inner.partition("?>")
    if sep and prolog.lstrip().startswith("<?xml"):
        return prolog + sep + re.sub(r"-?\d+\.\d+", rep, body)
    return re.sub(r"-?\d+\.\d+", rep, inner)


# ---- 图片分组合并 ----
# 只把「同一组」的多张字形图合并成一张，并放回它们原来的位置：
#   · 成组的判定：图片处在「字源演变 / 字形对比 / 各书体字形实例 / 异体字」这类小标题之下；
#     这些才是原站上排成一行或一格一格的字形图。
#   · 其余位置的图片（康熙字典、说文解字里嵌在句子中的字图）一律留在原位，绝不搬运。
# 落单的图片仍作单图，按图片地址命名存放在 images/ 目录，同一张图跨字共用一份。
BLOCK_LABELS = {"字源演变", "字形对比", "各书体字形实例", "异体字"}
_CAT_HEADER_RE = re.compile(r"^\S{1,8}\s+\d+$")      # 「金文 2」「隶书 7」这类分类小标题
_MORE_RE = re.compile(r"^更多\s*[→>]?$")             # 「更多 →」
_PROSE_PUNCT = "。，、；：！？【】（）〔〕《》〈〉「」『』“”‘’…—"
_INLINE_TOK_RE = re.compile(re.escape(INLINE_IMG_TOKEN) + r"(.+?)::")   # 行内小字图占位

# ---- 「字源字形」栏的取舍：只留「字源演变」这一组图片 ----
# 该栏原站共有「字源演变 / 字形对比 / 各书体字形实例 / 异体字」等分组，这里只保留
# 「字源演变」一组，其余分组连同其小标题、图注整段去掉（图片与文字一起不显示）。
GLYPH_KEEP_LABELS = {"字源演变"}
GLYPH_DROP_LABELS = {"字形对比", "各书体字形实例", "异体字", "异体字字形"}

# 汉典字形图的 alt 用繁体（最常见的是「楷書」），而它下面紧跟的图注短行是简体
# （「楷书」），前端按字面相等去重时对不上，会把图注渲染成一个孤立的大字标题。
# 这里把字源演变图的繁体说明规范成简体。
_GLYPH_ALT_MAP = {"楷書": "楷书"}


def normalize_glyph_section(text: str) -> str:
    """规范化「字源演变」组：图注繁体转简体，并删掉图片下方重复的图注短行。

    - 图片令牌里的说明若命中繁体写法（如「楷書」），改写成简体（「楷书」），
      让图片自带的图注与原站紧跟的简体短行一致；
    - 紧跟在图片令牌后的短行若与该图说明一致（忽略首尾空白），整行删除——图片
      本身已经渲染图注，这一行是重复文字，留着只会变成一个孤立标题。
    """
    if not text:
        return text
    out, pending_alt = [], None
    for ln in text.split("\n"):
        s = ln.strip()
        if s.startswith(IMG_TOKEN):
            body = s[len(IMG_TOKEN):]
            u, sep, alt = body.partition("::")
            alt = _GLYPH_ALT_MAP.get(alt.strip(), alt.strip())
            out.append(IMG_TOKEN + u.strip() + (("::" + alt) if sep else ""))
            pending_alt = alt or None
            continue
        if pending_alt is not None and s == pending_alt:
            pending_alt = None
            continue
        pending_alt = None
        out.append(ln)
    return "\n".join(out).strip("\n")


def filter_glyph_section(text: str) -> str:
    """字源字形栏只保留「字源演变」区块，其余分组整段移除。

    逐行扫描：命中保留标签后进入保留状态，直到遇到丢弃标签；非保留状态的行（含
    分组小标题、图注、说明文字）一并丢弃。返回前再规范图注（繁体转简体、去重复行）。
    """
    if not text:
        return text
    out, keep = [], False
    for ln in text.split("\n"):
        s = ln.strip()
        if s in GLYPH_DROP_LABELS:
            keep = False
            continue
        if s in GLYPH_KEEP_LABELS:
            keep = True
            out.append(ln)
            continue
        if keep:
            out.append(ln)
    return normalize_glyph_section("\n".join(out).strip("\n"))


def apply_glyph_filter(blocks: dict) -> dict:
    """把「字源字形」栏裁成只含「字源演变」一组（原地返回同一字典）"""
    if "字源字形" in blocks:
        blocks["字源字形"] = filter_glyph_section(blocks.get("字源字形", ""))
    return blocks


def _img_of(line):
    """行 -> (地址, 说明)；不是图片行返回 None"""
    s = (line or "").strip()
    if not s.startswith(IMG_TOKEN):
        return None
    body = s[len(IMG_TOKEN):]
    u, _sep, alt = body.partition("::")
    u = u.strip()
    return (u, alt.strip()) if u else None


def _is_cat_header(s):
    """「金文 2」这类分类小标题"""
    return bool(_CAT_HEADER_RE.match(s))


def _is_more(s):
    """「更多 →」这类跳转链接"""
    return bool(_MORE_RE.match(s))


def _is_filler(s):
    """图片之间的说明性短行（图注、分类小标题、更多链接），不是正文

    正文行通常较长或带标点，据此与说明行区分；带标点的短句一律不当作说明行。
    """
    if not s or s in BLOCK_LABELS:
        return False
    if len(s) > 24:
        return False
    return not any(ch in _PROSE_PUNCT for ch in s)


def group_flags(lines):
    """标出每一行是否位于「字源演变 / 字形对比 / 各书体字形实例 / 异体字」区块内"""
    flags, cur = [], False
    for ln in lines:
        if ln.strip() in BLOCK_LABELS:
            cur = True
        flags.append(cur)
    return flags


def plan_zones(lines, allow=None):
    """把「允许成组」的图片行切成若干组：相邻两张之间只隔着说明行时算同一组"""
    idxs = [i for i, l in enumerate(lines)
            if _img_of(l) and (allow is None or allow[i])]
    if not idxs:
        return []
    zones, cur = [], [idxs[0]]
    for prev, nxt in zip(idxs, idxs[1:]):
        if all(_is_filler(lines[k].strip()) for k in range(prev + 1, nxt)):
            cur.append(nxt)
        else:
            zones.append(cur)
            cur = [nxt]
    zones.append(cur)
    return zones


def _zone_span(lines, zone):
    """一组的替换范围：多张图时把紧贴的说明行一并纳入"""
    a, b = zone[0], zone[-1]
    if len(zone) >= 2:
        while a - 1 >= 0 and _is_filler(lines[a - 1].strip()):
            a -= 1
        while b + 1 < len(lines) and _is_filler(lines[b + 1].strip()):
            b += 1
    return a, b


def cat_header_marks(lines, a, b):
    """标出真正的分类小标题（如「金文 15」）

    只看紧跟在栏目小标题或「更多 →」之后的那一行——原站的结构就是这样；
    否则「睡.法 4」这类图注也会被误当成小标题。
    """
    marks, prev = {}, None
    for k in range(max(a, 0), min(b + 1, len(lines))):
        s = lines[k].strip()
        if not s:
            continue
        if (prev is None or prev in BLOCK_LABELS or _is_more(prev)) and _is_cat_header(s):
            marks[k] = True
        prev = s
    return marks


def _zone_caption(lines, a, b, k, marks=None):
    """某张图的图注：优先紧跟其后的说明行，其次其前一行，都没有则返回 None"""
    marks = marks or {}
    for j in (k + 1, k - 1):
        if a <= j <= b:
            s = lines[j].strip()
            if s and _is_filler(s) and not marks.get(j) and not _is_more(s):
                return s
    return None


def publish_image(url, out_path, src_dir, session, cache=True, precision=1):
    """把单张字形图（压缩坐标小数位后）落盘；已存在则直接复用

    返回 "created"（新落盘）/ "exists"（已有，直接复用）/ None（取不到图）。
    """
    out_path = Path(out_path)
    if out_path.exists() and out_path.stat().st_size > 0:
        return "exists"
    c = read_svg_text(url, src_dir, session, cache)
    if not c:
        return None
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(_svg_shrink(c, precision), encoding="utf-8")
    return "created"


def _wrap_caption(s, per=SHEET_WRAP, max_lines=2, limit=None):
    """图注换行：优先在空格处断开，避免把编号或词组拦腰截断"""
    s = re.sub(r"\s+", " ", (s or "").strip())
    lines, rest = [], s
    while rest and len(lines) < max_lines:
        if len(rest) <= per:
            lines.append(rest)
            rest = ""
            break
        cut = per
        for k in range(per, max(per - 5, 0), -1):
            if rest[k - 1] == " ":
                cut = k - 1
                break
        lines.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    if rest:
        lines[-1] = lines[-1][:max(1, per - 1)] + "…"
    return lines or [""]


def build_sheet(items, out_path: Path, src_dir, session, cache=True, precision=1) -> int:
    """把同一组的字形图合成一张 SVG：带分类小标题、每格配图注。

    items 元素为 ("band", 分类小标题) 或 ("img", 地址, 图注)。
    同一张图形只嵌一次，重复出现的格子用 <use> 复用；返回放入的图片数，0 表示没生成。
    """
    if not items:
        return 0
    order, idx, contents, cells = [], {}, {}, []
    for it in items:
        if it[0] == "band":
            cells.append(("band", it[1]))
            continue
        url, cap = it[1], it[2]
        c = read_svg_text(url, src_dir, session, cache)
        if not c:
            continue
        vb, inner = _svg_split(c)
        inner = _svg_shrink(inner, precision)
        key = hashlib.md5(inner.encode("utf-8")).hexdigest()
        if key not in idx:
            idx[key] = len(order)
            order.append(key)
            contents[key] = (vb, inner)
        cells.append(("img", idx[key], cap))
    n_img = sum(1 for c in cells if c[0] == "img")
    if not n_img:
        return 0

    banded = any(c[0] == "band" for c in cells)
    cell = SHEET_CELL_BANDED if banded else SHEET_CELL
    per = SHEET_WRAP_BANDED if banded else SHEET_WRAP
    cols = SHEET_COLS_BANDED if banded else min(n_img, SHEET_COLS_ROW)
    cols = max(1, cols)
    W = SHEET_GAP + cols * (cell + SHEET_GAP)

    placed, x, y, col = [], SHEET_GAP, SHEET_GAP, 0
    for c in cells:
        if c[0] == "band":
            if col:                                    # 分类小标题另起一行
                y += cell + SHEET_CAP + SHEET_GAP
                x, col = SHEET_GAP, 0
            placed.append(("band", c[1], SHEET_GAP, y))
            y += SHEET_BAND
        else:
            placed.append(("img", c[1], c[2], x, y))
            x += cell + SHEET_GAP
            col += 1
            if col >= cols:
                y += cell + SHEET_CAP + SHEET_GAP
                x, col = SHEET_GAP, 0
    if col:
        y += cell + SHEET_CAP + SHEET_GAP
    H = y + SHEET_GAP

    parts = ['<svg xmlns="http://www.w3.org/2000/svg" '
             'xmlns:xlink="http://www.w3.org/1999/xlink" '
             'viewBox="0 0 %d %d" width="%d" height="%d">' % (W, H, W, H)]
    parts.append('<rect x="0" y="0" width="%d" height="%d" fill="#fffdf7"/>' % (W, H))
    style_set, defs = [], []
    for k in order:
        vb, inner = contents[k]
        inner, styles = _svg_take_styles(inner)
        for s in styles:
            if s not in style_set:
                style_set.append(s)
        defs.append('<symbol id="sy%d" viewBox="%s" preserveAspectRatio="xMidYMid meet">%s</symbol>'
                    % (idx[k], vb, _svg_prefix_ids(inner, "s%d_" % idx[k])))
    if style_set:
        parts.append("<style>%s</style>" % "\n".join(style_set))
    parts.append("<defs>%s</defs>" % "".join(defs))

    font = "PingFang SC,Microsoft YaHei,sans-serif"
    for it in placed:
        if it[0] == "band":
            _t, lab, bx, by = it
            parts.append('<text x="%d" y="%d" font-size="%d" font-weight="600" fill="#2a2521" '
                         'font-family="%s">%s</text>'
                         % (bx, by + SHEET_BAND_FONT + 8, SHEET_BAND_FONT, font, _xml_escape(lab)))
            parts.append('<line x1="%d" y1="%d" x2="%d" y2="%d" stroke="#e6dcc8" stroke-width="1"/>'
                         % (bx, by + SHEET_BAND - 8, W - SHEET_GAP, by + SHEET_BAND - 8))
        else:
            _t, si, cap, cx, cy = it
            parts.append('<use href="#sy%d" xlink:href="#sy%d" x="%d" y="%d" width="%d" height="%d"/>'
                         % (si, si, cx, cy, cell, cell))
            for li, ln in enumerate(_wrap_caption(cap, per=per)):
                parts.append('<text x="%d" y="%d" text-anchor="middle" font-size="%d" fill="#4a433c" '
                             'font-family="%s">%s</text>'
                             % (cx + cell // 2,
                                cy + cell + 17 + li * SHEET_LINE_H,
                                SHEET_FONT, font, _xml_escape(ln)))
    parts.append("</svg>")
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("".join(parts), encoding="utf-8")
    return n_img


def merge_section_images(text: str, key: str, cp: str, site_root: Path, src_dir, session,
                         cache=True, precision=1, localize=True) -> tuple:
    """按原位置处理某一栏的图片，返回 (新文本, 合并图张数, 合并格数, 新增单图张数)

    成组的图片合成一张并放回原处；其余图片原地保留，改成本站 images/ 下的本地文件。
    """
    lines = (text or "").split("\n")
    if not any(_img_of(l) for l in lines):
        return text, 0, 0, 0
    allow = group_flags(lines)
    out, cursor, n_sheet, n_cell, n_new = [], 0, 0, 0, 0
    for zi, zone in enumerate(plan_zones(lines, allow), 1):
        a, b = _zone_span(lines, zone)
        out.extend(lines[cursor:a])
        marks = cat_header_marks(lines, a, b)
        imgs = []
        for k in range(a, b + 1):
            im = _img_of(lines[k])
            if im:
                imgs.append((im[0], _zone_caption(lines, a, b, k, marks) or im[1]))
        rel = None
        if len(imgs) >= 2:
            items, pos = [], 0
            for k in range(a, b + 1):
                s = lines[k].strip()
                if marks.get(k):
                    items.append(("band", s))
                elif _img_of(lines[k]):
                    items.append(("img", imgs[pos][0], imgs[pos][1]))
                    pos += 1
            name = "%s-%s-%d.svg" % (cp, key, zi)
            if build_sheet(items, Path(site_root) / GLYPHS_DIRNAME / name, src_dir, session,
                           cache=cache, precision=precision):
                rel = "%s/%s" % (GLYPHS_DIRNAME, name)
                n_sheet += 1
                n_cell += len(imgs)
        if rel:
            out.append("%s%s::" % (IMG_TOKEN, rel))     # 图注已画在图内
        else:
            out.extend(lines[a:b + 1])                  # 落单：原位保留
        cursor = b + 1
    out.extend(lines[cursor:])

    if localize:
        res = []
        for ln in out:
            im = _img_of(ln)
            if im and im[0].startswith("http"):
                name = local_image_name(im[0])
                p = Path(site_root) / IMAGES_DIRNAME / name
                st = publish_image(im[0], p, src_dir, session, cache=cache, precision=precision)
                if st:
                    n_new += 1
                    res.append("%s%s/%s::%s" % (IMG_TOKEN, IMAGES_DIRNAME, name, im[1]))
                    continue
            if INLINE_IMG_TOKEN in ln:                  # 句中小字图也换成本站文件
                def _rep(m):
                    nonlocal n_new
                    name2 = local_image_name(m.group(1))
                    p2 = Path(site_root) / IMAGES_DIRNAME / name2
                    st2 = publish_image(m.group(1), p2, src_dir, session,
                                        cache=cache, precision=precision)
                    if not st2:
                        return m.group(0)
                    n_new += 1
                    return "%s%s/%s::" % (INLINE_IMG_TOKEN, IMAGES_DIRNAME, name2)
                ln = _INLINE_TOK_RE.sub(_rep, ln)
            res.append(ln)
        out = res
    return "\n".join(out), n_sheet, n_cell, n_new


def sheet_max_width(site_root, cp: str) -> int:
    """这一字所有合并图里最大的原始宽度。

    合并图的原始宽度各不相同，浏览器只缩不放，各栏的字形就会大小不一。
    把最大宽度随数据一起下发，页面就能对全部合并图用同一个比例缩放。
    """
    gdir = Path(site_root) / GLYPHS_DIRNAME
    mx = 0
    if gdir.is_dir():
        for f in gdir.glob("%s-*.svg" % (cp or "").upper()):
            try:
                head = f.read_text(encoding="utf-8", errors="replace")[:400]
            except OSError:
                continue
            m = re.search(r'width="([\d.]+)"', head)
            if m:
                mx = max(mx, int(float(m.group(1))))
    return mx


def export_char_data(json_path: Path, blocks: dict, site_root: Path,
                     stroke_payload=None) -> dict:
    """写 data/<码点>.json（detail.html 读取）与 strokes/<码点>.json（点开字源栏才读）

    blocks 里的图片已由 merge_section_images 按原位置处理成相对路径引用。
    """
    src = json.loads(Path(json_path).read_text(encoding="utf-8"))
    word = src.get("word") or char_of(json_path.name)
    cp = code_of(word) if word else Path(json_path).stem.upper()
    sections = {key: blocks.get(label, "") for label, key in SECTION_KEYS}
    sc = (stroke_payload or {}).get("strokes") or []
    payload = {
        "word": word,
        "pinyin": src.get("pinyin") or "",
        "radicals": src.get("radicals") or "",
        "strokes": src.get("strokes") or "",
        "oldword": src.get("oldword") or "",
        "components": src.get("components") or [],
        "code": "U+" + cp,
        # 只下发笔顺笔数（几十字节），用于顶部播放钮显隐；
        # 真正的笔画矢量仍在 strokes/<码点>.json，用户点播放才请求，不占首屏流量。
        "strokeCount": len(sc),
        "sections": sections,
        "sheetMaxW": sheet_max_width(site_root, cp),
    }
    data_dir = Path(site_root) / DATA_DIRNAME
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / (cp + ".json")).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    if stroke_payload:
        sdir = Path(site_root) / STROKES_DIRNAME
        sdir.mkdir(parents=True, exist_ok=True)
        (sdir / (cp + ".json")).write_text(json.dumps(stroke_payload, ensure_ascii=False), encoding="utf-8")
    return {"cp": cp, "word": word, "py": payload["pinyin"],
            "rad": payload["radicals"], "st": payload["strokes"],
            "comp": payload["components"]}


def write_detail_assets(assets_dir: Path, vendor_js=None) -> list:
    """单页模式所需的公共文件：style.css / detail.js / 笔顺播放库"""
    assets_dir = Path(assets_dir)
    assets_dir.mkdir(parents=True, exist_ok=True)
    files = {"style.css": COMMON_CSS, "detail.js": DETAIL_JS}
    if vendor_js:
        try:
            files["hanzi-writer.min.js"] = Path(vendor_js).read_text(encoding="utf-8")
        except Exception as e:
            logger.warning(f"笔顺播放库读取失败（页面会提示未加载）：{e}")
    written = []
    for name, content in files.items():
        f = assets_dir / name
        try:
            if f.exists() and f.read_text(encoding="utf-8") == content:
                continue
        except Exception:
            pass
        f.write_text(content, encoding="utf-8")
        written.append(name)
    return written


def write_detail_page(site_root: Path, assets_rel=ASSETS_DIRNAME) -> Path:
    """写出唯一的 detail.html（全站共用，按 ?char=码点 取数据）"""
    html = DETAIL_HTML.replace("__ASSETS__", assets_rel)
    out = Path(site_root) / DETAIL_NAME
    out.write_text(html, encoding="utf-8")
    return out


def write_index(site_root: Path, records: list) -> Path:
    """写出字表索引，供 detail.html 无参数时搜索/浏览"""
    idx = {"updated": time.strftime("%Y-%m-%d %H:%M:%S"),
           "count": len(records),
           "chars": sorted(records, key=lambda r: r["cp"])}
    out = Path(site_root) / DATA_DIRNAME / INDEX_NAME
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(idx, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return out


def write_index_page(site_root: Path, assets_rel=ASSETS_DIRNAME) -> Path:
    """写出站点首页 index.html（与 detail.html 同风格，按汉字/部首/部件检索）"""
    html = INDEX_HTML.replace("__ASSETS__", assets_rel)
    out = Path(site_root) / INDEX_PAGE_NAME
    out.write_text(html, encoding="utf-8")
    return out


def repair_svg_dir(img_dir) -> int:
    """就地修复目录内 SVG 的非法 XML 声明（version="1" -> "1.0"），返回修复数。

    汉典部分字形图（例如说文解字栏的 Adobe Illustrator 导出件）声明写成 version="1"，
    浏览器按 XML 解析会直接报错、图片显示不出来，站点渲染前统一修一遍。
    """
    img_dir = Path(img_dir)
    if not img_dir.is_dir():
        return 0
    n = 0
    for f in sorted(img_dir.glob("*.svg")):
        try:
            raw = f.read_bytes()
        except OSError:
            continue
        if b"<?xml" not in raw[:200] or b'version="1"' not in raw[:200]:
            continue
        fixed = _fix_svg_bytes(raw, f.name)
        if fixed != raw:
            try:
                f.write_bytes(fixed)
                n += 1
            except OSError:
                pass
    return n


# ---- 清理：只留页面实际用到的图片，其余删除（原目录先整体备份） ----
_IMG_REF_RE = re.compile(r"(images|glyphs)/([^\"'\\\s)]+?\.(?:svg|png|jpe?g|gif|webp))", re.I)


def prune_site_images(site_root: Path, backup: bool = True,
                      dirs=("images", "glyphs"), scan_html: bool = True) -> dict:
    """只保留被页面实际引用的图片，其余删除；清理前把原目录整体备份为 <目录>.bak/。

    引用来源：data/ 下的 .json 与 .js 影子数据，以及站点根目录下的 *.html。
    返回 {目录名: (保留数, 删除数, 备份目录名或 None)}。
    """
    root = Path(site_root)
    used = set()
    scans = []
    ddir = root / DATA_DIRNAME
    if ddir.is_dir():
        scans += list(ddir.glob("*.json")) + list(ddir.glob("*.js"))
    if scan_html:
        # 逐字 html 模式下列表页才是引用来源；单页（detail）模式下图片地址只存在于 data/ 数据里，
        # 根目录残留的旧 html 不算数，否则会被它们的旧引用“救活”一堆没在用的图。
        scans += list(root.glob("*.html"))
    for f in scans:
        try:
            t = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for m in _IMG_REF_RE.finditer(t):
            used.add(m.group(1) + "/" + m.group(2))

    report = {}
    for name in dirs:
        d = root / name
        if not d.is_dir():
            continue
        files = [f for f in d.iterdir() if f.is_file()]
        keep = [f for f in files if (name + "/" + f.name) in used]
        drop = [f for f in files if (name + "/" + f.name) not in used]
        bak_name = None
        if backup and drop:
            bak = root / (name + ".bak")
            if not bak.exists():
                shutil.copytree(d, bak)
            bak_name = bak.name
        for f in drop:
            try:
                f.unlink()
            except OSError:
                pass
        report[name] = (len(keep), len(drop), bak_name)
    return report

def render_page(json_path: Path, out_path: Path = None, stroke_cache_dir=None,
                vendor_js=None, img_dir=None, assets_rel=ASSETS_DIRNAME,
                assets_dir=None, inline=False, sheets=None) -> Path:
    data = json.loads(json_path.read_text(encoding="utf-8"))
    word = data.get("word") or ""
    blocks = {}
    blocks.update(split_field(data.get("explanation", "")))
    blocks.update(split_field(data.get("more", "")))
    if "基本解释" not in blocks:
        blocks["基本解释"] = (data.get("explanation") or "").strip()
    if "详细解释" not in blocks:
        blocks["详细解释"] = (data.get("more") or "").strip()
    apply_glyph_filter(blocks)          # 字源字形栏只留「字源演变」一组

    img_used = 0
    if img_dir:
        local = {}
        for k, v in blocks.items():
            t, c = _localize_tokens(v, img_dir)
            local[k] = t
            img_used += c
        blocks = local

    word = data.get("word") or ""
    inner = {
        "CHAR": word or "—",
        "WORD": word or "—",
        "PINYIN": data.get("pinyin") or "—",
        "RADICALS": data.get("radicals") or "—",
        "STROKES": data.get("strokes") or "—",
        "OLDWORD": data.get("oldword") or "—",
        "COMPONENTS": "・".join(data.get("components") or []) or "—",
        "CODE": "U+" + code_of(word) if word else "—",
        "IMGNOTE": ("字形图片存于本站 images/ 目录，仅在点开「字源字形」栏并滚动到时才加载；" if img_used
                    else "字形图片引用汉典原图（img.zdic.net），仅在点开「字源字形」栏并滚动到时才加载；"),
    }
    tpl = HTML_TEMPLATE
    for k, v in inner.items():
        tpl = tpl.replace("__%s__" % k, str(v))

    payload = {"word": word, "pinyin": data.get("pinyin") or "",
               "strokes": load_stroke_data(word, stroke_cache_dir, data) if word else None,
               "sections": {key: blocks.get(label, "") for label, key in SECTION_KEYS},
               "sheetMaxW": sheet_max_width(Path(out_path).parent if out_path else ".",
                                            code_of(word) if word else "")}
    jsn = json.dumps(payload, ensure_ascii=False)
    jsn = jsn.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")

    if inline:
        # 单文件模式：CSS / JS / 播放库全部内嵌（页面可单独带走，但每页都重复一份）
        lib = ""
        if vendor_js:
            try:
                lib = Path(vendor_js).read_text(encoding="utf-8")
            except Exception as e:
                logger.warning(f"笔顺播放库读取失败：{e}")
        lib = lib.replace("</script", "<\\/script")
        cjs = COMMON_JS.replace("</script", "<\\/script")
        css_ref = "<style>" + COMMON_CSS + "</style>"
        js_ref = ("<script>window.__HD__=__DATA__;</script>\n"
                  "<script>" + lib + "</script>\n"
                  "<script>" + cjs + "</script>")
    else:
        # 默认模式：公共 CSS / JS / 播放库外链到 assets/，全站只存一份
        adir = Path(assets_dir) if assets_dir else json_path.parent / ASSETS_DIRNAME
        write_assets(adir, vendor_js)
        css_ref = '<link rel="stylesheet" href="%s/style.css">' % assets_rel
        js_ref = ('<script>window.__HD__=__DATA__;</script>\n'
                  '<script src="%s/hanzi-writer.min.js"></script>\n'
                  '<script src="%s/app.js"></script>' % (assets_rel, assets_rel))

    tpl = tpl.replace("__CSS_REF__", css_ref)
    tpl = tpl.replace("__JS_REF__", js_ref)
    tpl = tpl.replace("__DATA__", jsn)

    out = out_path or json_path.with_suffix(".html")
    out.write_text(tpl, encoding="utf-8")
    return out


# ============================================================ 主流程
def main():
    ap = argparse.ArgumentParser(description="汉字字典：从汉典抓取九个板块写入 json，并生成单字展示页")
    ap.add_argument("--dir", default=".", help="json 所在目录")
    ap.add_argument("--files-txt", default="files.txt", help="files.txt 路径（相对或绝对）")
    ap.add_argument("--char", default="", help="只处理指定汉字，如 --char 予")
    ap.add_argument("--start", type=int, default=0)
    ap.add_argument("--limit", type=int, default=0, help="最多处理几个，0 = 不限")
    ap.add_argument("--force", action="store_true", help="忽略已有内容，强制重抓")
    ap.add_argument("--delay", type=float, nargs=2, default=[1.5, 3.0], metavar=("MIN", "SEC"),
                    help="每次请求后随机延时（秒），默认 1.5 3.0")
    ap.add_argument("--workers", type=int, default=4, metavar="N",
                    help="并发抓取的线程数，默认 4；设为 1 则退回单线程顺序抓取。"
                         "每个线程独立延时，总请求速率约为 N 倍，请勿设得过大以免被汉典限流")
    ap.add_argument("--render", action="store_true", help="抓取后生成展示 html")
    ap.add_argument("--only-render", action="store_true", help="不抓取，只按现有 json 生成 html")
    ap.add_argument("--remote-images", action="store_true",
                    help="不下载字形图，展示页直接引用汉典远程地址（外部打开会被防盗链拦截）")
    ap.add_argument("--image-delay", type=float, nargs=2, default=[0.2, 0.5], metavar=("MIN", "SEC"),
                    help="每张字形图下载后的随机延时（秒），默认 0.2 0.5")
    ap.add_argument("--only-strokes", action="store_true", help="跳过汉典，只补笔顺并生成 html")
    ap.add_argument("--no-strokes", action="store_true", help="不处理笔顺，只抓九个板块")
    ap.add_argument("--strokes-cache", default="", help="笔顺缓存目录，默认 <dir>/strokes_cache")
    ap.add_argument("--refresh-strokes", action="store_true", help="忽略笔顺缓存，重新抓取")
    ap.add_argument("--strokes-in-json", action="store_true",
                    help="把笔顺写进 json 的新增字段 stroke_data（默认只进缓存目录，json 不动）")
    ap.add_argument("--stroke-delay", type=float, nargs=2, default=[0.5, 1.2], metavar=("MIN", "SEC"),
                    help="笔顺请求后随机延时（秒），默认 0.5 1.2")
    ap.add_argument("--inline", action="store_true",
                    help="生成单文件页面（CSS/JS/播放库内嵌）；默认外链到 assets/ 目录以减小站点体积")
    ap.add_argument("--merge-images", action="store_true",
                    help="开启旧版的图片合并：同组多张字形图合成一张网格 SVG 落到 glyphs/。"
                         "默认不合并，字形图逐张落到 images/ 并保留在原文位置")
    ap.add_argument("--no-merge-images", action="store_true",
                    help="（已废弃，等价于默认行为）不合并图片")
    ap.add_argument("--no-prune-images", action="store_true",
                    help="不清理 images/ 中未被页面引用的图片（默认清理，原目录备份为 images.bak/）")
    ap.add_argument("--no-detail", action="store_true",
                    help="不生成单页 detail.html，改为每个字一个 html（默认单页 + data/*.json）")
    ap.add_argument("--data-js", action="store_true",
                    help="数据除 json 外再写一份同名 .js，便于本地双击（file://）直接打开页面")
    ap.add_argument("--src-cache", default="",
                    help="合并素材缓存目录，默认 <dir>/glyph_src（只作合并素材，不对外发布）")
    ap.add_argument("--svg-precision", type=int, default=1, metavar="N",
                    help="合并图里坐标保留的小数位数（0=不压缩，默认 1，视觉不可见）")
    args = ap.parse_args()

    work = Path(args.dir)
    sess = requests.Session()

    if args.char:
        names = [code_of(args.char) + ".json"]
    else:
        ft = Path(args.files_txt)
        if not ft.is_absolute():
            ft = work / ft
        names = read_json_filenames(ft)
    if not names:
        logger.error("未找到任何 json 文件名，请检查 files.txt")
        return
    names = names[args.start:]
    if args.limit > 0:
        names = names[:args.limit]
    logger.info(f"待处理 {len(names)} 个文件")

    ok = skip = fail = 0
    stroke_ok = stroke_miss = 0
    stroke_dir = Path(args.strokes_cache) if args.strokes_cache else work / STROKE_CACHE_DIRNAME
    img_dl = img_reuse = 0
    vendor_js = None
    if not args.no_strokes:
        try:
            vendor_js = ensure_vendor_js(Path(__file__).resolve().parent / "vendor" / "hanzi-writer.min.js", sess)
        except Exception as e:
            logger.warning(f"笔顺播放库准备失败（页面会提示未加载）：{e}")

    merge = bool(args.merge_images) and not args.no_merge_images
    detail = not args.no_detail
    src_dir = None if args.remote_images else (Path(args.src_cache) if args.src_cache
                                               else work / GLYPH_SRC_DIRNAME)
    img_dir = None if (merge or args.remote_images) else (work / IMAGES_DIRNAME)

    targets = []
    pending = []
    for name in names:
        p = work / name
        if not p.exists():
            logger.warning(f"文件不存在，跳过：{p}")
            fail += 1
            continue
        targets.append(p)
        if not args.only_render:
            pending.append(p)

    need_net = bool(pending)
    workers = max(1, int(args.workers)) if need_net else 1

    def work_one(p: Path) -> dict:
        """单字完整链路：抓板块 -> 下载字形图 -> 准备笔顺，供并发调用"""
        res = {"scrape": None, "img_new": 0, "img_reuse": 0, "stroke": None}
        sess = thread_session()
        if not args.only_strokes:
            try:
                res["scrape"] = process(p, sess, force=args.force, delay=tuple(args.delay))
            except requests.HTTPError as e:
                logger.warning(f"{p.name} 抓取失败（HTTP）：{e}")
                res["scrape"] = "fail"
            except Exception as e:
                logger.warning(f"{p.name} 处理异常：{e}")
                res["scrape"] = "fail"
        if img_dir:
            try:
                res["img_new"], res["img_reuse"] = download_images_for(
                    p, img_dir, sess, delay=tuple(args.image_delay))
            except Exception as e:
                logger.warning(f"{p.name} 字形图下载异常：{e}")
        if not args.no_strokes:
            try:
                sd = ensure_stroke_data(p, stroke_dir, sess, refresh=args.refresh_strokes,
                                        delay=tuple(args.stroke_delay), into_json=args.strokes_in_json)
                res["stroke"] = bool(sd)
            except Exception as e:
                logger.warning(f"{p.name} 笔顺处理异常：{e}")
        return res

    if pending:
        if workers > 1:
            logger.info(f"并发抓取：{workers} 线程，共 {len(pending)} 字")
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
            futures = {ex.submit(work_one, p): p for p in pending}
            done = 0
            for fut in concurrent.futures.as_completed(futures):
                p = futures[fut]
                done += 1
                try:
                    res = fut.result()
                except Exception as e:
                    logger.warning(f"{p.name} 任务异常：{e}")
                    fail += 1
                    continue
                st = res["scrape"]
                if st == "ok":
                    ok += 1
                elif st == "skip":
                    skip += 1
                elif st == "fail":
                    fail += 1
                img_dl += res["img_new"]
                img_reuse += res["img_reuse"]
                if res["stroke"] is True:
                    stroke_ok += 1
                elif res["stroke"] is False:
                    stroke_miss += 1
                if workers > 1 and (done % 20 == 0 or done == len(pending)):
                    logger.info(f"进度 {done}/{len(pending)}")

    if args.render or args.only_render or args.only_strokes:
        assets_dir = work / ASSETS_DIRNAME
        wrote = []
        if detail:
            wrote = write_detail_assets(assets_dir, None if args.no_strokes else vendor_js)
        elif not args.inline:
            wrote = write_assets(assets_dir, None if args.no_strokes else vendor_js)
        if not args.inline:
            logger.info(f"公共资源 {ASSETS_DIRNAME}/：" + ("、".join(wrote) if wrote else "已是最新，无需重写"))
        if detail:
            write_detail_page(work)
            write_index_page(work)
        fixed_n = repair_svg_dir(work / IMAGES_DIRNAME)
        if fixed_n:
            logger.info(f"已修复 {fixed_n} 个字形图的 XML 声明")

        records, rendered, failed = [], 0, 0
        sheets_n = sheet_cells = singles_n = 0
        for p in targets:
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                word = data.get("word") or ""
                cp = code_of(word) if word else p.stem.upper()
                blocks = {}
                blocks.update(split_field(data.get("explanation", "")))
                blocks.update(split_field(data.get("more", "")))
                if "基本解释" not in blocks:
                    blocks["基本解释"] = (data.get("explanation") or "").strip()
                if "详细解释" not in blocks:
                    blocks["详细解释"] = (data.get("more") or "").strip()
                apply_glyph_filter(blocks)      # 字源字形栏只留「字源演变」一组

                stroke_payload = None
                if not args.no_strokes:
                    stroke_payload = load_stroke_data(word, stroke_dir, data)

                if merge and word:
                    for label, key in SECTION_KEYS:
                        t = blocks.get(label, "")
                        if not t or IMG_TOKEN not in t:
                            continue
                        t2, ns, nc, ng = merge_section_images(
                            t, key, cp, work, src_dir, sess,
                            cache=not args.remote_images,
                            precision=max(0, args.svg_precision),
                            localize=not args.remote_images)
                        blocks[label] = t2
                        sheets_n += ns
                        sheet_cells += nc
                        singles_n += ng
                elif img_dir:
                    for k, v in list(blocks.items()):
                        blocks[k] = _localize_tokens(v, img_dir)[0]

                if detail:
                    rec = export_char_data(p, blocks, work, stroke_payload)
                    if rec:
                        records.append(rec)
                        if args.data_js:
                            js_text = (work / DATA_DIRNAME / (rec["cp"] + ".json")).read_text(encoding="utf-8")
                            (work / DATA_DIRNAME / (rec["cp"] + ".js")).write_text(
                                "window.__HD__=" + js_text + ";", encoding="utf-8")
                else:
                    render_page(p, stroke_cache_dir=None if args.no_strokes else stroke_dir,
                                vendor_js=vendor_js, img_dir=img_dir,
                                assets_dir=assets_dir, inline=args.inline)
                rendered += 1
            except Exception as e:
                logger.warning(f"{p.name} 处理失败：{e}")
                failed += 1

        if detail:
            write_index(work, records)
            logger.info(f"已生成 1 个 {DETAIL_NAME} 与 {len(records)} 份 {DATA_DIRNAME}/ 数据"
                        + ("（另存 .js 影子）" if args.data_js else "")
                        + (f"；合并字形图 {sheets_n} 张 / {sheet_cells} 格 / 单图 {singles_n} 张"
                           if merge else ""))
        else:
            logger.info(f"已生成 {rendered} 个单字 html"
                        + ("（单文件模式：CSS/JS/播放库内嵌）" if args.inline
                           else f"（公共 CSS/JS/播放库外链到 {ASSETS_DIRNAME}/）"))
        if failed:
            logger.warning(f"有 {failed} 个文件处理失败")

        if not args.no_prune_images:
            rep = prune_site_images(work, scan_html=not detail)
            for dname, (keep_n, drop_n, bak) in rep.items():
                if keep_n or drop_n:
                    logger.info(f"图片清理 {dname}/：保留 {keep_n}，删除 {drop_n}"
                                + (f"（原目录已备份为 {bak}/）" if bak else ""))

    logger.info(f"完成：更新 {ok}，跳过 {skip}，失败 {fail}"
                + ("" if args.no_strokes else f"；笔顺有数据 {stroke_ok}，无数据 {stroke_miss}")
                + (f"；字形图新下载 {img_dl} 张，复用本地 {img_reuse} 张"
                   if (img_dl or img_reuse) else ""))


if __name__ == "__main__":
    main()
