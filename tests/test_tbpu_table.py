# -*- coding: utf-8 -*-
"""表格排版解析（tbpu.parser_table）的确定性测试。

不依赖 OCR 引擎、Qt 与第三方库，直接构造文本块包围盒即可运行：

    python tests/test_tbpu_table.py
    # 或
    python -m unittest discover -s tests

测试覆盖：
- 有框线 / 无框线的常规网格；
- 右对齐数值列（每格左边缘不一致）；
- 同一单元格的文字被检测器切成多块；
- 表格上方的标题行、与列位置对不上的页眉行；
- 同页两张列数相同的表格，中间夹着正文；
- Markdown 特殊字符转义；
- 多栏正文不会被误判成表格（退化路径）；
- 空输入、单块、单列等异常输入。
"""

import os
import sys
import types
import unittest

# 把 py_src 加入搜索路径，并伪造 umi_log，使 tbpu 包可在纯 Python 下导入
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "UmiOCR-data", "py_src"))
if "umi_log" not in sys.modules:
    _fake = types.ModuleType("umi_log")

    class _Logger:
        def debug(self, *a, **k):
            pass

        info = warning = error = debug

    _fake.logger = _Logger()
    sys.modules["umi_log"] = _fake

from ocr.tbpu import getParser  # noqa: E402
from ocr.tbpu.parser_tools.table_parse import parseTables, toMarkdown  # noqa: E402


