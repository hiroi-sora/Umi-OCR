# -*- coding: utf-8 -*-
"""共享的旋转预处理测试。

linePreprocessing 既要处理竖排/旋转文档（宽 < 高 时按竖排取角度），
又要让表格方案不被「单字块」带偏（用更严的宽高比）。这里把两种行为固定下来。
"""

import math
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "UmiOCR-data", "py_src"))

import types

if "umi_log" not in sys.modules:
    _fake = types.ModuleType("umi_log")

    class _Logger:
        def debug(self, *a, **k):
            pass

        info = warning = error = debug

    _fake.logger = _Logger()
    sys.modules["umi_log"] = _fake


from ocr.tbpu.parser_tools.line_preprocessing import (  # noqa: E402
    _estimateRotation,
    linePreprocessing,
)


def tb(x0, y0, x1, y1, text):
    return {
        "box": [[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
        "score": 0.9,
        "text": text,
    }


def size(block):
    x0, y0, x1, y1 = block["normalized_bbox"]
    return x1 - x0, y1 - y0


class TestRotationEstimate(unittest.TestCase):
    def test_default_keeps_vertical_detection(self):
        """竖排文本（高瘦的轴对齐框）默认仍应被估成 ~90°，并把包围盒转成横排。"""
        blocks = [tb(40, 20, 80, 300, "竖排第一列"), tb(120, 20, 160, 300, "竖排第二列")]
        self.assertAlmostEqual(abs(math.degrees(_estimateRotation(blocks))), 90, delta=1.0)
        pre = linePreprocessing(blocks)
        for b in pre:
            w, h = size(b)
            self.assertGreater(w, h)  # 转置后是横向

    def test_single_glyph_is_not_vertical_in_table_mode(self):
        """单字块（宽 16 高 27）默认会被当成竖排，表格模式用 2.0 的宽高比避开。"""
        blocks = [tb(0, 0, 16, 27, "１"), tb(100, 0, 116, 27, "２")]
        self.assertAlmostEqual(abs(math.degrees(_estimateRotation(blocks))), 90, delta=1.0)
        self.assertAlmostEqual(
            abs(math.degrees(_estimateRotation(blocks, minVerticalRatio=2.0))), 0, delta=1.0
        )

        default_pre = linePreprocessing(
            [dict(b, box=[list(p) for p in b["box"]]) for b in blocks]
        )
        table_pre = linePreprocessing(
            [dict(b, box=[list(p) for p in b["box"]]) for b in blocks],
            minVerticalRatio=2.0,
        )
        self.assertEqual(size(default_pre[0]), (27, 16))  # 被转置
        self.assertEqual(size(table_pre[0]), (16, 27))  # 保持原样

    def test_horizontal_text_angle_zero(self):
        blocks = [tb(0, 40, 260, 68, "第一行文字"), tb(0, 110, 260, 138, "第二行文字")]
        self.assertAlmostEqual(abs(math.degrees(_estimateRotation(blocks))), 0, delta=0.5)

    def test_degenerate_boxes_do_not_crash(self):
        blocks = [tb(10, 10, 10, 10, "a"), tb(20, 10, 20, 10, "b")]
        self.assertEqual(_estimateRotation(blocks), 0.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
