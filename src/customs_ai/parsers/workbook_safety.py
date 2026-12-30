"""Workbook metadata primitives shared by readers that rely on visible cells."""

from bisect import bisect_left

from openpyxl.utils.cell import column_index_from_string, get_column_letter, range_boundaries

from customs_ai.parsers.models import ParsedCell, ParsedSheet


def is_formula(cell: ParsedCell) -> bool:
    return (cell.is_formula or cell.data_type.lower() == "f"
            or isinstance(cell.raw_value, str) and cell.raw_value.lstrip().startswith("="))


def sheet_grid(sheet: ParsedSheet):
    """Reject internally inconsistent coordinates and merges before selection."""
    grid = {}
    for cell in sheet.cells:
        if (cell.row < 1 or cell.column < 1 or cell.row > 1048576 or cell.column > 16384
                or cell.coordinate != f"{get_column_letter(cell.column)}{cell.row}"
                or (cell.row, cell.column) in grid):
            raise ValueError("Invalid cell metadata")
        grid[cell.row, cell.column] = cell
    ranges = []
    for raw_range in sheet.merged_ranges:
        left, top, right, bottom = range_boundaries(raw_range)
        if (None in (left, top, right, bottom) or not 1 <= left <= right <= 16384
                or not 1 <= top <= bottom <= 1048576):
            raise ValueError("Invalid merged metadata")
        ranges.append((left, top, right, bottom))
    # Printed declarations can have thousands of merges. Only inspect intersecting rows.
    active = []
    positions = sorted(grid)
    for left, top, right, bottom in sorted(ranges, key=lambda bounds: bounds[1]):
        active = [bounds for bounds in active if bounds[3] >= top]
        if any(left <= r and right >= l for l, _, r, _ in active):
            raise ValueError("Overlapping merged metadata")
        active.append((left, top, right, bottom))
        index = bisect_left(positions, (top, left))
        while index < len(positions) and positions[index][0] <= bottom:
            row, col = positions[index]
            if left <= col <= right and (row, col) != (top, left) and grid[row, col].raw_value is not None:
                raise ValueError("Populated merged interior")
            index += 1
    hidden = {column_index_from_string(col) for col in sheet.hidden_columns}
    if any(not 1 <= col <= 16384 for col in hidden) or any(row < 1 for row in sheet.hidden_rows):
        raise ValueError("Invalid visibility metadata")
    return grid, ranges, hidden


def visible_workbook_text(sheet: ParsedSheet):
    if sheet.state != "visible":
        return
    grid, ranges, hidden_columns = sheet_grid(sheet)
    hidden_rows = set(sheet.hidden_rows)
    hidden_merges = [(left, top, right, bottom) for left, top, right, bottom in ranges
                     if any(top <= row <= bottom for row in hidden_rows)
                     or any(left <= col <= right for col in hidden_columns)]
    for (row, col), cell in sorted(grid.items()):
        if (row not in hidden_rows and col not in hidden_columns and not is_formula(cell)
                and isinstance(cell.raw_value, str)
                and not any(left <= col <= right and top <= row <= bottom
                            for left, top, right, bottom in hidden_merges)):
            yield cell.raw_value
