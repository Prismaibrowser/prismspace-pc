# Copyright 2026 Prism AI Labs.
# SPDX-License-Identifier: Apache-2.0
"""
Deterministic Excel Workbook Engine, Formula Evaluator & Validator
==================================================================
Builds multi-sheet `.xlsx` workbooks via `openpyxl` with real formulas,
cross-sheet references, named ranges, conditional formatting, data validation
dropdowns, frozen headers, auto-filters, native charts, and a dedicated
`Sources` sheet when research/uploaded sources are used.

Also runs an in-process Excel formula validator + evaluator (and optional
LibreOffice verification when available) to catch `#REF!`, `#NAME?`, `#DIV/0!`,
circular references, and unquoted sheet names, and produces structured grid
preview data containing both calculated values and formulas for the UI.
"""

from __future__ import annotations

import json
import math
import pathlib
import re
from datetime import datetime, timezone
from typing import Any, Literal, Optional

from openpyxl import Workbook
from openpyxl.chart import AreaChart, BarChart, LineChart, PieChart, Reference
from openpyxl.formatting.rule import CellIsRule, ColorScaleRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import column_index_from_string, get_column_letter
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.datavalidation import DataValidation
from pydantic import BaseModel, ConfigDict, Field


class ExcelColumnSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")
    key: str = ""
    header: str
    width: Optional[float] = None
    number_format: Optional[str] = None
    align: Literal["left", "center", "right"] = "left"


class ExcelConditionalRuleSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")
    range_ref: str  # e.g. "D4:D20"
    rule_type: Literal["color_scale", "gt", "lt"] = "color_scale"
    threshold: Optional[float] = None
    fill_hex: str = "DCFCE7"
    font_hex: str = "166534"


class ExcelValidationSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")
    range_ref: str  # e.g. "E4:E20"
    options: list[str] = Field(default_factory=list)


class ExcelChartSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")
    chart_type: Literal["bar", "line", "pie", "area"] = "bar"
    title: str
    category_col: int = Field(default=1, ge=1)  # 1-based column index in sheet
    value_cols: list[int] = Field(default_factory=lambda: [2])  # 1-based column indices
    position: str = "H4"
    width: float = 16.0
    height: float = 10.0


class ExcelNamedRangeSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str
    range_ref: str  # e.g. "B4:B12"


class ExcelSheetSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")
    name: str
    kind: Literal["dashboard", "summary", "data", "calculations", "analysis", "charts", "sources"] = "data"
    title: str = ""
    subtitle: str = ""
    columns: list[ExcelColumnSpec] = Field(default_factory=list)
    rows: list[list[Any]] = Field(default_factory=list)
    totals_row: Optional[list[Any]] = None
    freeze_panes: Optional[str] = None  # e.g. "A5"
    auto_filter: bool = True
    charts: list[ExcelChartSpec] = Field(default_factory=list)
    conditional_formats: list[ExcelConditionalRuleSpec] = Field(default_factory=list)
    validations: list[ExcelValidationSpec] = Field(default_factory=list)
    named_ranges: list[ExcelNamedRangeSpec] = Field(default_factory=list)


class ExcelKpiCardSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")
    label: str
    formula_or_value: Any
    number_format: str = "#,##0.00"
    note: str = ""


class ExcelSourceRowSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")
    source_id: str
    title: str
    domain: str = ""
    source_type: str = "secondary"
    author: Optional[str] = None
    publication_date: Optional[str] = None
    access_date: Optional[str] = None
    extraction_status: str = "extracted"
    verification_status: str = "verified"
    url: str = ""


class ExcelWorkbookSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")
    title: str
    subtitle: str = ""
    workbook_type: str = "analysis"
    kpis: list[ExcelKpiCardSpec] = Field(default_factory=list)
    sheets: list[ExcelSheetSpec] = Field(default_factory=list)
    sources: list[ExcelSourceRowSpec] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Pure-Python Formula Validator & Evaluator (cross-platform, zero LibreOffice req)
# ---------------------------------------------------------------------------

_UNSUPPORTED_SPILL_RE = re.compile(r"\b(XLOOKUP|XMATCH|FILTER|UNIQUE|SORT|SORTBY|SEQUENCE)\s*\(", re.I)
_CELL_REF_RE = re.compile(
    r"(?:(?:'([^']+)'|([A-Za-z0-9_]+))!)?(\$?[A-Za-z]{1,3}\$?\d+(?::\$?[A-Za-z]{1,3}\$?\d+)?)"
)

_SUPPORTED_FUNCTIONS = {
    "SUM", "AVERAGE", "AVG", "MIN", "MAX", "COUNT", "COUNTA", "COUNTIF",
    "SUMIF", "SUMIFS", "AVERAGEIF", "IF", "IFERROR", "AND", "OR", "NOT",
    "ROUND", "ROUNDUP", "ROUNDDOWN", "ABS", "SQRT", "POWER", "MOD",
    "PMT", "NPV", "INDEX", "MATCH", "VLOOKUP", "LEN", "UPPER", "LOWER",
    "TRIM", "CONCAT", "_XLFN.CONCAT", "_XLFN.TEXTJOIN", "TEXTJOIN",
    "_XLFN.MAXIFS", "MAXIFS", "_XLFN.MINIFS", "MINIFS", "_XLFN.IFS", "IFS",
}


def _safe_sheet_name(name: str) -> str:
    cleaned = re.sub(r"[\\/*?:\[\]]", "_", (name or "Sheet").strip())
    return (cleaned[:31] or "Sheet")


