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
#   2. 行内按水平间距把相邻块合并成“单元格”；
#   3. 自上而下扫描，把能落到同一组列锚点上的相邻行归为一个「局部表格区域」。
#      行距突然变大、单元格位置对不上都会就地断开，因此一页里可以有多张
#      列数不同、位置不同的表格；
#   4. 每个区域单独摊平成二维表：先并入单元格内的续行，再校验首行是否
#      真的像表头，最后判断它是不是多栏正文。
#
# 与「全页取一个主导列数」相比，局部区域的好处是：某一行少了几个块（空白
# 单元格、漏检）只会让那一行出现空格子，不会把整行踢掉，也不会把另一张
# 列数不同的表拼进来。
#
# 已知局限（尽力而为，非完美还原）：
#   - 跨列合并（colspan）会让那一行的单元格数变少，目前按位置硬塞，不做还原；
#   - 紧挨着、行距与表内一致的两张同列数表格，仍会被当成一张；
#   - 竖排（从上到下、从右到左）的表格不在支持范围内；
#   - 没有明显间隙的表格（单元格文字紧贴）无法切分，需依赖检测模型。

from statistics import median

from bisect import insort

from .paragraph_parse import word_separator  # 上下句间隔符

# 行聚类阈值：两块纵向重叠长度占较矮者高度的比例达到该值，视为同一行
ROW_OVERLAP_RATIO = 0.5
# 单元格合并阈值：行内相邻块的水平间距小于 行高 × 该比例 时，视为同一单元格
CELL_MERGE_RATIO = 0.2
# 两个文本块的重叠面积占较小者比例超过该值，视为同一格的重复检测
DUPLICATE_OVERLAP = 0.5
# 表格成立所需的最小行列数
MIN_ROWS = 2  # 含表头
MIN_COLS = 2
# 单元格落到某一列的容差：重叠比例 0.35，或中心距离不超过 列宽 × 0.45 / 行高 × 1.5
COL_OVERLAP_RATIO = 0.35
COL_CENTER_RATIO = 0.45
COL_HEIGHT_RATIO = 1.5
# 首行当表头时，每个格子与本列的重叠比例下限；
# 宽度和列差不多、只是位置偏一点的格子仍算合格，宽度远大于本列的（多半是
# 表格前面横跨几列的一行字）就不算。
HEADER_OVERLAP = 0.3
HEADER_WIDTH_RATIO = 1.8
# 垂直方向断开：行距超过 中位行距 × 1.5 且超过 行高 × 1.2，就另起一张表
GAP_SPLIT_RATIO = 1.5
GAP_SPLIT_HEIGHT = 1.2
# 区域里只有一行时估不出行距，放宽到 行高 × 3
# 续行：与上一行间距小于 行高 × 0.5，且 80% 落在某一列的范围内
CONTINUE_GAP_RATIO = 0.5
CONTINUE_OVERLAP = 0.8
# 正文（多栏排版）判别的阈值：
# 正文每一“格”其实是一整行文字，字数多、几乎占满列宽，还常以标点收尾；
# 表格单元格则普遍很短。三项凑够一定分数就按正文处理。
PROSE_MIN_ROWS = 3
PROSE_LEN_HIGH = 18  # 中位字数达到该值记 2 分
PROSE_LEN_MID = 12  # 中位字数达到该值记 1 分
PROSE_FILL = 0.85  # 中位填充率达到该值记 1 分
PROSE_PUNCT = 0.45  # 以句读标点收尾的比例达到该值记 1 分
PROSE_SCORE = 3
PUNCT_END = "，。；：！？、,.;:!?"


# 求中位数。空列表返回 0 。
def _median(values):
    values = list(values)
    return median(values) if values else 0.0


# 按纵坐标把文本块聚成行。返回 [ [下标...], ...] ，行内按 x 从左到右排序。
# 高度超过全页中位高度 TALL_BLOCK_RATIO 倍的块（竖排边注、水印、跨很多行的合并格）
# 单独成行：行高是按整行并集算的，一旦并进一个上千像素高的块，页面上后面所有文字
# 都会跟它“重叠”，被吸进同一行，表格就没了。
TALL_BLOCK_RATIO = 8


