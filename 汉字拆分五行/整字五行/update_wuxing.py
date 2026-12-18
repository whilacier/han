#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
update_wuxing.py —— 从 CSV 读取汉字整字五行，写入 data 目录下的码点文件。

用法:
  python update_wuxing.py                              # 默认读 八卦五行/整字五行_结果.csv，写 ./data
  python update_wuxing.py --dir 示例站点/data
  python update_wuxing.py --dir data --dry-run          # 只看结果，不改文件
  python update_wuxing.py --dir data --backup           # 改前把整个 data 目录备份为 data.bak
  python update_wuxing.py --dir data --skip-pending     # 待定字不写入
  python update_wuxing.py --dir data --no-js            # 不同步 .js 影子文件

说明:
  - CSV 列顺序为 码点,汉字,五行,卦,依据；首列码点不带 U+ 前缀，也兼容 4~6 位十六进制。
  - 码点文件按文件名（4~6 位十六进制码点）优先匹配，匹配不到再用文件里的 word 字段按汉字匹配。
  - 只在 JSON 对象里新增一个字段（默认 wuxing），插入位置紧跟 code（旧格式紧跟 components），
    原有键名、键序、键值一律不改。
  - 同名 .js 影子文件（window.__XX__={...};）默认一并同步，保持两种打开方式一致。
  - 每个文件只读一次；内容没有变化就不重写，重复运行不产生多余 IO。
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import shutil
import sys
import tempfile
from collections import OrderedDict

CP_RE = re.compile(r"^([0-9A-Fa-f]{4,6})$")
WX_VALUES = ("木", "火", "土", "金", "水")
PENDING = "待定"
# 新字段的插入锚点：紧跟这些键之后
ANCHORS = ("code", "components", "word")


def norm_cp(s):
    """把码点统一成不带前缀的大写十六进制，如 'U+4e00' -> '4E00'。"""
    s = (s or "").strip().upper()
    for p in ("U+", "0X"):
        if s.startswith(p):
            s = s[len(p):]
    return s


