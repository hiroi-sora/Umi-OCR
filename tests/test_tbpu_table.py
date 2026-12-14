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
- 表格上方的标题行与表格共存；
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
from ocr.tbpu.parser_tools.table_parse import parseTable, toMarkdown  # noqa: E402


def tb(x0, y0, x1, y1, text):
    """构造一个 Umi-OCR 文本块。"""
    return {
        "box": [[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
        "score": 0.9,
        "text": text,
    }


def items_of(blocks):
    """把文本块转为 parseTable 需要的 (bbox, text) 列表。"""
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


class TestParseTable(unittest.TestCase):
    def test_grid(self):
        """常规网格：表头 + 3 行数据。"""
        res = parseTable(items_of(grid_blocks()))
        self.assertIsNotNone(res)
        self.assertEqual(res["header"], ["城市", "销量", "同比", "负责人"])
        self.assertEqual(len(res["rows"]), 3)
        self.assertEqual(res["rows"][2], ["广州", "874", "-2%", "王五"])
        self.assertEqual(
            toMarkdown(res["header"], res["rows"]),
            "| 城市 | 销量 | 同比 | 负责人 |\n"
            "| --- | --- | --- | --- |\n"
            "| 北京 | 1280 | 12% | 张三 |\n"
            "| 上海 | 1093 | 8% | 李四 |\n"
            "| 广州 | 874 | -2% | 王五 |",
        )
        # 行分组覆盖全部块
        self.assertEqual(sorted(sum(res["groups"], [])), list(range(16)))
        self.assertEqual(res["table"], [0, 1, 2, 3])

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
        res = parseTable(items_of(blocks))
        self.assertIsNotNone(res)
        self.assertEqual(res["header"], ["项目", "金额"])
        self.assertEqual(
            res["rows"], [["A", "1,234,567"], ["B", "890"], ["C", "98,765"]]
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
        res = parseTable(items_of(blocks))
        self.assertIsNotNone(res)
        self.assertEqual(res["header"], ["销售额万元", "负责人"])
        self.assertEqual(res["rows"], [["北京", "张三"]])

    def test_table_with_caption(self):
        """表格上方的标题行不应被并入表格。"""
        blocks = [tb(30, 40, 200, 70, "表 1 各城市销量")] + grid_blocks()
        res = parseTable(items_of(blocks))
        self.assertIsNotNone(res)
        self.assertEqual(len(res["header"]), 4)
        # 标题行不属于表格
        self.assertEqual(res["table"], [1, 2, 3, 4])
        self.assertEqual(sorted(sum(res["groups"], [])), list(range(17)))

    def test_markdown_escape(self):
        """单元格内的竖线需要转义，否则会破坏 Markdown 表格。"""
        md = toMarkdown(["a|b", "c"], [["x|y", "z"]])
        self.assertEqual(md.splitlines()[0], "| a\\|b | c |")
        self.assertEqual(md.splitlines()[2], "| x\\|y | z |")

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
        self.assertIsNone(parseTable(items_of(blocks)))

    def test_single_column_rejected(self):
        blocks = [
            tb(40, 100 + i * 40, 400, 130 + i * 40, "第%d行" % i) for i in range(5)
        ]
        self.assertIsNone(parseTable(items_of(blocks)))

    def test_single_block(self):
        self.assertIsNone(parseTable(items_of([tb(0, 0, 10, 10, "唯一")])))

    def test_empty(self):
        self.assertIsNone(parseTable([]))

    def test_empty_text_ignored(self):
        """空文本块不参与分析，也不影响其它块的下标。"""
        blocks = grid_blocks()
        blocks.insert(0, tb(0, 0, 0, 0, ""))
        res = parseTable(items_of(blocks))
        self.assertIsNotNone(res)
        # "table" 是行下标，不受空块影响；"groups" 中的块下标已偏移 1
        self.assertEqual(res["table"], [0, 1, 2, 3])
        self.assertEqual(sorted(sum(res["groups"], [])), list(range(1, 17)))

    def test_two_block_row_not_merged(self):
        """间距大于阈值（行高的 0.6 倍）的两个块应分属两个单元格。"""
        blocks = []
        for r, (a, b) in enumerate([("左1", "右1"), ("左2", "右2")]):
            y = 100 + r * 40
            blocks.append(tb(30, y, 90, y + 30, a))
            blocks.append(tb(150, y, 210, y + 30, b))  # 间距 60 > 0.6*30=18
        res = parseTable(items_of(blocks))
        self.assertIsNotNone(res)
        self.assertEqual(res["header"], ["左1", "右1"])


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


if __name__ == "__main__":
    unittest.main(verbosity=2)
