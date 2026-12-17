import json
from collections import defaultdict

def split_by_components(input_file, output_dir='.'):
    # 读取原始 JSON
    with open(input_file, 'r', encoding='utf-8') as f:
        data = json.load(f)

    # 按部件分组
    groups = defaultdict(list)
    for item in data:
        components = item.get('components')
        if not components or not isinstance(components, list):
            continue
        # 只保留需要的字段
        new_item = {
            "word": item.get("word"),
            "oldword": item.get("oldword"),
            "strokes": item.get("strokes"),
            "pinyin": item.get("pinyin"),
            "radicals": item.get("radicals")
        }
        for comp in components:
            groups[comp].append(new_item)

    # 分别写入文件，按 strokes 排序（转为整数）
    for comp, items in groups.items():
        # 按 strokes 排序，若缺失则放在最后（默认排最后可设置 key 返回大数）
        items_sorted = sorted(
            items,
            key=lambda x: int(x.get('strokes', 0)) if x.get('strokes', '').isdigit() else 9999
        )
        filename = f"{output_dir}/{comp}.json"
        with open(filename, 'w', encoding='utf-8') as f:
            json.dump(items_sorted, f, ensure_ascii=False, indent=2)
        print(f'生成 {filename}，包含 {len(items_sorted)} 个字')

if __name__ == '__main__':
    split_by_components('word.json')