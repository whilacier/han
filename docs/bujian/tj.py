#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import json
import os
import sys

try:
    from strokes import strokes
except ImportError:
    print("错误：未安装 strokes 库。请运行 'pip install strokes' 安装。")
    sys.exit(1)

def get_radical_strokes(radical):
    """
    使用 strokes 库获取部首的笔画数。
    参数 radical: 部首字符串（通常为单个汉字）
    返回: int 笔画数，若获取失败则返回 0
    """
    if not radical:
        return 0
    try:
        # strokes() 返回一个列表，每个元素对应输入字符串中每个字的笔画数
        result = strokes(radical)
        if result and isinstance(result, list) and len(result) > 0:
            # 若部首是单个字，直接取第一个值
            return result[0]
        else:
            print(f"警告：无法获取 '{radical}' 的笔画数，返回 0")
            return 0
    except Exception as e:
        print(f"警告：计算 '{radical}' 笔画数时发生异常: {e}，返回 0")
        return 0

def generate_index(directory='.'):
    """
    遍历 directory 下所有 .json 文件：
    - 部首名 = 文件名（不含 .json 扩展名）
    - 部首笔画数 = 使用 strokes 库计算
    - 汉字数量 = 文件内 JSON 数组的长度
    生成 index.json
    """
    index_data = []
    # 获取目录下所有 .json 文件，并按文件名排序
    json_files = sorted([f for f in os.listdir(directory) if f.endswith('.json')])

    if not json_files:
        print(f"警告：目录 '{directory}' 中没有 .json 文件。")
        return

    for filename in json_files:
        filepath = os.path.join(directory, filename)
        try:
            with open(filepath, 'r', encoding='utf-8') as f:
                content = json.load(f)
        except json.JSONDecodeError as e:
            print(f"警告：文件 {filepath} JSON 解析失败，跳过。错误: {e}")
            continue
        except Exception as e:
            print(f"警告：无法读取文件 {filepath}，跳过。错误: {e}")
            continue

        if not isinstance(content, list):
            print(f"警告：文件 {filename} 内容不是数组，跳过。")
            continue

        radical = os.path.splitext(filename)[0]  # 部首名 = 文件名
        strokes_count = get_radical_strokes(radical)
        count = len(content)

        index_data.append({
            "radical": radical,
            "strokes": strokes_count,
            "count": count
        })

    # 按笔画数升序，笔画相同则按部首名排序
    index_data.sort(key=lambda x: (x['strokes'], x['radical']))

    # 写入 index.json
    output_path = os.path.join(directory, 'index.json')
    try:
        with open(output_path, 'w', encoding='utf-8') as f:
            json.dump(index_data, f, ensure_ascii=False, indent=2)
        print(f"成功生成 {output_path}，共 {len(index_data)} 个部首记录。")
    except Exception as e:
        print(f"错误：写入 {output_path} 失败: {e}")
        sys.exit(1)

if __name__ == '__main__':
    target_dir = sys.argv[1] if len(sys.argv) > 1 else '.'
    generate_index(target_dir)