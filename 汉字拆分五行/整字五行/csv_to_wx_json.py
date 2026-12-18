#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从「整字五行」结果 CSV 生成体积最小的 JSON（汉字 -> 五行）。

默认输出「按五行分组的紧凑格式」：每个五行一个键，值是该行的全部汉字拼成的一个字符串。
一个字只占 3 字节，整份文件通常只有几十 KB，比「一字一条」的对象小一个量级。

用法：
    python csv_to_wx_json.py                                  # 读默认 CSV，写默认 JSON
    python csv_to_wx_json.py --csv 结果.csv --out 五行.json
    python csv_to_wx_json.py --include-pending                 # 连「待定」也一起导出
    python csv_to_wx_json.py --format map                      # 改为「一字一条」的对象形式
    python csv_to_wx_json.py --js WX                           # 另存 window.WX = {...} 的 .js 影子

输出示例（compact，默认）：
    {"木":"一丁七万丈三上下…","火":"…","土":"…","金":"…","水":"…"}

输出示例（map）：
    {"一":"水","丁":"火","丂":"土","万":"土"}
"""

import argparse
import csv
import json
import os
import sys

# 五行标准顺序，输出时键按此排列，保证多次运行结果一致
WX_ORDER = ["木", "火", "土", "金", "水"]
PENDING = "待定"
VALID = set(WX_ORDER)


def read_csv(path, include_pending=False):
    """读取 CSV，返回 [(字, 五行), ...]（按文件顺序即码点顺序）与统计信息。"""
    pairs = []
    seen = set()
    stat = {"total": 0, "dup": 0, "bad_wx": 0, "pending": 0, "ok": 0}
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        need = {"汉字", "五行"}
        if not need.issubset(set(reader.fieldnames or [])):
            raise SystemExit("CSV 缺少必需列：%s（实际列：%s）"
                             % ("/".join(sorted(need)), reader.fieldnames))
        for row in reader:
            ch = (row.get("汉字") or "").strip()
            wx = (row.get("五行") or "").strip()
            if not ch:
                continue
            stat["total"] += 1
            if ch in seen:                      # 同字多次出现，只取第一次
                stat["dup"] += 1
                continue
            if wx == PENDING:
                stat["pending"] += 1
                if not include_pending:
                    continue
            elif wx not in VALID:               # 非法值不写进结果，避免污染
                stat["bad_wx"] += 1
                continue
            seen.add(ch)
            pairs.append((ch, wx))
            stat["ok"] += 1
    return pairs, stat


def build_compact(pairs):
    """按五行分组：{"木":"字字字…", ...}，体积最小。"""
    groups = {wx: [] for wx in WX_ORDER}
    if any(wx == PENDING for _, wx in pairs):
        groups[PENDING] = []
    for ch, wx in pairs:
        groups.setdefault(wx, []).append(ch)
    data = {}
    for wx in WX_ORDER + ([PENDING] if PENDING in groups else []):
        if groups.get(wx):
            data[wx] = "".join(groups[wx])
    return data


def build_map(pairs):
    """一字一条：{"一":"水", ...}，便于直接按字取值。"""
    return {ch: wx for ch, wx in pairs}


def dump_min(obj):
    """最紧凑的序列化：不转义汉字、去掉所有可省空格、末尾不带换行。"""
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def write_text(path, text):
    d = os.path.dirname(os.path.abspath(path))
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    return len(text.encode("utf-8"))


def main(argv=None):
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description="从五行结果 CSV 生成体积最小的 JSON")
    ap.add_argument("--csv", default=os.path.join(here, "八卦五行", "整字五行_结果.csv"),
                    help="输入 CSV（需含「汉字」「五行」两列）")
    ap.add_argument("--out", default=None, help="输出 JSON 路径，默认与 CSV 同目录、名为 汉字五行.json")
    ap.add_argument("--format", choices=["compact", "map"], default="compact",
                    help="compact=按五行分组拼串（默认，最小）；map=一字一条")
    ap.add_argument("--include-pending", action="store_true",
                    help="把「待定」的字也导出（默认不导出，体积更小）")
    ap.add_argument("--js", default=None, metavar="VARNAME",
                    help="额外输出同名 .js，内容为 window.VARNAME = {...}（供本地双击直接用）")
    ap.add_argument("--quiet", action="store_true", help="不打印统计")
    args = ap.parse_args(argv)

    if not os.path.isfile(args.csv):
        raise SystemExit("找不到 CSV：%s" % args.csv)
    out_path = args.out or os.path.join(os.path.dirname(os.path.abspath(args.csv)), "汉字五行.json")

    pairs, stat = read_csv(args.csv, include_pending=args.include_pending)
    if not pairs:
        raise SystemExit("没有可导出的记录，请检查 CSV 的「汉字」「五行」两列。")

    data = build_compact(pairs) if args.format == "compact" else build_map(pairs)
    text = dump_min(data)
    size = write_text(out_path, text)

    js_path = None
    if args.js:
        var = args.js.strip() or "WX"
        js_path = os.path.splitext(out_path)[0] + ".js"
        js_size = write_text(js_path, "window.%s=%s;" % (var, text))
    else:
        js_size = 0

    # 对照：如果改成「一字一条」会有多大
    map_text = dump_min(build_map(pairs))

    if not args.quiet:
        n = len(data) if args.format == "map" else sum(len(v) for v in data.values())
        print("输入：%s" % args.csv)
        print("输出：%s" % out_path)
        print("格式：%s" % args.format)
        print("记录数：可导出 %d 字（待定跳过 %d，非法五行跳过 %d，重复 %d）"
              % (stat["ok"], 0 if args.include_pending else stat["pending"],
                 stat["bad_wx"], stat["dup"]))
        if args.format == "compact":
            for wx in list(data.keys()):
                print("  %s：%d 字" % (wx, len(data[wx])))
        print("JSON 体积：%.1f KB（%d 字节）" % (size / 1024.0, size))
        print("作为对照，一字一条格式为 %.1f KB"
              % (len(map_text.encode("utf-8")) / 1024.0))
        if js_path:
            print("JS 影子：%s（%.1f KB）" % (js_path, js_size / 1024.0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
