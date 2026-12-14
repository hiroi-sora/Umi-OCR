# =========================================
# ============ 表格结构重建 ===============
# =========================================

# 输入一组文本块（每块含包围盒与文本），尽力还原出表格的行列结构。
#
# OCR 引擎大多只返回「文本行」级别的包围盒，并不理解表格。但只要表格的
# 单元格之间留有可见的间隙，检测模型就会把每个单元格切分成独立的文本块，
# 于是「同一行的块纵坐标接近、同一列的块横向对齐」这一几何信息就足以
# 还原表格骨架——不需要额外的表格识别模型，也不需要图像处理。
#
# 处理流程：
#   1. 按纵坐标把文本块聚成“行”；
#   2. 行内按水平间距把相邻块合并成“单元格”（一个单元格的文字可能被切成多块）；
#   3. 统计各行的单元格数，取出现次数最多的值 K 作为列数；
#   4. 单元格数恰好为 K 的行即表格行，按出现顺序摊平成二维表。
#
# 已知局限（尽力而为，非完美还原）：
#   - 单元格中的文字换行后，第二行会落到另一“行”里，无法合并回上格；
#   - 跨列合并（colspan）的单元格会减少该行的单元格数，该行会被视为非表格行；
#   - 竖排（从上到下、从右到左）的表格不在支持范围内；
#   - 没有明显间隙的表格（单元格文字紧贴）无法切分，需依赖检测模型。

from statistics import median

from .paragraph_parse import word_separator  # 上下句间隔符

# 行聚类阈值：两块纵向重叠长度占较矮者高度的比例达到该值，视为同一行
ROW_OVERLAP_RATIO = 0.5
# 单元格合并阈值：行内相邻块的水平间距小于 行高 × 该比例 时，视为同一单元格
CELL_MERGE_RATIO = 0.6
# 表格成立所需的最小行列数
MIN_ROWS = 2  # 含表头
MIN_COLS = 2
# 正文（多栏排版）判别的中位字数阈值：
# 正文行是一整句或半句，文字普遍较长；表格单元格则普遍很短。
# 单元格文字的中位长度达到该值时，认为这是多栏正文而不是表格。
PROSE_MEDIAN_LENGTH = 14
# 判定正文所需的最少行数。行数太少（两行的小表格）不做此判别
PROSE_MIN_ROWS = 3


# 求中位数。空列表返回 0 。
def _median(values):
    values = list(values)
    return median(values) if values else 0.0


# 按纵坐标把文本块聚成行。返回 [ [下标...], ...] ，行内按 x 从左到右排序。
def group_rows(items):
    order = sorted(range(len(items)), key=lambda i: items[i][0][1])
    rows = []
    for i in order:
        box = items[i][0]
        if rows:
            row = rows[-1]
            top = min(items[j][0][1] for j in row)
            bottom = max(items[j][0][3] for j in row)
            overlap = min(bottom, box[3]) - max(top, box[1])
            low = min(bottom - top, box[3] - box[1])
            if low > 0 and overlap >= low * ROW_OVERLAP_RATIO:
                row.append(i)
                continue
        rows.append([i])
    for row in rows:
        row.sort(key=lambda j: items[j][0][0])
    return rows


# 把一行内的文本块按水平间距合并为单元格。返回 [ {"box":..., "text":...}, ... ]
def merge_cells(items, row):
    heights = [items[j][0][3] - items[j][0][1] for j in row]
    threshold = max(_median(heights) * CELL_MERGE_RATIO, 1.0)
    cells = []
    for j in row:  # row 已按 x 排序
        box, text = items[j]
        if cells and box[0] - cells[-1]["box"][2] <= threshold:
            cell = cells[-1]
            sep = word_separator(cell["text"][-1], text[0])
            cell["text"] += sep + text
            cell["box"] = (  # 扩展单元格包围盒
                cell["box"][0],
                min(cell["box"][1], box[1]),
                max(cell["box"][2], box[2]),
                max(cell["box"][3], box[3]),
            )
        else:
            cells.append({"box": tuple(box), "text": text})
    return cells


# 判断一组表格行是否其实是多栏正文（正文行被当成了单元格）
def is_prose_rows(cells):
    if len(cells) < PROSE_MIN_ROWS:
        return False
    lengths = [len(cell["text"]) for row in cells for cell in row]
    return median(lengths) >= PROSE_MEDIAN_LENGTH


# 从文本块列表重建表格。
# 参数 items ： [ ( (x0, y0, x1, y1), "文本" ), ... ]
# 返回： None（不像表格） 或 字典：
#   "header": 表头各单元格的文本
#   "rows":   数据行各单元格的文本，二层列表
#   "groups": 行分组（每个元素为属于该行的块下标列表）
#   "table":  属于表格的行下标列表
#   "cells":  表格行的单元格列表（含包围盒），与 "table" 一一对应
def parseTable(items):
    # 过滤空文本块，并记录其下标，使返回值中的下标仍指向传入的原始列表
    indexes = [i for i, item in enumerate(items) if item[1]]
    items = [(tuple(items[i][0]), items[i][1]) for i in indexes]
    if len(items) < MIN_ROWS * MIN_COLS:
        return None
    groups = group_rows(items)
    rows_cells = [merge_cells(items, row) for row in groups]
    # 取出现次数最多的单元格数作为列数；次数相同时取较大的列数
    counts = [len(cells) for cells in rows_cells]
    col_count, row_count = 0, 0
    for k in set(counts):
        if k < MIN_COLS:
            continue
        n = counts.count(k)
        if n > row_count or (n == row_count and k > col_count):
            col_count, row_count = k, n
    if col_count < MIN_COLS or row_count < MIN_ROWS:
        return None
    # 单元格数恰好为 K 的行即表格行
    table_indexes = [i for i, cells in enumerate(rows_cells) if len(cells) == col_count]
    if len(table_indexes) < MIN_ROWS:
        return None
    table_cells = [rows_cells[i] for i in table_indexes]
    if is_prose_rows(table_cells):
        return None  # 多栏正文，不是表格
    return {
        "header": [cell["text"] for cell in table_cells[0]],
        "rows": [[cell["text"] for cell in cells] for cells in table_cells[1:]],
        "groups": [[indexes[j] for j in row] for row in groups],  # 转为原始下标
        "table": table_indexes,
        "cells": table_cells,
    }


# 转义 Markdown 表格单元格中的特殊字符
def _escapeCell(text):
    return text.replace("|", "\\|").replace("\n", " ").strip()


# 拼接为 Markdown 表格
def toMarkdown(header, rows):
    out = ["| " + " | ".join(_escapeCell(t) for t in header) + " |"]
    out.append("| " + " | ".join(["---"] * len(header)) + " |")
    for row in rows:
        out.append("| " + " | ".join(_escapeCell(t) for t in row) + " |")
    return "\n".join(out)