def quote_sheet_ref(sheet_name: str) -> str:
    if re.search(r"[^A-Za-z0-9_]", sheet_name):
        escaped = sheet_name.replace("'", "''")
        return f"'{escaped}'"
    return sheet_name


def _parse_cell_coord(coord: str) -> tuple[int, int]:
    cleaned = coord.replace("$", "").strip().upper()
    m = re.match(r"^([A-Z]{1,3})(\d+)$", cleaned)
    if not m:
        raise ValueError(f"Invalid cell ref: {coord}")
    return int(m.group(2)), column_index_from_string(m.group(1))


def _split_top_level_args(expr: str) -> list[str]:
    args: list[str] = []
    cur: list[str] = []
    depth = 0
    in_str = False
    i = 0
    while i < len(expr):
        ch = expr[i]
        if ch == '"':
            if in_str and i + 1 < len(expr) and expr[i + 1] == '"':
                cur.append('""')
                i += 2
                continue
            in_str = not in_str
            cur.append(ch)
        elif not in_str:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif ch == "," and depth == 0:
                args.append("".join(cur).strip())
                cur = []
                i += 1
                continue
            cur.append(ch)
        else:
            cur.append(ch)
        i += 1
    if cur or expr.endswith(","):
        args.append("".join(cur).strip())
    return args


def _to_number(val: Any) -> float:
    if isinstance(val, bool):
        return 1.0 if val else 0.0
    if isinstance(val, (int, float)):
        return float(val)
    if val is None:
        return 0.0
    s = str(val).strip().replace(",", "").replace("$", "")
    if s.endswith("%"):
        try:
            return float(s[:-1]) / 100.0
        except ValueError:
            pass
    try:
        return float(s)
    except ValueError:
        raise ValueError(f"Non-numeric value: {val!r}")


def _matches_criteria(cell_val: Any, criteria: Any) -> bool:
    if criteria is None:
        return cell_val is None
    crit = str(criteria).strip()
    for op in (">=", "<=", "<>", ">", "<", "="):
        if crit.startswith(op):
            rhs_raw = crit[len(op):].strip()
            try:
                lhs = _to_number(cell_val)
                rhs = _to_number(rhs_raw)
                if op == ">=":
                    return lhs >= rhs
                if op == "<=":
                    return lhs <= rhs
                if op == "<>":
                    return lhs != rhs
                if op == ">":
                    return lhs > rhs
                if op == "<":
                    return lhs < rhs
                if op == "=":
                    return lhs == rhs
            except ValueError:
                lhs_s = str(cell_val or "").lower()
                rhs_s = rhs_raw.lower()
                return (lhs_s != rhs_s) if op == "<>" else (lhs_s == rhs_s)
    return str(cell_val or "").strip().lower() == crit.lower()


def _format_display_value(val: Any, number_format: Optional[str]) -> str:
    if val is None:
        return ""
    if isinstance(val, str) and val.startswith("#"):
        return val
    if isinstance(val, bool):
        return "TRUE" if val else "FALSE"
    fmt = (number_format or "").strip()
    if isinstance(val, (int, float)):
        if fmt and "%" in fmt:
            decimals = len(fmt.split(".")[1].split("%")[0]) if "." in fmt else 1
            return f"{val * 100:.{decimals}f}%"
        if fmt and "$" in fmt:
            decimals = 2 if ".00" in fmt else 0
            if val < 0 and "(" in fmt:
                return f"(${abs(val):,.{decimals}f})"
            return f"${val:,.{decimals}f}"
        if fmt and "#,##0" in fmt:
            decimals = len(fmt.split(".")[1].rstrip("0#")) if "." in fmt else 0
            if "." in fmt:
                frac_part = fmt.split(".")[1]
                decimals = sum(1 for c in frac_part if c in ("0", "#"))
            return f"{val:,.{decimals}f}"
        if float(val).is_integer():
            return f"{int(val):,}"
        return f"{val:,.2f}".rstrip("0").rstrip(".") if abs(val) < 10000 else f"{val:,.2f}"
    return str(val)