def group_rows(items):
    heights = sorted(items[i][0][3] - items[i][0][1] for i in range(len(items)))
    median_h = heights[len(heights) // 2] if heights else 0
    tall_limit = median_h * TALL_BLOCK_RATIO if median_h > 0 else 0
    order = sorted(range(len(items)), key=lambda i: items[i][0][1])
    normal = []
    tall = []
    for i in order:
        box = items[i][0]
        if tall_limit > 0 and box[3] - box[1] > tall_limit:
            tall.append(i)
        else:
            normal.append(i)
    rows = []
    for i in normal:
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
    rows.extend([i] for i in tall)  # 巨高块各自成行，再按纵坐标插回原位置
    rows.sort(key=lambda row: min(items[j][0][1] for j in row))
    for row in rows:
        row.sort(key=lambda j: items[j][0][0])
    return rows


# 把一行内的文本块按水平间距合并为单元格。返回 [ {"box":..., "text":...}, ... ]
# 同一个格子被检出两次（框几乎重合）时不重复叠字。
def merge_cells(items, row):
    heights = [items[j][0][3] - items[j][0][1] for j in row]
    threshold = max(_median(heights) * CELL_MERGE_RATIO, 1.0)
    cells = []
    for j in row:  # row 已按 x 排序
        box, text = items[j]
        if cells and _overlap_ratio(cells[-1]["box"], box) >= DUPLICATE_OVERLAP:
            continue  # 重复检测，丢掉后一块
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


# 两个包围盒的重叠面积占较小者面积的比例
def _overlap_ratio(a, b):
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    small = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))
    return (w * h) / small if small > 0 else 0.0


# 一列的左右边界（取中位数，个别宽单元格带不偏）。
# 每一列都维护排好序的左右边缘，取中位数是 O(1)，省掉反复排序。
def _col_bounds(col):
    return _median_sorted(col["left"]), _median_sorted(col["right"])


# 对有序列表求中位数
def _median_sorted(values):
    n = len(values)
    if not n:
        return 0.0
    mid = n // 2
    return values[mid] if n % 2 else (values[mid - 1] + values[mid]) / 2


# 单元格与某一列的贴合度：返回 (是否可接受, 重叠比例)。
# 表头常常比数据行窄很多、或者居中，光看中心距离会误判，所以同时看重叠比例。
def _cell_col_fit(cell, bounds, height):
    cl, cr = bounds
    x0, x1 = cell["box"][0], cell["box"][2]
    width = max(x1 - x0, 1.0)
    col_width = max(cr - cl, 1.0)
    overlap = min(x1, cr) - max(x0, cl)
    ratio = max(overlap, 0.0) / min(width, col_width)
    dist = abs((x0 + x1) / 2 - (cl + cr) / 2)
    tol = max(col_width * COL_CENTER_RATIO, height * COL_HEIGHT_RATIO, 2.0)
    return ratio >= COL_OVERLAP_RATIO or dist <= tol, ratio


# 把一行的单元格分配到各列。分不上、或者顺序交叉，都返回 None。
# loose=True 时按「离哪列近」放宽，供表头回推使用（表头常与数据行错位）。
def _map_cells(cells, cols, height, loose=False):
    bounds = [_col_bounds(o) for o in cols]
    if loose:
        return _map_loose_by_distance(cells, bounds, height)
    mapping = []
    start = 0  # 格子按 x 排序，列也只能往后找，省掉重复比较
    for cell in cells:
        best, best_ratio = None, 0.0
        for ci in range(start, len(bounds)):
            b = bounds[ci]
            if best is not None and b[0] > cell["box"][2]:
                break  # 后面的列都在格子右边了，看了也没用
            ok, ratio = _cell_col_fit(cell, b, height)
            if ok and (best is None or ratio > best_ratio):
                best, best_ratio = ci, ratio
        if best is None:
            return None
        mapping.append(best)
        start = best + 1
    return mapping


