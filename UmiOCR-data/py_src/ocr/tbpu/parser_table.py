# 排版解析-表格

from statistics import median

from .parser_multi_para import MultiPara
from .parser_tools.line_preprocessing import linePreprocessing  # 行预处理
from .parser_tools.paragraph_parse import word_separator  # 上下句间隔符
from .parser_tools.table_parse import parseTables, toMarkdown  # 表格结构重建


class Table(MultiPara):
    def __init__(self):
        super().__init__()
        self.tbpuName = "排版解析-表格"

    # 为同一行内相邻的文本块设置结尾分隔符
    def set_row_end(self, textBlocks, group):
        boxes = [textBlocks[i]["normalized_bbox"] for i in group]
        h = max(median([b[3] - b[1] for b in boxes]), 1)  # 行高
        for k, i in enumerate(group):
            tb = textBlocks[i]
            if k == len(group) - 1:  # 行末
                tb["end"] = "\n"
                continue
            gap = boxes[k + 1][0] - boxes[k][2]  # 与右侧块的水平间距
            if gap > h:  # 间距很大，视为不同单元格，补空格
                tb["end"] = " "
            else:  # 间距很小，同一句话被切分
                letter1 = tb["text"][-1]
                letter2 = textBlocks[group[k + 1]]["text"][0]
                tb["end"] = word_separator(letter1, letter2)

    # 把一张表的所有行合并成一个 Markdown 表格文块
    def get_table_block(self, textBlocks, groups, table):
        xMin = yMin = float("inf")
        xMax = yMax = float("-inf")
        scores = []
        froms = set()
        origin = []  # 合并前的原始文块，留给PDF输出按原坐标写字
        rows = sorted(set(table["rowIndexes"]) | set(table.get("extraRows", [])))
        for r in rows:
            for i in groups[r]:
                tb = textBlocks[i]
                for x, y in tb["box"]:  # 用原始 box ，避免旋转后坐标系不一致
                    xMin, xMax = min(xMin, x), max(xMax, x)
                    yMin, yMax = min(yMin, y), max(yMax, y)
                if "score" in tb:
                    scores.append(tb["score"])
                froms.add(tb.get("from"))
                del tb["normalized_bbox"]
                origin.append(tb)
        block = {
            "box": [[xMin, yMin], [xMax, yMin], [xMax, yMax], [xMin, yMax]],
            "score": sum(scores) / len(scores) if scores else 1.0,
            "text": toMarkdown(table["header"], table["rows"]),
            "end": "\n",
            "origin": origin,
        }
        if froms == {"text"}:  # 全部来自直接提取的文本，保留来源标记
            block["from"] = "text"
        return block

    def run(self, textBlocks):
        textBlocks = [tb for tb in textBlocks if tb.get("text")]  # 过滤空文本块
        if not textBlocks:
            return []  # 没有文字，后面的预处理也就不用走了
        # 表格里单字块很常见（坐标表、数字表），宽 16 高 27 也会被当成竖排，
        # 所以这里用更严的宽高比，只有明显竖长的块才按竖排估角度。
        textBlocks = linePreprocessing(textBlocks, minVerticalRatio=2.0)  # 预处理
        # 用标准化包围盒分析行列结构
        result = parseTables([(tb["normalized_bbox"], tb["text"]) for tb in textBlocks])
        if not result:
            # 没有识别出表格结构，退化为「多栏-按自然段换行」，普通版面不受影响
            return super().run(textBlocks)
        groups = result["groups"]  # 行分组
        starts = {}  # 表格首行下标 -> 表格
        tableRows = set()  # 所有属于表格的行下标
        for table in result["tables"]:
            starts[table["rowIndexes"][0]] = table
            tableRows.update(table["rowIndexes"])
            tableRows.update(table.get("extraRows", []))  # 并入单元格的续行
        # 按行顺序输出：每张表在它自己的位置合并为一个文块，其余行原样保留
        newBlocks = []
        for r, group in enumerate(groups):
            if r in starts:
                newBlocks.append(self.get_table_block(textBlocks, groups, starts[r]))
                continue
            if r in tableRows:
                continue
            self.set_row_end(textBlocks, group)
            for i in group:
                tb = textBlocks[i]
                del tb["normalized_bbox"]
                newBlocks.append(tb)
        return newBlocks
