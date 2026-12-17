import json
from collections import defaultdict

def split_by_strokes(input_file, output_prefix='bihua'):
    # 读取原始 JSON
    with open(input_file, 'r', encoding='utf-8') as f:
        data = json.load(f)

    # 按笔画数分组
    groups = defaultdict(list)
    for item in data:
        strokes = item.get('strokes')
        if strokes is not None:
            try:
                strokes_int = int(strokes)
            except (ValueError, TypeError):
                continue  # 忽略非数字笔画
            # 只保留需要的字段
            new_item = {
                "word": item.get("word"),
                "oldword": item.get("oldword"),
                "strokes": item.get("strokes"),
                "pinyin": item.get("pinyin"),
                "radicals": item.get("radicals")
            }
            groups[strokes_int].append(new_item)

    # 分别写入文件
    for strokes_int, items in groups.items():
        filename = f'{output_prefix}{strokes_int}.json'
        with open(filename, 'w', encoding='utf-8') as f:
            json.dump(items, f, ensure_ascii=False, indent=2)
        print(f'生成 {filename}，包含 {len(items)} 个字')

if __name__ == '__main__':
    split_by_strokes('word.json')