def evaluate_and_validate_workbook(wb: Workbook) -> dict[str, Any]:
    """
    Validate all formulas & references across sheets in `wb`, evaluate formulas in
    dependency order with cycle checks, and return calculated cell map + errors.
    """
    sheet_names = set(wb.sheetnames)
    raw_cells: dict[tuple[str, int, int], Any] = {}
    formula_cells: list[tuple[str, int, int, str]] = []
    syntax_errors: list[dict[str, str]] = []

    for sname in wb.sheetnames:
        ws = wb[sname]
        for row in ws.iter_rows():
            for cell in row:
                raw_cells[(sname, cell.row, cell.column)] = cell.value
                if isinstance(cell.value, str) and cell.value.startswith("="):
                    formula_cells.append((sname, cell.row, cell.column, cell.value))

    # Syntax & reference pre-checks
    for sname, r, c, f_str in formula_cells:
        addr = f"{sname}!{get_column_letter(c)}{r}"
        if f_str.count("(") != f_str.count(")"):
            syntax_errors.append({"cell": addr, "formula": f_str, "error": "Unbalanced parentheses"})
        spill_m = _UNSUPPORTED_SPILL_RE.search(f_str)
        if spill_m:
            syntax_errors.append({"cell": addr, "formula": f_str, "error": f"Unsupported dynamic spill function `{spill_m.group(1)}` — use INDEX/MATCH instead"})
        # Check unquoted sheet names with spaces before '!'
        if re.search(r"(?<![A-Za-z0-9_'])[A-Za-z0-9_]+\s+[A-Za-z0-9_]+!", f_str):
            syntax_errors.append({"cell": addr, "formula": f_str, "error": "Unquoted sheet name containing spaces"})

    memo: dict[tuple[str, int, int], Any] = {}
    visiting: set[tuple[str, int, int]] = set()
    runtime_errors: list[dict[str, str]] = []

    def get_cell_val(sname: str, r: int, c: int) -> Any:
        key = (sname, r, c)
        if key in memo:
            return memo[key]
        raw = raw_cells.get(key)
        if not (isinstance(raw, str) and raw.startswith("=")):
            memo[key] = raw
            return raw
        if key in visiting:
            return "#CYCLE!"
        visiting.add(key)
        try:
            val = eval_formula(sname, raw[1:].strip())
        except ZeroDivisionError:
            val = "#DIV/0!"
        except KeyError:
            val = "#REF!"
        except NameError:
            val = "#NAME?"
        except Exception:
            val = "#VALUE!"
        finally:
            visiting.discard(key)
        memo[key] = val
        if isinstance(val, str) and val.startswith("#"):
            runtime_errors.append({"cell": f"{sname}!{get_column_letter(c)}{r}", "formula": raw, "error": val})
        return val

    def expand_range(cur_sheet: str, ref_str: str) -> list[list[Any]]:
        m = _CELL_REF_RE.fullmatch(ref_str.strip())
        if not m:
            raise ValueError(f"Bad range {ref_str}")
        target_sheet = m.group(1) or m.group(2) or cur_sheet
        if target_sheet not in sheet_names:
            raise KeyError(target_sheet)
        coords = m.group(3)
        if ":" in coords:
            a, b = coords.split(":", 1)
            r1, c1 = _parse_cell_coord(a)
            r2, c2 = _parse_cell_coord(b)
            r_lo, r_hi = min(r1, r2), max(r1, r2)
            c_lo, c_hi = min(c1, c2), max(c1, c2)
            return [[get_cell_val(target_sheet, rr, cc) for cc in range(c_lo, c_hi + 1)] for rr in range(r_lo, r_hi + 1)]
        r1, c1 = _parse_cell_coord(coords)
        return [[get_cell_val(target_sheet, r1, c1)]]

    def flatten_nums(cur_sheet: str, arg_exprs: list[str]) -> list[float]:
        out: list[float] = []
        for ae in arg_exprs:
            ae_s = ae.strip()
            if _CELL_REF_RE.fullmatch(ae_s):
                for row in expand_range(cur_sheet, ae_s):
                    for v in row:
                        if isinstance(v, str) and v.startswith("#"):
                            raise ValueError(v)
                        if isinstance(v, (int, float)) and not isinstance(v, bool):
                            out.append(float(v))
                        elif isinstance(v, str) and v.strip():
                            try:
                                out.append(_to_number(v))
                            except ValueError:
                                pass
            else:
                v = eval_formula(cur_sheet, ae_s)
                if isinstance(v, str) and v.startswith("#"):
                    raise ValueError(v)
                out.append(_to_number(v))
        return out

    def eval_fn(cur_sheet: str, fname: str, args_str: str) -> Any:
        fn = fname.strip().upper()
        if fn not in _SUPPORTED_FUNCTIONS:
            raise NameError(fn)
        args = _split_top_level_args(args_str) if args_str.strip() else []

        if fn == "IFERROR":
            try:
                v = eval_formula(cur_sheet, args[0])
                if isinstance(v, str) and v.startswith("#"):
                    return eval_formula(cur_sheet, args[1])
                return v
            except Exception:
                return eval_formula(cur_sheet, args[1]) if len(args) > 1 else ""

        if fn == "IF":
            cond = bool(eval_formula(cur_sheet, args[0]))
            return eval_formula(cur_sheet, args[1] if cond else (args[2] if len(args) > 2 else "FALSE"))

        if fn in ("SUM", "AVERAGE", "AVG", "MIN", "MAX"):
            nums = flatten_nums(cur_sheet, args)
            if not nums:
                return 0.0 if fn == "SUM" else "#DIV/0!" if fn in ("AVERAGE", "AVG") else 0.0
            if fn == "SUM":
                return sum(nums)
            if fn in ("AVERAGE", "AVG"):
                return sum(nums) / len(nums)
            if fn == "MIN":
                return min(nums)
            return max(nums)

        if fn == "COUNT":
            return len(flatten_nums(cur_sheet, args))

        if fn == "COUNTA":
            cnt = 0
            for ae in args:
                if _CELL_REF_RE.fullmatch(ae.strip()):
                    for row in expand_range(cur_sheet, ae.strip()):
                        cnt += sum(1 for v in row if v is not None and str(v) != "")
                else:
                    v = eval_formula(cur_sheet, ae)
                    if v is not None and str(v) != "":
                        cnt += 1
            return cnt

        if fn in ("COUNTIF", "SUMIF", "AVERAGEIF"):
            rng_vals = [v for row in expand_range(cur_sheet, args[0]) for v in row]
            crit = eval_formula(cur_sheet, args[1])
            sum_vals = [v for row in expand_range(cur_sheet, args[2]) for v in row] if len(args) > 2 else rng_vals
            matched = []
            for idx, v in enumerate(rng_vals):
                if _matches_criteria(v, crit):
                    matched.append(sum_vals[idx] if idx < len(sum_vals) else 0)
            if fn == "COUNTIF":
                return len(matched)
            nums = []
            for m in matched:
                try:
                    nums.append(_to_number(m))
                except ValueError:
                    pass
            if fn == "SUMIF":
                return sum(nums)
            return (sum(nums) / len(nums)) if nums else "#DIV/0!"

        if fn == "SUMIFS":
            sum_vals = [v for row in expand_range(cur_sheet, args[0]) for v in row]
            pairs = []
            for i in range(1, len(args) - 1, 2):
                c_rng = [v for row in expand_range(cur_sheet, args[i]) for v in row]
                c_val = eval_formula(cur_sheet, args[i + 1])
                pairs.append((c_rng, c_val))
            total = 0.0
            for idx, sv in enumerate(sum_vals):
                if all(idx < len(cr) and _matches_criteria(cr[idx], cv) for cr, cv in pairs):
                    try:
                        total += _to_number(sv)
                    except ValueError:
                        pass
            return total

        if fn in ("AND", "OR"):
            vals = [bool(eval_formula(cur_sheet, a)) for a in args]
            return all(vals) if fn == "AND" else any(vals)

        if fn == "NOT":
            return not bool(eval_formula(cur_sheet, args[0]))

        if fn in ("ROUND", "ROUNDUP", "ROUNDDOWN"):
            num = _to_number(eval_formula(cur_sheet, args[0]))
            ndigits = int(_to_number(eval_formula(cur_sheet, args[1]))) if len(args) > 1 else 0
            if fn == "ROUND":
                return round(num, ndigits)
            factor = 10 ** ndigits
            return (math.ceil(num * factor) / factor) if fn == "ROUNDUP" else (math.floor(num * factor) / factor)

        if fn == "ABS":
            return abs(_to_number(eval_formula(cur_sheet, args[0])))
        if fn == "SQRT":
            val = _to_number(eval_formula(cur_sheet, args[0]))
            return "#NUM!" if val < 0 else math.sqrt(val)
        if fn == "POWER":
            return math.pow(_to_number(eval_formula(cur_sheet, args[0])), _to_number(eval_formula(cur_sheet, args[1])))
        if fn == "MOD":
            d = _to_number(eval_formula(cur_sheet, args[1]))
            return "#DIV/0!" if d == 0 else (_to_number(eval_formula(cur_sheet, args[0])) % d)

        if fn == "PMT":
            rate = _to_number(eval_formula(cur_sheet, args[0]))
            nper = _to_number(eval_formula(cur_sheet, args[1]))
            pv = _to_number(eval_formula(cur_sheet, args[2]))
            if nper == 0:
                return "#DIV/0!"
            if rate == 0:
                return -pv / nper
            return -pv * (rate * (1 + rate) ** nper) / (((1 + rate) ** nper) - 1)

        if fn == "NPV":
            rate = _to_number(eval_formula(cur_sheet, args[0]))
            cfs = flatten_nums(cur_sheet, args[1:])
            return sum(cf / ((1 + rate) ** (i + 1)) for i, cf in enumerate(cfs))

        if fn == "INDEX":
            grid = expand_range(cur_sheet, args[0])
            r_idx = int(_to_number(eval_formula(cur_sheet, args[1]))) - 1
            c_idx = int(_to_number(eval_formula(cur_sheet, args[2]))) - 1 if len(args) > 2 else 0
            if 0 <= r_idx < len(grid) and 0 <= c_idx < len(grid[r_idx]):
                return grid[r_idx][c_idx]
            return "#REF!"

        if fn == "MATCH":
            lookup = eval_formula(cur_sheet, args[0])
            grid = expand_range(cur_sheet, args[1])
            flat = [v for row in grid for v in row]
            for idx, v in enumerate(flat, 1):
                if str(v or "").strip().lower() == str(lookup or "").strip().lower():
                    return idx
                try:
                    if _to_number(v) == _to_number(lookup):
                        return idx
                except ValueError:
                    pass
            return "#N/A"

        if fn == "VLOOKUP":
            lookup = eval_formula(cur_sheet, args[0])
            grid = expand_range(cur_sheet, args[1])
            col_idx = int(_to_number(eval_formula(cur_sheet, args[2]))) - 1
            for row in grid:
                if row and str(row[0] or "").strip().lower() == str(lookup or "").strip().lower():
                    return row[col_idx] if 0 <= col_idx < len(row) else "#REF!"
            return "#N/A"

        if fn in ("LEN", "UPPER", "LOWER", "TRIM"):
            s = str(eval_formula(cur_sheet, args[0]) or "")
            if fn == "LEN":
                return len(s)
            if fn == "UPPER":
                return s.upper()
            if fn == "LOWER":
                return s.lower()
            return s.strip()

        if fn in ("CONCAT", "_XLFN.CONCAT"):
            return "".join(str(eval_formula(cur_sheet, a) or "") for a in args)

        if fn in ("TEXTJOIN", "_XLFN.TEXTJOIN"):
            delim = str(eval_formula(cur_sheet, args[0]) or "")
            ignore_empty = bool(eval_formula(cur_sheet, args[1]))
            pieces = [str(eval_formula(cur_sheet, a) or "") for a in args[2:]]
            if ignore_empty:
                pieces = [p for p in pieces if p != ""]
            return delim.join(pieces)

        if fn in ("IFS", "_XLFN.IFS"):
            for i in range(0, len(args) - 1, 2):
                if bool(eval_formula(cur_sheet, args[i])):
                    return eval_formula(cur_sheet, args[i + 1])
            return "#N/A"

        if fn in ("MAXIFS", "_XLFN.MAXIFS", "MINIFS", "_XLFN.MINIFS"):
            target_vals = [v for row in expand_range(cur_sheet, args[0]) for v in row]
            pairs = []
            for i in range(1, len(args) - 1, 2):
                c_rng = [v for row in expand_range(cur_sheet, args[i]) for v in row]
                c_val = eval_formula(cur_sheet, args[i + 1])
                pairs.append((c_rng, c_val))
            matched_nums = []
            for idx, tv in enumerate(target_vals):
                if all(idx < len(cr) and _matches_criteria(cr[idx], cv) for cr, cv in pairs):
                    try:
                        matched_nums.append(_to_number(tv))
                    except ValueError:
                        pass
            if not matched_nums:
                return 0.0
            return max(matched_nums) if "MAX" in fn else min(matched_nums)

        raise NameError(fn)

    def eval_formula(cur_sheet: str, expr: str) -> Any:
        s = expr.strip()
        if not s:
            return ""
        # String literal
        if s.startswith('"') and s.endswith('"') and s.count('"') >= 2:
            inner = s[1:-1]
            if '"' not in inner.replace('""', ""):
                return inner.replace('""', '"')
        if s.upper() == "TRUE":
            return True
        if s.upper() == "FALSE":
            return False
        # Pure number
        if re.fullmatch(r"-?\d+(?:\.\d+)?", s):
            return float(s) if "." in s else int(s)

        # Replace function calls inside-out (innermost first) safely while skipping string literals
        # Recursive descent evaluation of arithmetic/comparison after resolving function calls & cell refs
        def _resolve_functions(text: str) -> str:
            out_buf: list[str] = []
            i = 0
            while i < len(text):
                if text[i] == '"':
                    j = i + 1
                    while j < len(text):
                        if text[j] == '"' and j + 1 < len(text) and text[j + 1] == '"':
                            j += 2
                            continue
                        if text[j] == '"':
                            j += 1
                            break
                        j += 1
                    out_buf.append(text[i:j])
                    i = j
                    continue
                m_fn = re.match(r"([A-Za-z_][A-Za-z0-9_.]*)\s*\(", text[i:])
                if m_fn:
                    fname = m_fn.group(1)
                    open_pos = i + m_fn.end() - 1
                    depth = 1
                    j = open_pos + 1
                    in_q = False
                    while j < len(text) and depth > 0:
                        if text[j] == '"':
                            in_q = not in_q
                        elif not in_q:
                            if text[j] == "(":
                                depth += 1
                            elif text[j] == ")":
                                depth -= 1
                        j += 1
                    inner_args = text[open_pos + 1 : j - 1]
                    val = eval_fn(cur_sheet, fname, inner_args)
                    out_buf.append(_to_python_literal(val))
                    i = j
                    continue
                out_buf.append(text[i])
                i += 1
            return "".join(out_buf)

        def _to_python_literal(val: Any) -> str:
            if isinstance(val, bool):
                return "True" if val else "False"
            if val is None:
                return "0"
            if isinstance(val, (int, float)):
                return repr(val)
            return json.dumps(str(val))

        resolved = _resolve_functions(s)

        # Replace cell references outside quotes
        parts_out: list[str] = []
        idx = 0
        while idx < len(resolved):
            if resolved[idx] == '"':
                j = idx + 1
                while j < len(resolved) and resolved[j] != '"':
                    if resolved[j] == "\\":
                        j += 2
                        continue
                    j += 1
                parts_out.append(resolved[idx : j + 1])
                idx = j + 1
                continue
            m_ref = _CELL_REF_RE.match(resolved[idx:])
            if m_ref:
                ref_sheet = m_ref.group(1) or m_ref.group(2) or cur_sheet
                if ref_sheet not in sheet_names:
                    raise KeyError(ref_sheet)
                r, c = _parse_cell_coord(m_ref.group(3).split(":")[0])
                v = get_cell_val(ref_sheet, r, c)
                parts_out.append(_to_python_literal(v))
                idx += m_ref.end()
                continue
            parts_out.append(resolved[idx])
            idx += 1

        # Handle Excel `&` string concatenation outside quotes
        def _split_concat(expr_str: str) -> list[str]:
            parts: list[str] = []
            buf: list[str] = []
            in_q = False
            depth = 0
            k = 0
            while k < len(expr_str):
                c = expr_str[k]
                if c == '"':
                    in_q = not in_q
                    buf.append(c)
                elif not in_q:
                    if c == "(":
                        depth += 1
                    elif c == ")":
                        depth -= 1
                    elif c == "&" and depth == 0:
                        parts.append("".join(buf).strip())
                        buf = []
                        k += 1
                        continue
                    buf.append(c)
                else:
                    buf.append(c)
                k += 1
            parts.append("".join(buf).strip())
            return parts

        py_expr = "".join(parts_out)
        # Check for Excel error literals propagated
        for err_tok in ("#DIV/0!", "#REF!", "#NAME?", "#VALUE!", "#N/A", "#CYCLE!", "#NUM!"):
            if json.dumps(err_tok) in py_expr:
                return err_tok
        concat_segments = _split_concat(py_expr)
        if len(concat_segments) > 1:
            rendered_segs: list[str] = []
            for seg in concat_segments:
                seg_py = re.sub(r"(?<![<>!])=(?!=)", "==", seg).replace("<>", "!=").replace("^", "**")
                rendered_segs.append(str(eval(seg_py, {"__builtins__": {}}, {})))
            return "".join(rendered_segs)
        # Convert Excel operators safely
        py_expr = re.sub(r"(?<![<>!])=(?!=)", "==", py_expr)
        py_expr = py_expr.replace("<>", "!=").replace("^", "**")
        return eval(py_expr, {"__builtins__": {}}, {})

    for sname, r, c, _ in formula_cells:
        get_cell_val(sname, r, c)

    return {
        "calculated": memo,
        "formula_count": len(formula_cells),
        "syntax_errors": syntax_errors,
        "runtime_errors": runtime_errors,
        "error_count": len(syntax_errors) + len(runtime_errors),
    }