def _map_loose_by_distance(cells, bounds, height):
    mapping = []
    start = 0
    for cell in cells:
        best, best_ratio = None, 0.0
        for ci in range(start, len(bounds)):
            b = bounds[ci]
            col_width = max(b[1] - b[0], 1.0)
            dist = abs((cell["box"][0] + cell["box"][2]) / 2 - (b[0] + b[1]) / 2)
            if dist > max(col_width * 1.2, height * 3.0, 2.0):
                continue
            ratio = 1.0 - dist / max(col_width, 1.0)
            if best is None or ratio > best_ratio:
                best, best_ratio = ci, ratio
        if best is None:
            return None
        mapping.append(best)
        start = best + 1
    return mapping


# 首行能不能当表头：每个格子都得和它落到的列有明显重叠，
# 只是「勉强够得着」说明它多半是表格前面的另一行字。
def _header_fits(cells, cols, height):
    mapping = _map_cells(cells, cols, height, loose=True)
    if mapping is None:
        return False
    bounds = [_col_bounds(o) for o in cols]
    for cell, ci in zip(cells, mapping):
        _, ratio = _cell_col_fit(cell, bounds[ci], height)
        if ratio >= HEADER_OVERLAP:
            continue
        width = cell["box"][2] - cell["box"][0]
        col_width = bounds[ci][1] - bounds[ci][0]
        if width <= col_width * HEADER_WIDTH_RATIO:
            continue  # 宽度相当，只是位置偏移，仍按表头看
        return False
    return True


# 新建一个表格区域
def _new_region(r, cells, height):
    return {
        "rows": [[r, list(range(len(cells)))]],
        "cols": [{"left": [c["box"][0]], "right": [c["box"][2]]} for c in cells],
        "tops": [min(c["box"][1] for c in cells)],
        "bottoms": [max(c["box"][3] for c in cells)],
        "height": height,
        "extra": [],  # 单元格内的续行：[{"row", "col", "text", "index"}]
        "span": None,  # 末尾的跨列单块行（可能被撤回）
    }


# 与区域最后一行是否断开了（垂直方向不连续）
def _is_detached(region, cells):
    top = min(c["box"][1] for c in cells)
    gap = top - region["bottoms"][-1]
    pitches = [
        region["tops"][i] - region["tops"][i - 1] for i in range(1, len(region["tops"]))
    ]
    pitch = median(pitches) if pitches else region["height"] * 3
    limit = max(pitch * GAP_SPLIT_RATIO, region["height"] * GAP_SPLIT_HEIGHT)
    return gap > limit


def _append_extra(region, r, ci, cell):
    region["extra"].append(
        {
            "row": len(region["rows"]) - 1,
            "col": ci,
            "text": cell["text"],
            "index": r,
        }
    )
    region["bottoms"][-1] = max(region["bottoms"][-1], cell["box"][3])


# 把一行单块的文字并入上一行某个单元格（单元格内换行）
def _add_continuation(region, r, cell, rows_cells):
    gap = cell["box"][1] - region["bottoms"][-1]
    if gap > region["height"] * CONTINUE_GAP_RATIO:
        return False
    width = max(cell["box"][2] - cell["box"][0], 1)
    for ci, obs in enumerate(region["cols"]):
        cl, cr = _col_bounds(obs)
        overlap = min(cell["box"][2], cr) - max(cell["box"][0], cl)
        if overlap >= width * CONTINUE_OVERLAP:
            _append_extra(region, r, ci, cell)
            return True
    # 列锚点可能还偏窄（比如居中表头留下的），退回「上一行实际的格子」再比一次。
    # 上一行是跨列行时不比：那多半是表格里的分组说明，续行贴上去会把结构搞乱。
    if region["span"] is None and region["rows"]:
        prev_r, prev_map = region["rows"][-1]
        for ci, c in zip(prev_map, rows_cells[prev_r]):
            # 续行应该落在上一行那个格子的范围内；页脚之类比格子还宽或偏出去的除外
            tol = (c["box"][2] - c["box"][0]) * 0.1 + 2
            if (
                cell["box"][0] >= c["box"][0] - tol
                and cell["box"][2] <= c["box"][2] + tol
            ):
                _append_extra(region, r, ci, cell)
                return True
    return False


