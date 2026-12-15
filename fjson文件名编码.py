import os
import unicodedata

# 需要处理的目录列表
DIRS = ['bushou', 'bujian', 'hanzi']

def char_to_hex(char):
    """返回单个字符的 Unicode 码点（十六进制大写字符串）"""
    cp = ord(char)
    # 对于超过 BMP 的字符，cp 可能大于 0xFFFF，直接转 hex
    return format(cp, 'X')

def main():
    for dir_name in DIRS:
        if not os.path.isdir(dir_name):
            print(f"⚠️ 目录不存在: {dir_name}，跳过")
            continue

        for filename in os.listdir(dir_name):
            # 跳过索引文件和目录
            if filename == 'index.json' or not filename.endswith('.json'):
                continue

            # 提取基础名（不含扩展名）作为原始字符
            base = filename[:-5]  # 去掉 ".json"
            if len(base) != 1:
                # 如果文件名不是单个字符，跳过（理论上都是单字符）
                print(f"⚠️ 跳过非单字符文件: {filename}")
                continue

            char = base
            hex_code = char_to_hex(char)
            new_name = f"{hex_code}.json"

            old_path = os.path.join(dir_name, filename)
            new_path = os.path.join(dir_name, new_name)

            # 如果目标文件已存在，给出警告并跳过（避免覆盖）
            if os.path.exists(new_path):
                print(f"⚠️ 目标文件 {new_name} 已存在于 {dir_name}，跳过 {filename}")
                continue

            os.rename(old_path, new_path)
            print(f"✅ 重命名: {dir_name}/{filename} → {new_name}")

if __name__ == '__main__':
    main()