def tb(x0, y0, x1, y1, text):
    """构造一个 Umi-OCR 文本块。"""
    return {
        "box": [[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
        "score": 0.9,
        "text": text,
    }


def items_of(blocks):
    """把文本块转为 parseTables 需要的 (bbox, text) 列表。"""
    boxes = []
    for b in blocks:
        xs = [p[0] for p in b["box"]]
        ys = [p[1] for p in b["box"]]
        boxes.append(((min(xs), min(ys), max(xs), max(ys)), b["text"]))
    return boxes


def result_text(blocks):
    """按 Umi-OCR 的规则拼接文本块（与 ocr/output/tools.py 一致）。"""
    out = ""
    for i, b in enumerate(blocks):
        out += b["text"]
        if i < len(blocks) - 1:
            out += b["end"]
    return out


# 4 列 × 4 行的常规表格（含表头），每格高 40 ，列宽固定
GRID = [
    ["城市", "销量", "同比", "负责人"],
    ["北京", "1280", "12%", "张三"],
    ["上海", "1093", "8%", "李四"],
    ["广州", "874", "-2%", "王五"],
]
COL_X = [30, 180, 330, 450]


def grid_blocks(rows=GRID, row_h=40, gaps=None):
    """按网格布局生成文本块。gaps 可指定每列的单元格宽度（用于右对齐等场景）。"""
    blocks = []
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            width = 60 if gaps is None else gaps[r][c]
            x = COL_X[c]
            blocks.append(tb(x, 100 + r * row_h, x + width, 100 + r * row_h + 30, text))
    return blocks


# 两列布局的表格数据，供「两张表同页」类用例复用
TABLE_A = [["城市", "销量"], ["北京", "1280"], ["上海", "1093"]]
TABLE_B = [["型号", "功率"], ["A-100", "120W"], ["B-200", "250W"]]


def two_tables_blocks():
    """表 A（y=100 起）+ 一行正文（y=220）+ 表 B（y=260 起）。"""
    blocks = []
    for r, row in enumerate(TABLE_A):
        y = 100 + r * 40
        blocks.append(tb(30, y, 90, y + 30, row[0]))
        blocks.append(tb(200, y, 260, y + 30, row[1]))
    blocks.append(tb(30, 220, 400, 250, "下表是另一组数据"))
    for r, row in enumerate(TABLE_B):
        y = 260 + r * 40
        blocks.append(tb(30, y, 90, y + 30, row[0]))
        blocks.append(tb(200, y, 260, y + 30, row[1]))
    return blocks


class TestParseTables(unittest.TestCase):
    def test_grid(self):
        """常规网格：表头 + 3 行数据。"""
        res = parseTables(items_of(grid_blocks()))
        self.assertIsNotNone(res)
        self.assertEqual(len(res["tables"]), 1)
        table = res["tables"][0]
        self.assertEqual(table["header"], ["城市", "销量", "同比", "负责人"])
        self.assertEqual(len(table["rows"]), 3)
        self.assertEqual(table["rows"][2], ["广州", "874", "-2%", "王五"])
        self.assertEqual(
            toMarkdown(table["header"], table["rows"]),
            "| 城市 | 销量 | 同比 | 负责人 |\n"
            "| --- | --- | --- | --- |\n"
            "| 北京 | 1280 | 12% | 张三 |\n"
            "| 上海 | 1093 | 8% | 李四 |\n"
            "| 广州 | 874 | -2% | 王五 |",
        )
        # 行分组覆盖全部块
        self.assertEqual(sorted(sum(res["groups"], [])), list(range(16)))
        self.assertEqual(table["rowIndexes"], [0, 1, 2, 3])

    def test_right_aligned_column(self):
        """右对齐的数值列：左边缘逐行不同，仍应按列顺序对齐。"""
        rows = [
            ["项目", "金额"],
            ["A", "1,234,567"],
            ["B", "890"],
            ["C", "98,765"],
        ]
        gaps = [[60, 90], [60, 100], [60, 50], [60, 80]]
        # 数值列右对齐：左边缘 = 列右边界 - 文本宽度
        blocks = []
        for r, row in enumerate(rows):
            blocks.append(
                tb(COL_X[0], 100 + r * 40, COL_X[0] + 60, 130 + r * 40, row[0])
            )
            right = COL_X[1] + 120
            w = gaps[r][1]
            blocks.append(tb(right - w, 100 + r * 40, right, 130 + r * 40, row[1]))
        res = parseTables(items_of(blocks))
        self.assertIsNotNone(res)
        table = res["tables"][0]
        self.assertEqual(table["header"], ["项目", "金额"])
        self.assertEqual(
            table["rows"], [["A", "1,234,567"], ["B", "890"], ["C", "98,765"]]
        )

    def test_cell_split_into_two_blocks(self):
        """同一单元格的文字被切成两块（间距小于行高的 0.6 倍），应合并为一格。"""
        blocks = [
            tb(30, 100, 90, 130, "销售额"),
            tb(96, 100, 160, 130, "万元"),  # 与上一块间距 6
            tb(240, 100, 300, 130, "负责人"),
            tb(30, 140, 90, 170, "北京"),
            tb(240, 140, 300, 170, "张三"),
        ]
        res = parseTables(items_of(blocks))
        self.assertIsNotNone(res)
        table = res["tables"][0]
        self.assertEqual(table["header"], ["销售额万元", "负责人"])
        self.assertEqual(table["rows"], [["北京", "张三"]])

    def test_table_with_caption(self):
        """表格上方的标题行不应被并入表格。"""
        blocks = [tb(30, 40, 200, 70, "表 1 各城市销量")] + grid_blocks()
        res = parseTables(items_of(blocks))
        self.assertIsNotNone(res)
        table = res["tables"][0]
        self.assertEqual(len(table["header"]), 4)
        # 标题行不属于表格
        self.assertEqual(table["rowIndexes"], [1, 2, 3, 4])
        self.assertEqual(sorted(sum(res["groups"], [])), list(range(17)))

    def test_two_tables_separated_by_text(self):
        """同页两张列数相同的表格，中间夹着正文：不能合并成一张表。"""
        res = parseTables(items_of(two_tables_blocks()))
        self.assertIsNotNone(res)
        tables = res["tables"]
        self.assertEqual(len(tables), 2)
        self.assertEqual(tables[0]["header"], ["城市", "销量"])
        self.assertEqual(tables[0]["rowIndexes"], [0, 1, 2])
        self.assertEqual(tables[1]["header"], ["型号", "功率"])
        self.assertEqual(tables[1]["rowIndexes"], [4, 5, 6])

    def test_two_tables_order_kept(self):
        """每张表在各自的位置输出，中间的正文不会被挤到最后。"""
        out = getParser("table").run(two_tables_blocks())
        self.assertEqual(len(out), 3)
        self.assertTrue(out[0]["text"].startswith("| 城市 | 销量 |"))
        self.assertEqual(out[1]["text"], "下表是另一组数据")
        self.assertTrue(out[2]["text"].startswith("| 型号 | 功率 |"))

    def test_row_with_wrong_column_position_excluded(self):
        """表格下方紧跟着一行说明，被切成 3 块、数量与列数相同，但横向位置对不上。"""
        blocks = [
            tb(30, 100, 90, 130, "项目"),
            tb(180, 100, 300, 130, "金额"),
            tb(380, 100, 440, 130, "占比"),
            tb(30, 140, 90, 170, "收入"),
            tb(180, 140, 300, 170, "1000"),
            tb(380, 140, 440, 170, "62%"),
            tb(30, 180, 90, 210, "成本"),
            tb(180, 180, 300, 210, "400"),
            tb(380, 180, 440, 210, "25%"),
            # 说明行：行距与表格一致，但三块位置对不上列
            tb(30, 220, 200, 250, "数据来源：统计局"),
            tb(230, 220, 290, 250, "2024年"),
            tb(500, 220, 560, 250, "整理"),
        ]
        res = parseTables(items_of(blocks))
        self.assertIsNotNone(res)
        table = res["tables"][0]
        self.assertEqual(table["header"], ["项目", "金额", "占比"])
        self.assertEqual(table["rowIndexes"], [0, 1, 2])
        # 说明行仍在输出里，只是按普通文本处理
        out = getParser("table").run(blocks)
        self.assertTrue(out[0]["text"].startswith("| 项目 | 金额 | 占比 |"))
        self.assertEqual(
            [b["text"] for b in out[1:]], ["数据来源：统计局", "2024年", "整理"]
        )

    def test_single_candidate_row_is_not_table(self):
        """只有一行凑够列数，其余都是单块行：不算表格。"""
        blocks = [
            tb(30, 100, 90, 130, "甲"),
            tb(200, 100, 260, 130, "乙"),
            tb(30, 140, 400, 170, "只有一列的正文行"),
            tb(30, 180, 400, 210, "另一行正文"),
        ]
        self.assertIsNone(parseTables(items_of(blocks)))

    def test_markdown_escape(self):
        """竖线、反斜杠都要转义，否则表格会被拆坏或丢字符。"""
        md = toMarkdown(["a|b"], [["x\\|y"], ["c\\d"], ["e\nf"]])
        self.assertEqual(md.splitlines()[0], "| a\\|b |")
        self.assertEqual(md.splitlines()[2], "| x\\\\\\|y |")  # 原文 x\|y
        self.assertEqual(md.splitlines()[3], "| c\\\\d |")  # 原文 c\d
        self.assertEqual(md.splitlines()[4], "| e f |")  # 换行替换为空格

    def test_prose_columns_rejected(self):
        """两端对齐的多栏正文：每“格”都是一整行文字，不应识别为表格。"""
        lines = [
            "随着深度学习技术的快速发展，文本识别在移动端",
            "的应用越来越广泛。与服务器端相比，移动端设备",
            "的算力与内存都受到严格限制，因此轻量化的模型",
            "设计变得尤为重要。本文提出了一种新的通道剪枝",
            "方法，在保持精度的同时将模型体积压缩了百分之",
            "六十以上，并在多个公开数据集上进行了验证。",
        ]
        blocks = []
        for i, line in enumerate(lines):
            blocks.append(tb(40, 40 + i * 34, 420, 66 + i * 34, line))
            blocks.append(tb(590, 40 + i * 34, 968, 66 + i * 34, line[::-1]))
        self.assertIsNone(parseTables(items_of(blocks)))

    def test_prose_table_dropped_but_next_kept(self):
        """多栏正文与真表格同页时，只丢正文那一段。"""
        prose = [
            "随着深度学习技术的快速发展，文本识别在移动端",
            "的应用越来越广泛。与服务器端相比，移动端设备",
            "的算力与内存都受到严格限制，因此轻量化的模型",
        ]
        blocks = []
        for i, line in enumerate(prose):
            blocks.append(tb(40, 40 + i * 34, 420, 66 + i * 34, line))
            blocks.append(tb(590, 40 + i * 34, 968, 66 + i * 34, line[::-1]))
        base = 200
        for r, row in enumerate(TABLE_B):
            y = base + r * 40
            blocks.append(tb(40, y, 120, y + 30, row[0]))
            blocks.append(tb(240, y, 340, y + 30, row[1]))
        res = parseTables(items_of(blocks))
        self.assertIsNotNone(res)
        self.assertEqual(len(res["tables"]), 1)
        self.assertEqual(res["tables"][0]["header"], ["型号", "功率"])

    def test_single_column_rejected(self):
        blocks = [
            tb(40, 100 + i * 40, 400, 130 + i * 40, "第%d行" % i) for i in range(5)
        ]
        self.assertIsNone(parseTables(items_of(blocks)))

    def test_single_block(self):
        self.assertIsNone(parseTables(items_of([tb(0, 0, 10, 10, "唯一")])))

    def test_empty(self):
        self.assertIsNone(parseTables([]))

    def test_empty_text_ignored(self):
        """空文本块不参与分析，也不影响其它块的下标。"""
        blocks = grid_blocks()
        blocks.insert(0, tb(0, 0, 0, 0, ""))
        res = parseTables(items_of(blocks))
        self.assertIsNotNone(res)
        # "rowIndexes" 是行下标，不受空块影响；"groups" 中的块下标已偏移 1
        self.assertEqual(res["tables"][0]["rowIndexes"], [0, 1, 2, 3])
        self.assertEqual(sorted(sum(res["groups"], [])), list(range(1, 17)))

    def test_two_block_row_not_merged(self):
        """间距大于阈值（行高的 0.6 倍）的两个块应分属两个单元格。"""
        blocks = []
        for r, (a, b) in enumerate([("左1", "右1"), ("左2", "右2")]):
            y = 100 + r * 40
            blocks.append(tb(30, y, 90, y + 30, a))
            blocks.append(tb(150, y, 210, y + 30, b))  # 间距 60 > 0.6*30=18
        res = parseTables(items_of(blocks))
        self.assertIsNotNone(res)
        self.assertEqual(res["tables"][0]["header"], ["左1", "右1"])


class TestRobustness(unittest.TestCase):
    """单字表格、重复检测、空白格、截面行等健壮性用例。"""

    def test_char_grid_not_rotated(self):
        """整表都是单字时，不能被当成 90° 旋转（那会把整页坐标转置）。"""
        blocks = []
        for r in range(3):
            for c in range(4):
                blocks.append(
                    tb(30 + c * 90, 40 + r * 40, 50 + c * 90, 70 + r * 40,
                       chr(ord("A") + c) + str(r + 1))
                )
        out = getParser("table").run(blocks)
        self.assertEqual(len(out), 1)
        self.assertTrue(out[0]["text"].startswith("| A1 | B1 | C1 | D1 |"))
        self.assertEqual(len(out[0]["text"].splitlines()), 4)

    def test_duplicate_block_not_doubled(self):
        """同一格被检出两次（框几乎重合）时只保留一份文字。"""
        blocks = [
            tb(40, 40, 90, 66, "名称"),
            tb(42, 41, 91, 67, "名称"),  # 重复检测
            tb(200, 40, 260, 66, "数量"),
            tb(40, 80, 90, 106, "苹果"),
            tb(200, 80, 260, 106, "3"),
            tb(40, 120, 90, 146, "香蕉"),
            tb(200, 120, 260, 146, "12"),
        ]
        res = parseTables(items_of(blocks))
        self.assertEqual(res["tables"][0]["header"], ["名称", "数量"])

    def test_section_row_inside_table(self):
        """表格中间的整行说明（只一块、横跨多列）保留为一行。"""
        blocks = [
            tb(40, 40, 90, 66, "项目"),
            tb(200, 40, 260, 66, "金额"),
            tb(40, 80, 90, 106, "收入"),
            tb(200, 80, 260, 106, "1000"),
            tb(40, 120, 260, 146, "以下为成本部分"),
            tb(40, 160, 90, 186, "成本"),
            tb(200, 160, 260, 186, "400"),
        ]
        res = parseTables(items_of(blocks))
        table = res["tables"][0]
        self.assertEqual(table["rows"][1][0], "以下为成本部分")
        self.assertEqual(table["rows"][2], ["成本", "400"])

    def test_trailing_line_after_table_not_absorbed(self):
        """表格下方紧跟的一行说明（只一块）不应并进表格。"""
        blocks = [
            tb(40, 40, 90, 66, "项目"),
            tb(200, 40, 260, 66, "金额"),
            tb(40, 80, 90, 106, "收入"),
            tb(200, 80, 260, 106, "1000"),
            tb(40, 120, 400, 146, "数据来源：统计局"),
        ]
        res = parseTables(items_of(blocks))
        self.assertEqual(res["tables"][0]["rowIndexes"], [0, 1])
        out = getParser("table").run(blocks)
        self.assertEqual(out[-1]["text"], "数据来源：统计局")


class TestLocalRegions(unittest.TestCase):
    """局部表格区域相关的回归用例（多表、空白格、表头、续行）。"""

    def test_two_tables_different_columns(self):
        """同页两张列数不同的表格，各自成表。"""
        blocks = []
        rows_a = [
            ["项目", "金额", "占比"],
            ["收入", "1000", "62%"],
            ["成本", "400", "25%"],
        ]
        for r, row in enumerate(rows_a):
            y = 60 + r * 40
            for c, text in enumerate(row):
                x = [40, 160, 320][c]
                blocks.append(tb(x, y, x + [90, 120, 80][c], y + 26, text))
        rows_b = [["设备", "数量"], ["打印机", "3"], ["扫描仪", "2"]]
        for r, row in enumerate(rows_b):
            y = 260 + r * 40
            for c, text in enumerate(row):
                x = [40, 300][c]
                blocks.append(tb(x, y, x + [110, 100][c], y + 26, text))
        res = parseTables(items_of(blocks))
        self.assertEqual(len(res["tables"]), 2)
        self.assertEqual(res["tables"][0]["header"], ["项目", "金额", "占比"])
        self.assertEqual(res["tables"][1]["header"], ["设备", "数量"])
        self.assertEqual(res["tables"][1]["rows"], [["打印机", "3"], ["扫描仪", "2"]])

    def test_blank_cell_keeps_column(self):
        """某一行少识别出一个格子，该行仍按位置对齐，不会左移。"""
        blocks = [
            tb(30, 60, 90, 86, "项目"),
            tb(180, 60, 300, 86, "金额"),
            tb(380, 60, 440, 86, "占比"),
            tb(30, 100, 90, 126, "收入"),
            tb(380, 100, 440, 126, "62%"),  # 中间的“金额”漏检
            tb(30, 140, 90, 166, "成本"),
            tb(180, 140, 300, 166, "400"),
            tb(380, 140, 440, 166, "25%"),
        ]
        res = parseTables(items_of(blocks))
        self.assertEqual(res["tables"][0]["rows"][0], ["收入", "", "62%"])
        self.assertEqual(res["tables"][0]["rows"][1], ["成本", "400", "25%"])

    def test_wide_caption_not_header(self):
        """表格上方横跨几列的一行字，不应被当成表头。"""
        blocks = [
            tb(30, 40, 250, 66, "2024年度报告"),
            tb(300, 40, 360, 66, "第3页"),
            tb(400, 40, 460, 66, "机密"),
            tb(30, 100, 90, 126, "项目"),
            tb(180, 100, 300, 126, "金额"),
            tb(380, 100, 440, 126, "占比"),
            tb(30, 140, 90, 166, "收入"),
            tb(180, 140, 300, 166, "1000"),
            tb(380, 140, 440, 166, "62%"),
            tb(30, 180, 90, 206, "成本"),
            tb(180, 180, 300, 206, "400"),
            tb(380, 180, 440, 206, "25%"),
        ]
        res = parseTables(items_of(blocks))
        self.assertEqual(res["tables"][0]["header"], ["项目", "金额", "占比"])
        self.assertEqual(res["tables"][0]["rowIndexes"], [1, 2, 3])

    def test_header_offset_from_data(self):
        """表头比数据行偏左（右对齐数值列的常见排版），仍应保留为表头。"""
        blocks = [
            tb(35, 80, 82, 114, "项目"),
            tb(216, 80, 310, 114, "金额 (元)"),
            tb(398, 82, 444, 113, "占比"),
            tb(37, 126, 121, 155, "营业收入"),
            tb(273, 128, 371, 156, "1,234,567"),
            tb(396, 127, 446, 157, "62%"),
            tb(38, 171, 122, 200, "营业成本"),
            tb(290, 172, 372, 201, "890,123"),
            tb(396, 171, 446, 201, "44%"),
        ]
        res = parseTables(items_of(blocks))
        self.assertEqual(res["tables"][0]["header"], ["项目", "金额 (元)", "占比"])
        self.assertEqual(len(res["tables"][0]["rows"]), 2)

    def test_wrapped_cell_merged(self):
        """单元格内换行（同格第二行独立成块）应并回上一行。"""
        blocks = [
            tb(48, 60, 108, 86, "条款"),
            tb(168, 60, 368, 86, "内容"),
            tb(48, 100, 108, 126, "第一条"),
            tb(168, 100, 368, 126, "本条用于说明责任范围"),
            tb(48, 140, 108, 166, "第二条"),
            tb(168, 140, 368, 166, "本条用于说明赔付方式"),
            tb(168, 166, 300, 192, "以及免责情形"),  # 上一格换行后的第二行
        ]
        res = parseTables(items_of(blocks))
        table = res["tables"][0]
        self.assertEqual(
            table["rows"][1], ["第二条", "本条用于说明赔付方式以及免责情形"]
        )
        self.assertEqual(len(table["extraRows"]), 1)

    def test_empty_input(self):
        self.assertIsNone(parseTables([]))
        self.assertEqual(getParser("table").run([]), [])
        self.assertEqual(getParser("table").run([tb(0, 0, 10, 10, "")]), [])


class TestTableParser(unittest.TestCase):
    """测试 Table 解析器与 Umi-OCR 文本块处理流程的接入。"""

    def setUp(self):
        self.parser = getParser("table")

    def test_registered(self):
        self.assertEqual(self.parser.tbpuName, "排版解析-表格")

    def test_unknown_key_still_fallback_none(self):
        """未注册的键仍退化为「不做处理」，不抛异常。"""
        self.assertEqual(getParser("not_exist").tbpuName, "排版解析-不做处理")

    def test_run_output(self):
        out = self.parser.run(grid_blocks())
        # 整个表格被合并为一个文块
        self.assertEqual(len(out), 1)
        self.assertEqual(
            out[0]["text"].splitlines()[0], "| 城市 | 销量 | 同比 | 负责人 |"
        )
        self.assertEqual(out[0]["end"], "\n")
        self.assertNotIn("normalized_bbox", out[0])
        # 包围盒为表格整体范围
        self.assertEqual(out[0]["box"][0], [30, 100])
        self.assertEqual(out[0]["box"][2], [510, 250])

    def test_run_output_carries_origin_for_pdf(self):
        """表格文块带上合并前的原始文块，供 PDF 文字层按原坐标写入。"""
        out = self.parser.run(grid_blocks())
        origin = out[0]["origin"]
        self.assertEqual(len(origin), 16)
        self.assertEqual(origin[0]["text"], "城市")
        self.assertEqual(origin[0]["box"][0], [30, 100])
        self.assertNotIn("normalized_bbox", origin[0])
        # 文本输出仍然是整表 Markdown
        self.assertTrue(out[0]["text"].startswith("| 城市 | 销量 |"))

    def test_run_keeps_caption_and_table_position(self):
        blocks = [tb(30, 40, 200, 70, "表 1 各城市销量")] + grid_blocks()
        out = self.parser.run(blocks)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0]["text"], "表 1 各城市销量")
        self.assertEqual(
            out[1]["text"].splitlines()[0], "| 城市 | 销量 | 同比 | 负责人 |"
        )

    def test_run_prose_fallback_equals_multi_para(self):
        """非表格版面：输出应与「多栏-按自然段换行」完全一致。"""
        lines = [
            "随着深度学习技术的快速发展，文本识别在移动端",
            "的应用越来越广泛。与服务器端相比，移动端设备",
            "的算力与内存都受到严格限制，因此轻量化的模型",
            "设计变得尤为重要。本文提出了一种新的通道剪枝",
            "方法，在保持精度的同时将模型体积压缩了百分之",
            "六十以上，并在多个公开数据集上进行了验证。",
        ]
        blocks = [tb(40, 40 + i * 34, 420, 66 + i * 34, t) for i, t in enumerate(lines)]
        expect = result_text(getParser("multi_para").run([dict(b) for b in blocks]))
        actual = result_text(self.parser.run([dict(b) for b in blocks]))
        self.assertEqual(actual, expect)

    def test_run_no_leak_normalized_bbox(self):
        """所有输出文块都不应残留中间字段，否则下游写入会出错。"""
        out = self.parser.run(grid_blocks())
        for b in out:
            self.assertNotIn("normalized_bbox", b)
            self.assertIn("end", b)
            self.assertIn("box", b)

    def test_trailing_span_with_continuation(self):
        """表格末尾的跨列说明又折了一行：撤回时不能留下越界的续行引用。"""
        blocks = [
            tb(40, 40, 90, 66, "项目"),
            tb(200, 40, 260, 66, "金额"),
            tb(40, 80, 90, 106, "收入"),
            tb(200, 80, 260, 106, "1000"),
            tb(40, 120, 260, 146, "数据来源：统计局"),
            tb(40, 150, 90, 176, "（2019 年）"),
        ]
        res = parseTables(items_of(blocks))
        self.assertEqual(res["tables"][0]["header"], ["项目", "金额"])
        self.assertEqual(res["tables"][0]["rows"], [["收入", "1000"]])
        out = getParser("table").run(blocks)
        self.assertEqual(len(out), 3)  # 表格 + 表格下面两行字
        self.assertTrue(out[0]["text"].startswith("| 项目 | 金额 |"))
        self.assertEqual(out[1]["text"], "数据来源：统计局")
        self.assertEqual(out[2]["text"], "（2019 年）")

    def test_tall_sidebar_does_not_swallow_table(self):
        """页面左侧的竖排边注比正文行高得多，不能被当成「同一行」把整页吞掉。"""
        blocks = [
            tb(10, 30, 22, 900, "This publication is available free of charge from:"),
            tb(60, 60, 110, 90, "城市"),
            tb(260, 60, 320, 90, "销量"),
            tb(60, 110, 110, 140, "北京"),
            tb(260, 110, 300, 140, "1280"),
            tb(60, 160, 110, 190, "上海"),
            tb(260, 160, 300, 190, "1093"),
        ]
        res = parseTables(items_of(blocks))
        self.assertIsNotNone(res)
        self.assertEqual(res["tables"][0]["header"], ["城市", "销量"])
        self.assertEqual(len(res["tables"][0]["rows"]), 2)

    def test_centered_header_keeps_columns(self):
        """表头文字居中、数据行左对齐：列锚点不能被表头带窄，表头也得留住。"""
        blocks = [
            tb(120, 40, 150, 66, "ID"),
            tb(400, 40, 480, 66, "FAMILY"),
            tb(60, 80, 90, 106, "AC"),
            tb(270, 80, 420, 106, "Access Control"),
            tb(60, 120, 90, 146, "AT"),
            tb(270, 120, 450, 146, "Awareness and Training"),
        ]
        res = parseTables(items_of(blocks))
        self.assertIsNotNone(res)
        table = res["tables"][0]
        self.assertEqual(table["header"], ["ID", "FAMILY"])
        self.assertEqual(table["rows"][0], ["AC", "Access Control"])
        self.assertEqual(table["rows"][1], ["AT", "Awareness and Training"])