# 行里只检出一个格子时，补进表格区域（该行其它格是空白或漏检）。
# 只认没有跨到相邻列的格子；横跨整行的一行字不算。
def _add_single_row(region, r, cell):
    bounds = [_col_bounds(o) for o in region["cols"]]
    x0, x1 = cell["box"][0], cell["box"][2]
    for ci, (cl, cr) in enumerate(bounds):
        left_limit = (bounds[ci - 1][1] + cl) / 2 if ci > 0 else float("-inf")
        right_limit = (
            (cr + bounds[ci + 1][0]) / 2 if ci < len(bounds) - 1 else float("inf")
        )
        if x0 < left_limit or x1 > right_limit:
            continue  # 跨到了相邻列
        ok, _ = _cell_col_fit(cell, (cl, cr), region["height"])
        if ok:
            region["rows"].append([r, [ci]])
            region["tops"].append(cell["box"][1])
            region["bottoms"].append(cell["box"][3])
            return True
    return False


# 整行只有一块、却横跨了多列：可能是表格里的截面行/整行说明。
# 先收下，如果它后面没有续行（多半是表格下方的一行字），收尾时再撤回。
def _add_span_row(region, r, cell):
    left = _col_bounds(region["cols"][0])[0]
    right = _col_bounds(region["cols"][-1])[1]
    margin = region["height"]
    if cell["box"][0] < left - margin or cell["box"][2] > right + margin:
        return False
    region["rows"].append([r, [0]])
    region["tops"].append(cell["box"][1])
    region["bottoms"].append(cell["box"][3])
    region["span"] = len(region["rows"]) - 1
    return True