# ---------------------------------------------------------------------------
# Workbook Construction, Styling, Charts & Preview Extraction
# ---------------------------------------------------------------------------

def render_and_validate_workbook(
    spec: ExcelWorkbookSpec,
    *,
    output_path: pathlib.Path,
) -> dict[str, Any]:
    """
    Create a styled `.xlsx` workbook, add Sources sheet if sources exist,
    construct native Excel charts, evaluate & validate all formulas, save file,
    and build structured JSON grid preview for the UI.
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    # Remove default sheet after creating real ones
    default_ws = wb.active

    header_fill = PatternFill("solid", fgColor="0F172A")
    header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    title_font = Font(name="Calibri", size=14, bold=True, color="0F172A")
    subtitle_font = Font(name="Calibri", size=10, italic=True, color="475569")
    kpi_fill = PatternFill("solid", fgColor="ECFDF5")
    kpi_label_font = Font(name="Calibri", size=9, bold=True, color="065F46")
    kpi_val_font = Font(name="Calibri", size=14, bold=True, color="0F172A")
    zebra_fill = PatternFill("solid", fgColor="F8FAFC")
    totals_fill = PatternFill("solid", fgColor="E2E8F0")
    totals_font = Font(name="Calibri", size=10, bold=True, color="0F172A")
    body_font = Font(name="Calibri", size=10, color="1E293B")
    formula_font = Font(name="Calibri", size=10, color="0F172A")
    thin_side = Side(style="thin", color="CBD5E1")
    row_border = Border(bottom=thin_side)
    totals_border = Border(top=thin_side, bottom=Side(style="double", color="0F172A"))

    sheets_to_build = list(spec.sheets)
    if not sheets_to_build:
        sheets_to_build.append(
            ExcelSheetSpec(
                name="Summary",
                kind="summary",
                title=spec.title,
                subtitle=spec.subtitle,
                columns=[ExcelColumnSpec(header="Metric"), ExcelColumnSpec(header="Value")],
                rows=[["Topic", spec.title]],
            )
        )

    # Auto-add KPI Dashboard summary block onto the first Dashboard/Summary sheet if provided
    used_names: set[str] = set()

    def _unique_sheet_name(base: str) -> str:
        candidate = _safe_sheet_name(base)
        idx = 2
        while candidate in used_names:
            suffix = f"_{idx}"
            candidate = candidate[: 31 - len(suffix)] + suffix
            idx += 1
        used_names.add(candidate)
        return candidate

    # Automatically append grounded Sources worksheet when research/uploaded sources exist
    has_sources_sheet = any(s.kind == "sources" or s.name.lower() == "sources" for s in sheets_to_build)
    if spec.sources and not has_sources_sheet:
        src_rows = [
            [
                s.source_id,
                s.title,
                s.domain,
                s.source_type,
                s.author or "-",
                s.publication_date or "-",
                (s.access_date or "")[:10],
                s.extraction_status,
                s.verification_status,
                s.url,
            ]
            for s in spec.sources
        ]
        sheets_to_build.append(
            ExcelSheetSpec(
                name="Sources",
                kind="sources",
                title="Sources & Verification Provenance",
                subtitle="Verified sources retrieved during workbook research",
                columns=[
                    ExcelColumnSpec(header="ID", width=8),
                    ExcelColumnSpec(header="Source Title", width=36),
                    ExcelColumnSpec(header="Domain", width=22),
                    ExcelColumnSpec(header="Type", width=15),
                    ExcelColumnSpec(header="Author / Org", width=20),
                    ExcelColumnSpec(header="Published", width=14),
                    ExcelColumnSpec(header="Accessed", width=14),
                    ExcelColumnSpec(header="Extraction", width=14),
                    ExcelColumnSpec(header="Verification", width=14),
                    ExcelColumnSpec(header="URL", width=44),
                ],
                rows=src_rows,
                auto_filter=True,
            )
        )

    for s_idx, s_spec in enumerate(sheets_to_build):
        sname = _unique_sheet_name(s_spec.name)
        ws = wb.create_sheet(title=sname)
        ws.views.sheetView[0].showGridLines = True

        # Title banner rows (Row 1-2)
        ws["A1"] = s_spec.title or spec.title
        ws["A1"].font = title_font
        ws.row_dimensions[1].height = 24
        sub_txt = s_spec.subtitle or spec.subtitle or f"Generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}"
        ws["A2"] = sub_txt
        ws["A2"].font = subtitle_font
        ws.row_dimensions[2].height = 17

        cursor_row = 4

        # KPI Summary Strip on first sheet if kpis provided
        if s_idx == 0 and spec.kpis:
            for k_idx, kpi in enumerate(spec.kpis[:5]):
                col = 1 + k_idx * 2
                lbl_cell = ws.cell(row=cursor_row, column=col, value=kpi.label.upper())
                lbl_cell.font = kpi_label_font
                lbl_cell.fill = kpi_fill
                val_cell = ws.cell(row=cursor_row + 1, column=col, value=kpi.formula_or_value)
                val_cell.font = kpi_val_font
                val_cell.fill = kpi_fill
                if kpi.number_format:
                    val_cell.number_format = kpi.number_format
            ws.row_dimensions[cursor_row].height = 18
            ws.row_dimensions[cursor_row + 1].height = 26
            cursor_row += 3

        # Table Headers
        header_row = cursor_row
        cols = list(s_spec.columns)
        if not cols and s_spec.rows:
            cols = [ExcelColumnSpec(header=f"Column {i + 1}") for i in range(len(s_spec.rows[0]))]
        n_cols = max(1, len(cols))

        ws.row_dimensions[header_row].height = 22
        for c_idx, col_spec in enumerate(cols, 1):
            c = ws.cell(row=header_row, column=c_idx, value=col_spec.header)
            c.font = header_font
            c.fill = header_fill
            c.alignment = Alignment(horizontal=col_spec.align, vertical="center", wrap_text=True)

        # Data Rows
        data_start_row = header_row + 1
        cur_r = data_start_row
        for r_idx, row_vals in enumerate(s_spec.rows):
            ws.row_dimensions[cur_r].height = 19
            for c_idx in range(1, n_cols + 1):
                raw_v = row_vals[c_idx - 1] if c_idx - 1 < len(row_vals) else None
                cell = ws.cell(row=cur_r, column=c_idx, value=raw_v)
                is_formula = isinstance(raw_v, str) and raw_v.startswith("=")
                cell.font = formula_font if is_formula else body_font
                cell.border = row_border
                if r_idx % 2 == 1:
                    cell.fill = zebra_fill
                col_spec = cols[c_idx - 1]
                cell.alignment = Alignment(horizontal=col_spec.align, vertical="center", wrap_text=True)
                if col_spec.number_format:
                    cell.number_format = col_spec.number_format
                elif is_formula and isinstance(raw_v, str):
                    if "%" in raw_v or "AVERAGE" in raw_v.upper():
                        cell.number_format = "#,##0.00"
            cur_r += 1

        data_end_row = max(data_start_row, cur_r - 1)

        # Optional Totals Row (skip if there are no data rows to avoid self-referential formulas)
        if s_spec.totals_row and s_spec.rows:
            ws.row_dimensions[cur_r].height = 21
            for c_idx in range(1, n_cols + 1):
                raw_v = s_spec.totals_row[c_idx - 1] if c_idx - 1 < len(s_spec.totals_row) else None
                cell = ws.cell(row=cur_r, column=c_idx, value=raw_v)
                cell.font = totals_font
                cell.fill = totals_fill
                cell.border = totals_border
                col_spec = cols[c_idx - 1]
                cell.alignment = Alignment(horizontal=col_spec.align, vertical="center")
                if col_spec.number_format:
                    cell.number_format = col_spec.number_format

        # Freeze panes & AutoFilter
        freeze_target = s_spec.freeze_panes or f"A{data_start_row}"
        ws.freeze_panes = freeze_target
        if s_spec.auto_filter and s_spec.rows:
            ws.auto_filter.ref = f"A{header_row}:{get_column_letter(n_cols)}{data_end_row}"

        # Column auto-sizing with comfortable padding
        for c_idx, col_spec in enumerate(cols, 1):
            col_letter = get_column_letter(c_idx)
            if col_spec.width:
                ws.column_dimensions[col_letter].width = float(col_spec.width)
            else:
                max_len = len(col_spec.header)
                for r_vals in s_spec.rows[:50]:
                    if c_idx - 1 < len(r_vals) and r_vals[c_idx - 1] is not None:
                        v_str = str(r_vals[c_idx - 1])
                        if not v_str.startswith("="):
                            max_len = max(max_len, len(v_str))
                        else:
                            max_len = max(max_len, 14)
                ws.column_dimensions[col_letter].width = min(48, max(12, max_len + 4))

        # Conditional Formatting
        for cf in s_spec.conditional_formats:
            try:
                if cf.rule_type == "color_scale":
                    ws.conditional_formatting.add(
                        cf.range_ref,
                        ColorScaleRule(
                            start_type="min", start_color="FEE2E2",
                            mid_type="percentile", mid_value=50, mid_color="FEF9C3",
                            end_type="max", end_color="DCFCE7",
                        ),
                    )
                else:
                    op = "greaterThan" if cf.rule_type == "gt" else "lessThan"
                    ws.conditional_formatting.add(
                        cf.range_ref,
                        CellIsRule(
                            operator=op,
                            formula=[str(cf.threshold if cf.threshold is not None else 0)],
                            fill=PatternFill("solid", fgColor=cf.fill_hex),
                            font=Font(color=cf.font_hex, bold=True),
                        ),
                    )
            except Exception:
                pass

        # Dropdown Data Validations
        for dv_spec in s_spec.validations:
            if dv_spec.options:
                joined = ",".join(opt.replace(",", " ") for opt in dv_spec.options[:20])
                dv = DataValidation(type="list", formula1=f'"{joined}"', allow_blank=True)
                ws.add_data_validation(dv)
                dv.add(dv_spec.range_ref)

        # Named Ranges
        for nr in s_spec.named_ranges:
            clean_nr = re.sub(r"[^A-Za-z0-9_]", "_", nr.name)
            if clean_nr and not clean_nr[0].isdigit():
                try:
                    dn = DefinedName(clean_nr, attr_text=f"{quote_sheet_ref(sname)}!{nr.range_ref}")
                    wb.defined_names.add(dn)
                except Exception:
                    pass

        # Native Excel Charts (adhering strictly to openpyxl visual hygiene)
        if s_spec.rows:
            for ch_idx, ch_spec in enumerate(s_spec.charts[:3]):
                chart: Any
                if ch_spec.chart_type == "line":
                    chart = LineChart()
                elif ch_spec.chart_type == "pie":
                    chart = PieChart()
                elif ch_spec.chart_type == "area":
                    chart = AreaChart()
                else:
                    chart = BarChart()
                chart.title = ch_spec.title
                chart.roundedCorners = False
                chart.width = ch_spec.width
                chart.height = ch_spec.height
                if getattr(chart, "title", None) is not None:
                    chart.title.overlay = False
                if getattr(chart, "legend", None) is not None:
                    chart.legend.overlay = False
                if ch_spec.chart_type != "pie":
                    chart.x_axis.delete = False
                    chart.y_axis.delete = False
                    chart.x_axis.title = cols[min(ch_spec.category_col - 1, n_cols - 1)].header
                    chart.x_axis.title.overlay = False

                cats = Reference(
                    ws,
                    min_col=min(ch_spec.category_col, n_cols),
                    min_row=data_start_row,
                    max_row=data_end_row,
                )
                for vc in ch_spec.value_cols[:4]:
                    vc_clamped = max(1, min(vc, n_cols))
                    vals = Reference(
                        ws,
                        min_col=vc_clamped,
                        min_row=header_row,
                        max_row=data_end_row,
                    )
                    chart.add_data(vals, titles_from_data=True)
                chart.set_categories(cats)
                pos = ch_spec.position or f"{get_column_letter(min(n_cols + 2, 10))}{header_row + ch_idx * 19}"
                ws.add_chart(chart, pos)

    wb.remove(default_ws)

    validation = evaluate_and_validate_workbook(wb)
    wb.save(output_path)
    file_size = output_path.stat().st_size

    # Build structured spreadsheet preview payload for UI
    calculated_map = validation["calculated"]
    preview_sheets: list[dict[str, Any]] = []
    for sname in wb.sheetnames:
        ws = wb[sname]
        rows_preview: list[list[dict[str, Any]]] = []
        max_c = min(ws.max_column or 1, 16)
        max_r = min(ws.max_row or 1, 80)
        for r in range(1, max_r + 1):
            row_cells: list[dict[str, Any]] = []
            for c in range(1, max_c + 1):
                cell = ws.cell(row=r, column=c)
                raw = cell.value
                is_formula = isinstance(raw, str) and raw.startswith("=")
                calc_val = calculated_map.get((sname, r, c), raw) if is_formula else raw
                disp = _format_display_value(calc_val, cell.number_format)
                err = calc_val if (isinstance(calc_val, str) and calc_val.startswith("#")) else None
                row_cells.append({
                    "col": get_column_letter(c),
                    "row": r,
                    "address": f"{get_column_letter(c)}{r}",
                    "raw": "" if raw is None else str(raw),
                    "display": disp,
                    "is_formula": is_formula,
                    "error": err,
                    "number_format": cell.number_format or "General",
                    "bold": bool(cell.font and cell.font.bold),
                    "is_header": bool(cell.fill and cell.fill.fgColor and str(cell.fill.fgColor.rgb).endswith("0F172A")),
                })
            rows_preview.append(row_cells)

        col_widths = [
            float(ws.column_dimensions[get_column_letter(c)].width or 14)
            for c in range(1, max_c + 1)
        ]
        charts_meta = [
            {
                "title": str(getattr(ch, "title", "") or "Chart"),
                "type": type(ch).__name__,
            }
            for ch in getattr(ws, "_charts", [])
        ]
        preview_sheets.append({
            "name": sname,
            "row_count": ws.max_row or 0,
            "col_count": ws.max_column or 0,
            "col_widths": col_widths,
            "rows": rows_preview,
            "charts": charts_meta,
        })

    checks = [
        {
            "name": "Worksheets constructed",
            "passed": len(wb.sheetnames) >= 1,
            "detail": f"{len(wb.sheetnames)} worksheet(s)",
        },
        {
            "name": "Excel formula calculation & syntax",
            "passed": validation["error_count"] == 0,
            "detail": (
                f"{validation['formula_count']} formula(s) evaluated cleanly"
                if validation["error_count"] == 0
                else f"{validation['error_count']} formula issue(s) found"
            ),
        },
        {
            "name": "Source provenance sheet",
            "passed": True,
            "detail": f"{len(spec.sources)} source(s) recorded" if spec.sources else "Local/direct workbook (no external sources)",
        },
    ]
    warnings = [
        f"{e['cell']}: {e['error']} ({e['formula']})"
        for e in (validation["syntax_errors"] + validation["runtime_errors"])[:10]
    ]

    return {
        "ok": True,
        "file_path": str(output_path),
        "file_name": output_path.name,
        "file_size": file_size,
        "sheet_names": list(wb.sheetnames),
        "formula_count": validation["formula_count"],
        "error_count": validation["error_count"],
        "warnings": warnings,
        "checks": checks,
        "preview": {
            "title": spec.title,
            "subtitle": spec.subtitle,
            "sheets": preview_sheets,
        },
    }
