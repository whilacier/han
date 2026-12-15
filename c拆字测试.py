from hanzipy.decomposer import HanziDecomposer

# 1. 先创建实例
decomposer = HanziDecomposer()

# 2. 然后才能调用方法
result = decomposer.decompose("脚")
print(result)