# 自上而下扫描所有行，切出若干表格区域
def _detect_regions(rows_cells):
    heights = sorted(
        c["box"][3] - c["box"][1] for cells in rows_cells for c in cells
    )
    tall_limit = heights[len(heights) // 2] * TALL_BLOCK_RATIO if heights else 0
    regions = []
    cur = None
    for r, cells in enumerate(rows_cells):
        if (
            len(cells) == 1
            and tall_limit > 0
            and cells[0]["box"][3] - cells[0]["box"][1] > tall_limit
        ):
            continue  # 竖排边注、水印这类巨高块：既不进表，也不打断当前区域
        if len(cells) < MIN_COLS:  # 单块行：可能是续行、空格子，也可能是正文
            if cur is not None and len(cells) == 1 and not _is_detached(cur, cells):
                if _add_continuation(cur, r, cells[0], rows_cells):
                    continue
                if _add_single_row(cur, r, cells[0]) or _add_span_row(cur, r, cells[0]):
                    continue
            cur = None
            continue
        height = _median([c["box"][3] - c["box"][1] for c in cells])
        if cur is None:
            cur = _new_region(r, cells, height)
            regions.append(cur)
            continue
        if _is_detached(cur, cells):
            cur = _new_region(r, cells, height)
            regions.append(cur)
            continue
        mapping = _map_cells(cells, cur["cols"], cur["height"])
        if mapping is None and len(cur["rows"]) == 1:
            # 第一行可能是个居中的表头：它自己的格框窄、落在列中间，拿它当列锚点，
            # 下面的数据行就对不上。这时反过来用当前行建列，再看上一行能不能当表头。
            head_r = cur["rows"][0][0]
            head_cells = rows_cells[head_r]
            trial = _new_region(r, cells, height)
            head_map = _map_cells(head_cells, trial["cols"], height, loose=True)
            if head_map is not None and _header_fits(head_cells, trial["cols"], height):
                trial["rows"].insert(0, [head_r, head_map])
                trial["tops"].insert(0, cur["tops"][0])
                trial["bottoms"].insert(0, cur["bottoms"][0])
                regions[-1] = cur = trial
                continue
        if mapping is None:  # 列对不上，另起一张表
            cur = _new_region(r, cells, height)
            regions.append(cur)
            continue
        cur["rows"].append([r, mapping])
        cur["tops"].append(min(c["box"][1] for c in cells))
        cur["bottoms"].append(max(c["box"][3] for c in cells))
        cur["span"] = None  # 后面还有正常行，跨列行就坐实了
        for ci, cell in zip(mapping, cells):
            col = cur["cols"][ci]
            insort(col["left"], cell["box"][0])
            insort(col["right"], cell["box"][2])
        # 单元格换行有时出现在锚点行上方（DATE/TYPE 垂直居中，多行文字从上面开始）：
        # 把紧贴在上面的单格行并进新行的对应格子（首列的不并，那是下一行的行首）
        new_top = min(c["box"][1] for c in cells)
        prev_top = new_top
        while len(cur["rows"]) >= 2 and len(cur["rows"][-2][1]) == 1:
            pr = cur["rows"][-2][0]
            pcells = rows_cells[pr]
            if len(pcells) != 1:
                break
            c = pcells[0]
            if prev_top - c["box"][3] > cur["height"] * CONTINUE_GAP_RATIO:
                break
            target = None
            for ci, nc in zip(mapping, cells):
                tol = (nc["box"][2] - nc["box"][0]) * 0.1 + 2
                if (
                    ci != 0
                    and c["box"][0] >= nc["box"][0] - tol
                    and c["box"][2] <= nc["box"][2] + tol
                ):
                    target = ci
                    break
            if target is None:
                break
            cur["rows"].pop(-2)
            cur["tops"].pop(-2)
            cur["bottoms"].pop(-2)
            cur["extra"].append(
                {
                    "row": len(cur["rows"]) - 1,
                    "col": target,
                    "text": c["text"],
                    "index": pr,
                    "before": True,
                }
            )
            prev_top = c["box"][1]
    # 收尾：末尾孤零零的跨列行多半是表格下面的一行字，撤掉
    for reg in regions:
        if reg["span"] is not None and reg["span"] == len(reg["rows"]) - 1:
            last = reg["span"]
            reg["rows"].pop()
            reg["tops"].pop()
            reg["bottoms"].pop()
            reg["span"] = None
            # 挂在被撤行上的续行一起撤掉，否则它的行号会越界
            reg["extra"] = [e for e in reg["extra"] if e["row"] != last]
    return regions


# 首行是否像表头：用其余各行的列位置回推，对不上就当它是表格前的文字
def _drop_fake_header(region, rows_cells):
    rows = region["rows"]
    if len(rows) < 3:
        return rows  # 行数太少，不做判断，首行按表头用
    if any(e["row"] == 0 for e in region["extra"]):  # 首行有续行并入，别再拆开
        return rows
    cols = [{"left": [], "right": []} for _ in region["cols"]]
    for r, mapping in rows[1:]:
        for ci, cell in zip(mapping, rows_cells[r]):
            insort(cols[ci]["left"], cell["box"][0])
            insort(cols[ci]["right"], cell["box"][2])
    if not all(c["left"] for c in cols):
        return rows
    if not _header_fits(rows_cells[rows[0][0]], cols, region["height"]):
        return rows[1:]
    return rows


# 一组表格行是否其实是多栏正文
def _is_prose(region, rows_cells, rows):
    if len(rows) < PROSE_MIN_ROWS:
        return False
    bounds = [_col_bounds(o) for o in region["cols"]]
    lengths, fills = [], []
    punct = 0
    for r, mapping in rows:
        for ci, cell in zip(mapping, rows_cells[r]):
            text = cell["text"]
            if not text:
                continue
            lengths.append(len(text))
            cl, cr = bounds[ci]
            fills.append((cell["box"][2] - cell["box"][0]) / max(cr - cl, 1.0))
            if text[-1] in PUNCT_END:
                punct += 1
    if not lengths:
        return False
    mid = median(sorted(lengths))
    score = 2 if mid >= PROSE_LEN_HIGH else (1 if mid >= PROSE_LEN_MID else 0)
    if median(sorted(fills)) >= PROSE_FILL:
        score += 1
    if punct >= len(lengths) * PROSE_PUNCT:
        score += 1
    return score >= PROSE_SCORE


# 把一个表格区域摊平成二维表
def _build_table(region, rows_cells):
    rows = region["rows"]
    if len(rows) < MIN_ROWS:
        return None
    ncol = len(region["cols"])
    grid = []
    for r, mapping in rows:
        row = [""] * ncol
        for ci, cell in zip(mapping, rows_cells[r]):
            row[ci] = cell["text"]
        grid.append(row)
    # 单元格内的续行并入对应格子：后置的接在后面，前置的（锚点行上方那几行）接在前面
    for extra in region["extra"]:
        if extra.get("before"):
            continue
        row = grid[extra["row"]]
        text = row[extra["col"]]
        if text:
            sep = word_separator(text[-1], extra["text"][0])
            row[extra["col"]] = text + sep + extra["text"]
        else:
            row[extra["col"]] = extra["text"]
    for extra in reversed(region["extra"]):
        if not extra.get("before"):
            continue
        row = grid[extra["row"]]
        text = row[extra["col"]]
        if text:
            sep = word_separator(extra["text"][-1], text[0])
            row[extra["col"]] = extra["text"] + sep + text
        else:
            row[extra["col"]] = extra["text"]
    # 表头校验：判断不了就整段保留
    keep = _drop_fake_header(region, rows_cells)
    if len(keep) < len(rows):
        offset = len(grid) - len(keep)
        grid = grid[offset:]
        rows = keep
    if len(rows) < MIN_ROWS:
        return None
    if _is_prose(region, rows_cells, rows):
        return None
    return {
        "rowIndexes": [r for r, _ in rows],
        "extraRows": [e["index"] for e in region["extra"]],
        "header": grid[0],
        "rows": grid[1:],
    }


# 从文本块列表重建表格。一页里可能有多张表。
# 参数 items ： [ ( (x0, y0, x1, y1), "文本" ), ... ]
# 返回： None（不像表格） 或 字典：
#   "groups": 行分组（每个元素为属于该行的块下标列表）
#   "tables": 表格列表，每项含
#       "rowIndexes": 该表占用的行下标（连续）
#       "extraRows":  并入单元格的续行下标
#       "header":     表头各单元格的文本
#       "rows":       数据行各单元格的文本，二层列表
def parseTables(items):
    # 过滤空文本块，并记录其下标，使返回值中的下标仍指向传入的原始列表
    indexes = [i for i, item in enumerate(items) if item[1]]
    items = [(tuple(items[i][0]), items[i][1]) for i in indexes]
    if len(items) < MIN_ROWS * MIN_COLS:
        return None
    groups = group_rows(items)
    rows_cells = [merge_cells(items, row) for row in groups]
    tables = []
    for region in _detect_regions(rows_cells):
        table = _build_table(region, rows_cells)
        if table:
            tables.append(table)
    if not tables:
        return None
    return {"groups": [[indexes[j] for j in row] for row in groups], "tables": tables}


# 转义 Markdown 表格单元格中的特殊字符。
# 反斜杠必须先转义，否则原文里的 "\|" 会变成 "\" + 分隔符，把表格拆坏。
def _escapeCell(text):
    text = text.replace("\\", "\\\\").replace("|", "\\|")
    return text.replace("\n", " ").strip()


# 拼接为 Markdown 表格
def toMarkdown(header, rows):
    out = ["| " + " | ".join(_escapeCell(t) for t in header) + " |"]
    out.append("| " + " | ".join(["---"] * len(header)) + " |")
    for row in rows:
        out.append("| " + " | ".join(_escapeCell(t) for t in row) + " |")
    return "\n".join(out)