def read_text(path):
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def write_text(path, text):
    """原子写入，UTF-8 无 BOM，不加尾部换行。"""
    d = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(dir=d, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def load_csv(path):
    """读 CSV，返回 码点->五行、汉字->五行 两张表与统计。"""
    cp_map, char_map = {}, {}
    stat = {"total": 0, "pending": 0, "bad": 0, "empty": 0}
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        rd = csv.reader(f)
        try:
            header = next(rd)
        except StopIteration:
            raise SystemExit("CSV 为空: %s" % path)
        wx_idx = next((i for i, c in enumerate(header) if "五行" in c), None)
        if wx_idx is None:
            raise SystemExit("CSV 里找不到「五行」列，表头为: %s" % ",".join(header))
        cp_idx = next((i for i, c in enumerate(header) if "码" in c), 0)
        char_idx = next(
            (i for i, c in enumerate(header) if "汉" in c or "漢" in c or c.strip() == "字"), 1)

        for row in rd:
            if not row or len(row) <= wx_idx:
                continue
            stat["total"] += 1
            wx = row[wx_idx].strip()
            if wx == "":
                stat["empty"] += 1
                continue
            if wx not in WX_VALUES and wx != PENDING:
                stat["bad"] += 1
                continue
            if wx == PENDING:
                stat["pending"] += 1
            cp = norm_cp(row[cp_idx]) if len(row) > cp_idx else ""
            ch = row[char_idx].strip() if len(row) > char_idx else ""
            if cp:
                cp_map[cp] = wx
            if ch:
                char_map[ch] = wx
    return cp_map, char_map, stat


def with_field(d, field, value):
    """返回 (新字典, 是否改动)。保留原键序，把 field 插到锚点之后。"""
    if field in d and d[field] == value:
        return d, False
    out = OrderedDict()
    if field in d:
        anchor = field
    else:
        anchor = next((a for a in ANCHORS if a in d), None)
    placed = False
    for k, v in d.items():
        if k == field:
            out[field] = value
            placed = True
            continue
        out[k] = v
        if not placed and k == anchor:
            out[field] = value
            placed = True
    if not placed:
        out[field] = value
    return out, True


def split_js(raw):
    """拆出 JS 影子文件的前缀、JSON 主体、后缀。"""
    i, j = raw.find("{"), raw.rfind("}")
    if i < 0 or j < i:
        return None
    return raw[:i], raw[i:j + 1], raw[j + 1:]


def load_doc(path, is_js):
    """读并解析一个码点文件，返回 (raw, prefix, suffix, dict) 或 None。"""
    try:
        raw = read_text(path)
    except OSError:
        return None
    if is_js:
        parts = split_js(raw)
        if parts is None:
            return None
        prefix, body, suffix = parts
    else:
        prefix, body, suffix = "", raw, ""
    try:
        d = json.loads(body)
    except ValueError:
        return None
    if not isinstance(d, dict):
        return None
    return raw, prefix, suffix, d


def collect(dirpath):
    """收集目录下的码点文件，按码点归组。"""
    entries, others = {}, []
    for name in sorted(os.listdir(dirpath)):
        stem, ext = os.path.splitext(name)
        ext = ext.lower()
        if ext not in (".json", ".js"):
            continue
        m = CP_RE.match(stem)
        if not m:
            others.append(name)
            continue
        entries.setdefault(m.group(1).upper(), {})[ext[1:]] = os.path.join(dirpath, name)
    return entries, others


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="从 CSV 读取汉字五行，写入 data 目录下的码点文件",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--dir", default="data", help="码点文件所在目录（默认 ./data）")
    ap.add_argument("--csv", default=os.path.join("八卦五行", "整字五行_结果.csv"),
                    help="五行 CSV 路径（默认 八卦五行/整字五行_结果.csv）")
    ap.add_argument("--field", default="wuxing", help="要写入的字段名（默认 wuxing）")
    ap.add_argument("--no-js", action="store_true", help="只处理 .json，不同步 .js 影子文件")
    ap.add_argument("--skip-pending", action="store_true", help="五行=待定 的字不写入")
    ap.add_argument("--dry-run", action="store_true", help="只统计，不写文件")
    ap.add_argument("--backup", action="store_true", help="运行前把整个目录备份为 <目录>.bak")
    ap.add_argument("--report", default=None, help="把未命中 CSV 的字写入指定文件")
    ap.add_argument("--quiet", action="store_true", help="只输出汇总")
    args = ap.parse_args(argv)

    dirpath = args.dir
    if not os.path.isdir(dirpath):
        raise SystemExit("目录不存在: %s" % dirpath)
    if not os.path.isfile(args.csv):
        raise SystemExit("CSV 不存在: %s" % args.csv)

    cp_map, char_map, cstat = load_csv(args.csv)

    if args.backup and not args.dry_run:
        bak = dirpath.rstrip("/\\") + ".bak"
        if os.path.exists(bak):
            print("[备份] 已存在，跳过: %s" % bak)
        else:
            shutil.copytree(dirpath, bak)
            print("[备份] %s -> %s" % (dirpath, bak))

    entries, others = collect(dirpath)
    sync_js = not args.no_js

    n_file = n_update = n_same = n_bad = 0
    n_miss = n_pend = 0
    miss = []

    for cp in sorted(entries):
        e = entries[cp]

        # 同一文件只读一次：json 必读，js 仅在需要同步或需要借它取 word 时读
        docs = {}
        jd = load_doc(e["json"], False) if "json" in e else None
        if jd:
            docs["json"] = jd
        if "js" in e and (sync_js or jd is None):
            sd = load_doc(e["js"], True)
            if sd:
                docs["js"] = sd

        word = None
        for k in ("json", "js"):
            if k in docs and docs[k][3].get("word"):
                word = docs[k][3]["word"]
                break

        value = cp_map.get(cp)
        hit_by = "码点"
        if value is None and word:
            value = char_map.get(word)
            hit_by = "汉字"

        targets = [k for k in ("json", "js") if k in docs]
        n_file += len(targets)

        if value is None:
            n_miss += 1
            miss.append((cp, word or "?"))
            continue
        if value == PENDING and args.skip_pending:
            n_pend += 1
            continue

        for k in targets:
            raw, prefix, suffix, d = docs[k]
            new, changed = with_field(d, args.field, value)
            if not changed:
                n_same += 1
                status = "same"
            else:
                text = prefix + json.dumps(new, ensure_ascii=False) + suffix
                if text == raw:
                    n_same += 1
                    status = "same"
                else:
                    status = "updated"
                    n_update += 1
                    if not args.dry_run:
                        write_text(e[k], text)
            if not args.quiet:
                tag = {"updated": "写入", "same": "已有", "bad": "异常"}[status]
                print("[%s] %-16s %s=%s（按%s匹配）"
                      % (tag, os.path.basename(e[k]), args.field, value, hit_by))

    if args.report:
        with open(args.report, "w", encoding="utf-8") as f:
            f.write("# 未命中 CSV 的码点\n")
            for cp, w in miss:
                f.write("%s\t%s\n" % (cp, w))
        print("[清单] 未命中 %d 条 -> %s" % (len(miss), args.report))

    print("")
    print("扫描目录 : %s" % os.path.abspath(dirpath))
    print("CSV      : %s" % os.path.abspath(args.csv))
    print("CSV 条目 : %d 条（五行=待定 %d 条，取值非法 %d 条，空值 %d 条）"
          % (cstat["total"], cstat["pending"], cstat["bad"], cstat["empty"]))
    line = "码点文件 : %d 个" % n_file
    if others:
        line += "，跳过非单字文件 %d 个（%s）" % (len(others), "、".join(others[:3]))
    print(line)
    print("已写入   : %d 个" % n_update)
    print("已是最新 : %d 个" % n_same)
    if n_pend:
        print("跳过待定 : %d 个" % n_pend)
    if n_miss:
        print("未命中   : %d 个字在 CSV 里查不到" % n_miss)
    if n_bad:
        print("解析异常 : %d 个" % n_bad)
    if args.dry_run:
        print("（--dry-run：未改动任何文件）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
