# 从data中提取、拼接文本
def getDataText(data):
    textOut = ""
    l = len(data) - 1
    for i, tb in enumerate(data):
        textOut += tb["text"]
        if i < l:
            textOut += tb["end"]
    return textOut


# 取出需要写进PDF文字层的文块。
# 表格方案会把整张表合并成一个多行文块（text 是 Markdown），透明文字层
# 没法按单行落回原位置，这里换成合并前的原始文块，让每格文字各归各位。
def getPdfTextBlocks(data):
    blocks = []
    for tb in data:
        origin = tb.get("origin")
        if origin:
            blocks.extend(origin)
        else:
            blocks.append(tb)
    return blocks


# 去掉只在内部使用的字段（目前是表格合并前的 origin），用于 json 输出和接口返回。
def getPublicData(data):
    return [{k: v for k, v in tb.items() if k != "origin"} for tb in data]
