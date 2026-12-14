# -*- coding: utf-8 -*-
"""输出层公用工具的测试（不依赖 Qt 与 PyMuPDF）。

    python tests/test_output_tools.py

主要验证表格方案新增的 "origin" 字段：文本输出、json 输出、接口返回都不受影响，
只有 PDF 文字层会用它展开成合并前的原始文块。
"""

import importlib.util
import os
import sys
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PY_SRC = os.path.join(ROOT, "UmiOCR-data", "py_src")
sys.path.insert(0, PY_SRC)

# 伪造 umi_log，使 tbpu 包可在纯 Python 下导入
if "umi_log" not in sys.modules:
    _fake = types.ModuleType("umi_log")

    class _Logger:
        def debug(self, *a, **k):
            pass

        info = warning = error = debug

    _fake.logger = _Logger()
    sys.modules["umi_log"] = _fake

# 单独加载 tools.py：直接 import ocr.output.tools 会先执行 ocr/output/__init__.py，
# 把依赖 PyMuPDF 和平台对象的各个输出器一起拉起来。
_TOOLS_PATH = os.path.join(PY_SRC, "ocr", "output", "tools.py")
_spec = importlib.util.spec_from_file_location("umi_output_tools", _TOOLS_PATH)
_tools = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_tools)

from ocr.tbpu import getParser  # noqa: E402

getDataText = _tools.getDataText
getPdfTextBlocks = _tools.getPdfTextBlocks
getPublicData = _tools.getPublicData


def tb(x0, y0, x1, y1, text, **kw):
    block = {
        "box": [[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
        "score": 0.9,
        "text": text,
    }
    block.update(kw)
    return block


# 一段普通的双列表格布局，八种既有方案都能处理
def sample():
    # 每次新建：部分方案会就地修改 box ，不能共用同一份数据
    return [
        tb(30, 100, 90, 130, "城市"),
        tb(200, 100, 260, 130, "销量"),
        tb(30, 140, 90, 170, "北京"),
        tb(200, 140, 260, 170, "1280"),
        tb(30, 180, 90, 210, "上海"),
        tb(200, 180, 260, 210, "1093"),
    ]


PARSERS = [
    "none",
    "multi_para",
    "multi_line",
    "multi_none",
    "single_para",
    "single_line",
    "single_none",
    "single_code",
]


class TestPdfTextBlocks(unittest.TestCase):
    def test_plain_blocks_pass_through(self):
        """没有 origin 的文块原样返回，其它方案和插件的行为不受影响。"""
        blocks = [tb(0, 0, 10, 10, "a"), tb(0, 20, 10, 30, "b\nc")]
        out = getPdfTextBlocks(blocks)
        self.assertEqual(len(out), 2)
        for a, b in zip(out, blocks):
            self.assertIs(a, b)

    def test_table_block_expanded(self):
        """带 origin 的表格文块展开成合并前的原始文块，坐标保持不变。"""
        cells = [tb(30, 100, 90, 130, "城市"), tb(200, 100, 260, 130, "销量")]
        block = tb(30, 100, 260, 130, "| 城市 | 销量 |\n| --- | --- |", origin=cells)
        out = getPdfTextBlocks([block, tb(30, 200, 90, 230, "尾注")])
        self.assertEqual([b["text"] for b in out], ["城市", "销量", "尾注"])
        self.assertEqual(out[0]["box"], cells[0]["box"])
        self.assertIs(out[0], cells[0])

    def test_existing_parsers_unaffected(self):
        """八种既有方案都不会产生 origin 字段，PDF 直接按原文块写入。"""
        for key in PARSERS:
            blocks = sample()
            out = getParser(key).run(blocks)
            self.assertFalse(
                any("origin" in b for b in out), "方案 %s 不该有 origin" % key
            )
            self.assertEqual(len(getPdfTextBlocks(out)), len(out))
            for a, b in zip(getPdfTextBlocks(out), out):
                self.assertIs(a, b)

    def test_table_parser_has_origin(self):
        """表格方案的输出带 origin，PDF 用的是它而不是那行 Markdown。"""
        out = getParser("table").run(sample())
        self.assertEqual(len(out), 1)
        self.assertIn("origin", out[0])
        self.assertEqual(len(out[0]["origin"]), 6)
        self.assertEqual(out[0]["origin"][0]["text"], "城市")


class TestPublicData(unittest.TestCase):
    def test_strip_origin(self):
        """json 输出与接口返回不带 origin，字段本身不受影响。"""
        cells = [tb(0, 0, 10, 10, "a")]
        data = [tb(0, 0, 20, 20, "| a |", origin=cells), tb(0, 30, 10, 40, "b")]
        public = getPublicData(data)
        self.assertEqual(len(public), 2)
        self.assertNotIn("origin", public[0])
        self.assertEqual(public[0]["text"], "| a |")
        self.assertEqual(public[0]["score"], 0.9)
        self.assertIn("origin", data[0])  # 不改动传入的列表

    def test_json_dump(self):
        """删掉 origin 之后可以直接 json 化，且不带原始单元格。"""
        import json

        cells = [tb(0, 0, 10, 10, "a")]
        data = [tb(0, 0, 20, 20, "| a |", origin=cells)]
        text = json.dumps(getPublicData(data), ensure_ascii=False)
        self.assertIn("| a |", text)
        self.assertNotIn("origin", text)

    def test_text_output_ignores_origin(self):
        """文本输出还是走整表 Markdown，不会因为 origin 重复内容。"""
        cells = [tb(0, 0, 10, 10, "a"), tb(20, 0, 30, 10, "b")]
        block = dict(
            tb(0, 0, 30, 10, "| a | b |\n| --- | --- |", origin=cells), end="\n"
        )
        self.assertEqual(getDataText([block]), "| a | b |\n| --- | --- |")


if __name__ == "__main__":
    unittest.main(verbosity=2)