class TestWrappedCells(unittest.TestCase):
    """单元格里换行，且锚点列（日期/编号）垂直居中：续行可能落在锚点行的上面。"""

    def test_wrapped_cell_above_anchor_row(self):
        blocks = [
            tb(40, 20, 100, 46, "日期"),
            tb(160, 20, 400, 46, "说明"),
            # 第一行数据：说明两行，日期垂直居中在第二行上（第一行说明在日期行上面）
            tb(40, 76, 100, 102, "2020-01"),
            tb(160, 62, 390, 88, "第一行说明文字"),
            tb(160, 88, 380, 114, "续行文字"),
            # 第二行数据
            tb(40, 124, 100, 150, "2020-02"),
            tb(160, 124, 400, 150, "第二条说明"),
        ]
        res = parseTables(items_of(blocks))
        self.assertIsNotNone(res)
        table = res["tables"][0]
        self.assertEqual(table["header"], ["日期", "说明"])
        self.assertEqual(len(table["rows"]), 2)
        self.assertEqual(table["rows"][0], ["2020-01", "第一行说明文字续行文字"])

    def test_continuation_under_narrow_header(self):
        """列锚点被表头带窄时，落在上一行格子里面的续行仍应并进同一格。"""
        blocks = [
            tb(60, 30, 100, 56, "A"),
            tb(380, 30, 420, 56, "B"),
            tb(40, 70, 80, 96, "值1"),
            tb(250, 70, 470, 96, "很长的一行说明"),
            tb(250, 96, 330, 122, "续行"),
        ]
        res = parseTables(items_of(blocks))
        self.assertIsNotNone(res)
        table = res["tables"][0]
        self.assertEqual(table["header"], ["A", "B"])
        self.assertEqual(table["rows"], [["值1", "很长的一行说明续行"]])


class TestBlockIdentity(unittest.TestCase):
    """原始块身份：每个输入块要么进表（正行/续行），要么原样输出成正文，不能消失或重复。"""

    def _doc(self):
        blocks = [
            tb(40, 20, 160, 50, "表 1 各城市销量"),
            # 第一张表（两行）
            tb(40, 70, 90, 100, "城市"),
            tb(200, 70, 250, 100, "销量"),
            tb(40, 110, 90, 140, "北京"),
            tb(200, 110, 250, 140, "1280"),
            tb(40, 150, 90, 180, "上海"),
            tb(200, 150, 250, 180, "1093"),
            # 中间一段正文
            tb(40, 210, 400, 240, "这是一段正文，不属于任何表格。"),
            # 第二张表，列数和位置都不同
            tb(40, 270, 90, 300, "编号"),
            tb(160, 270, 260, 300, "说明"),
            tb(300, 270, 360, 300, "数量"),
            tb(40, 310, 90, 340, "A-1"),
            tb(160, 310, 260, 340, "第一条"),
            tb(300, 310, 360, 340, "3"),
            tb(40, 350, 90, 380, "B-2"),
            tb(160, 350, 260, 380, "第二条"),
            tb(300, 350, 360, 380, "5"),
            # 表格下面的一行字
            tb(40, 400, 400, 430, "数据来源：统计局"),
        ]
        return blocks

    def test_every_input_block_has_one_owner(self):
        blocks = self._doc()
        items = items_of(blocks)
        res = parseTables(items)
        self.assertIsNotNone(res)
        owned = []
        for t in res["tables"]:
            owned += t["rowIndexes"] + t["extraRows"]
        self.assertEqual(len(owned), len(set(owned)), "同一个块被分给了多处")
        # 所有块要么属于某张表，要么原样输出成正文，总数不能少
        out = getParser("table").run([dict(b) for b in blocks])
        text = "\n".join(b["text"] for b in out)
        for i, b in enumerate(blocks):
            self.assertIn(b["text"], text, "块 %d 丢了: %r" % (i, b["text"]))

    def test_same_text_at_different_positions_are_not_merged(self):
        """两处文字一样但位置不同的块，不能被当成重复检测吞掉一个。"""
        blocks = [
            tb(40, 70, 90, 100, "项目"),
            tb(200, 70, 260, 100, "数量"),
            tb(40, 110, 90, 140, "苹果"),
            tb(200, 110, 240, 140, "3"),
            tb(40, 150, 90, 180, "苹果"),
            tb(200, 150, 240, 180, "5"),
        ]
        res = parseTables(items_of(blocks))
        self.assertIsNotNone(res)
        self.assertEqual(res["tables"][0]["rows"], [["苹果", "3"], ["苹果", "5"]])

    def test_duplicate_detection_keeps_one_representative(self):
        """同一格被检出两次（框几乎重合）只保留一份文字，原始块数不丢正文。"""
        blocks = [
            tb(40, 70, 90, 100, "项目"),
            tb(200, 70, 260, 100, "数量"),
            tb(40, 110, 90, 140, "苹果"),
            tb(42, 111, 92, 141, "苹果"),  # 重复框
            tb(200, 110, 240, 140, "3"),
        ]
        res = parseTables(items_of(blocks))
        self.assertIsNotNone(res)
        self.assertEqual(res["tables"][0]["rows"], [["苹果", "3"]])


if __name__ == "__main__":
    unittest.main(verbosity=2)
