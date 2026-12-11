#!/usr/bin/env python3
"""pytest coverage report for gdpm.

Usage:
    python scripts/coverage.py                 # run tests with coverage, print report
    python scripts/coverage.py --weak 15       # weakest files to list (default 10)
    python scripts/coverage.py --fail-under 45 # exit 1 below threshold (gate mode)
    python scripts/coverage.py --html          # also write htmlcov/ (gitignored)
    python scripts/coverage.py --lcov          # also write lcov.info (editor gutters)
    python scripts/coverage.py --xml           # also write coverage.xml (CI/Cobertura)
    python scripts/coverage.py --svg           # also write coverage.svg (Macchiato)
    python scripts/coverage.py --from-json coverage-report/coverage.json \
        --markdown "$GITHUB_STEP_SUMMARY"      # render an existing report (no re-run)

Tests run through pytest-cov (dev dependency) in measure-only mode
(--cov-report=) so pytest's output stays free of pytest-cov's hardcoded
"==== tests coverage ====" heading; the reports are then written by the
coverage CLI from the data file that pytest-cov still produces. Stale
artifacts are removed first so a crashed run can't be mistaken for a
fresh one. The same gate is enforced by scripts/check.py. All artifacts
(data file, JSON, HTML, LCOV, XML) land in coverage-report/ (gitignored).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from svg_font import FONT_B64, FONT_FORMAT

PROJECT_DIR = Path(__file__).parent.parent
COV_SOURCE = "src/gdpm"
REPORT_DIR = PROJECT_DIR / "coverage-report"


@dataclass
class FileCov:
    """Coverage of one source file."""

    path: str
    pct: float
    stmts: int
    miss: int


@dataclass
class Report:
    """Aggregated coverage numbers."""

    total_pct: float
    stmts: int
    covered: int
    layers: dict[str, tuple[int, int]]
    files: list[FileCov]


def run(cmd: list[str], env: dict[str, str] | None = None) -> int:
    """Run a command from the project root and return its exit code."""
    try:
        result = subprocess.run(cmd, cwd=PROJECT_DIR, env=env, check=False)
    except FileNotFoundError:
        print(f"  Command not found: {cmd[0]!r} (is it installed and on PATH?)")
        return 127
    return result.returncode


def layer_of(file_path: str) -> str:
    """Group a source path into its architectural layer."""
    parts = file_path.split("/")
    if len(parts) < 3:
        return "(other)"
    name = parts[2]
    if name.endswith(".py"):
        return "(top-level)"
    if name == "cli" and len(parts) > 4:
        return "cli/commands"
    return name


def parse_report(json_path: Path) -> Report:
    data = json.loads(json_path.read_text(encoding="utf-8"))
    totals = data["totals"]
    layers: dict[str, tuple[int, int]] = {}
    files: list[FileCov] = []

    for path, info in data["files"].items():
        summary = info["summary"]
        stmts = int(summary["num_statements"])
        miss = int(summary["missing_lines"])
        pct = float(summary["percent_covered"])
        key = layer_of(str(path))
        old_stmts, old_miss = layers.get(key, (0, 0))
        layers[key] = (old_stmts + stmts, old_miss + miss)
        files.append(FileCov(str(path), pct, stmts, miss))

    return Report(
        total_pct=float(totals["percent_covered"]),
        stmts=int(totals["num_statements"]),
        covered=int(totals["covered_lines"]),
        layers=layers,
        files=files,
    )


def render_markdown(report: Report, weak_count: int) -> str:
    """Render the same summary as a markdown block (for CI job summaries)."""
    lines = [
        f"## Coverage: {report.total_pct:.0f}% "
        f"({report.covered}/{report.stmts} statements)",
        "",
        "| Layer | Stmts | Miss | Cover |",
        "|---|---:|---:|---:|",
    ]
    ordered = sorted(
        report.layers.items(),
        key=lambda item: (item[1][0] - item[1][1]) / item[1][0],
    )
    for key, (stmts, miss) in ordered:
        pct = 100 * (stmts - miss) / stmts
        lines.append(f"| `{key}` | {stmts} | {miss} | {pct:.0f}% |")

    if weak_count > 0:
        lines.extend(
            [
                "",
                f"### Weakest {weak_count} files",
                "",
                "| File | Cover | Miss |",
                "|---|---:|---:|",
            ]
        )
        weakest = sorted(report.files, key=lambda f: (f.pct, -f.miss))
        for entry in weakest[:weak_count]:
            short = entry.path.removeprefix("src/gdpm/")
            lines.append(
                f"| `{short}` | {entry.pct:.0f}% | {entry.miss}/{entry.stmts} |"
            )

    return "\n".join(lines) + "\n"


def render_svg(report: Report, weak_count: int) -> str:
    """Render a static SVG bar chart: layer coverage + weakest files.

    Pure stdlib (no matplotlib): a Catppuccin Macchiato dark chart with
    the JetBrainsMono subset embedded as a @font-face data URI, so it
    renders identically in docs, previews, or CI artifacts.
    """
    label_w = 300
    bar_w = 360
    right_w = 100
    width = label_w + bar_w + right_w + 32
    row_h = 26
    weak = sorted(report.files, key=lambda f: (f.pct, -f.miss))[:weak_count]

    height = 56 + len(report.layers) * row_h
    if weak:
        height += 34 + len(weak) * row_h
    height += 20

    def bar_color(pct: float) -> str:
        # Catppuccin Macchiato: green / yellow / red
        if pct >= 90:
            return "#a6da95"
        if pct >= 70:
            return "#eed49f"
        return "#ed8796"

    def esc(text: str) -> str:
        return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    def bar_row(y: int, label: str, pct: float, miss: int, font: int) -> list[str]:
        filled = max(0.0, bar_w * pct / 100)
        return [
            f'<text x="16" y="{y + 14}" fill="#a5adcb" font-size="{font}">'
            f"{esc(label)}</text>",
            f'<rect x="{label_w}" y="{y + 4}" width="{bar_w}" height="14" '
            f'fill="#363a4f" rx="3"/>',
            f'<rect x="{label_w}" y="{y + 4}" width="{filled:.1f}" height="14" '
            f'fill="{bar_color(pct)}" rx="3"/>',
            f'<text x="{label_w + bar_w + 8}" y="{y + 14}" fill="#cad3f5" '
            f'font-size="12">{pct:.0f}%</text>',
            f'<text x="{label_w + bar_w + 56}" y="{y + 14}" fill="#6e738d" '
            f'font-size="11">-{miss}</text>',
        ]

    # @font-face: JetBrainsMono 子集内嵌 —— 自包含, 不依赖查看者的机器字体
    font_style = (
        "@font-face{font-family:'JetBrainsMono';font-style:normal;"
        f"font-weight:100 900;src:url(data:font/{FONT_FORMAT};"
        f"base64,{''.join(FONT_B64)}) format('truetype');}}"
    )
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" '
        f'height="{height}" viewBox="0 0 {width} {height}" '
        f'font-family="JetBrainsMono, ui-monospace, SFMono-Regular, '
        f'Menlo, monospace">',
        f"<defs><style>{font_style}</style></defs>",
        f'<rect width="{width}" height="{height}" fill="#24273a" '
        f'stroke="#363a4f" rx="6"/>',
        f'<text x="16" y="32" fill="#cad3f5" font-size="16" '
        f'font-weight="bold">GDPM coverage — {report.total_pct:.0f}% '
        f"({report.covered}/{report.stmts} statements)</text>",
    ]

    y = 56
    ordered = sorted(
        report.layers.items(),
        key=lambda item: (item[1][0] - item[1][1]) / item[1][0],
    )
    for key, (stmts, miss) in ordered:
        pct = 100 * (stmts - miss) / stmts
        parts.extend(bar_row(y, key, pct, miss, 12))
        y += row_h

    if weak:
        y += 30
        parts.append(
            f'<line x1="16" y1="{y - 18}" x2="{width - 16}" y2="{y - 18}" '
            f'stroke="#363a4f"/>'
        )
        parts.append(
            f'<text x="16" y="{y}" fill="#cad3f5" font-size="13" '
            f'font-weight="bold">Weakest {len(weak)} files</text>'
        )
        y += 10
        for entry in weak:
            short = entry.path.removeprefix("src/gdpm/")
            parts.extend(bar_row(y, short, entry.pct, entry.miss, 11))
            y += row_h

    parts.append("</svg>")
    return "\n".join(parts)


def print_report(report: Report, weak_count: int) -> None:
    print(
        f"\nCoverage: {report.total_pct:.0f}%  "
        f"({report.covered}/{report.stmts} statements)"
    )

    print("\nBy layer:")
    print(f"  {'layer':<16}{'stmts':>6}{'miss':>7}{'cov':>7}")
    ordered = sorted(
        report.layers.items(),
        key=lambda item: (item[1][0] - item[1][1]) / item[1][0],
    )
    for key, (stmts, miss) in ordered:
        pct = 100 * (stmts - miss) / stmts
        print(f"  {key:<16}{stmts:>6}{miss:>7}{pct:>6.0f}%")

    if weak_count > 0:
        print(f"\nWeakest {weak_count} files:")
        weakest = sorted(report.files, key=lambda f: (f.pct, -f.miss))
        for entry in weakest[:weak_count]:
            short = entry.path.removeprefix("src/gdpm/")
            print(f"  {entry.pct:>5.0f}%  {short:<40} {entry.miss}/{entry.stmts} miss")


def main() -> int:
    parser = argparse.ArgumentParser(description="pytest coverage report for gdpm")
    parser.add_argument(
        "--weak", type=int, default=10, help="number of weakest files to list"
    )
    parser.add_argument(
        "--fail-under",
        type=float,
        default=None,
        metavar="PCT",
        help="exit 1 if total coverage is below PCT",
    )
    parser.add_argument(
        "--html", action="store_true", help="also write htmlcov/ (gitignored)"
    )
    parser.add_argument(
        "--lcov",
        action="store_true",
        help="also write lcov.info (VSCode coverage gutters / Coveralls)",
    )
    parser.add_argument(
        "--xml",
        action="store_true",
        help="also write coverage.xml (Cobertura, CI dashboards)",
    )
    parser.add_argument(
        "--svg",
        action="store_true",
        help="also write coverage.svg (layer + weakest-files bar chart)",
    )
    parser.add_argument(
        "--from-json",
        default="",
        metavar="PATH",
        help="render an existing coverage.json without running tests",
    )
    parser.add_argument(
        "--markdown",
        default="",
        metavar="PATH",
        help="append a markdown summary to PATH (e.g. GITHUB_STEP_SUMMARY)",
    )
    args = parser.parse_args()

    REPORT_DIR.mkdir(exist_ok=True)
    json_path = Path(args.from_json) if args.from_json else REPORT_DIR / "coverage.json"

    if args.from_json:
        if not json_path.exists():
            print(f"Coverage JSON not found: {json_path}")
            return 1
        report = parse_report(json_path)
        rc = 0
        report_rc = 0
    else:
        data_path = REPORT_DIR / ".coverage"
        env = os.environ.copy()
        env["COVERAGE_FILE"] = str(data_path)
        json_path.unlink(missing_ok=True)
        data_path.unlink(missing_ok=True)

        cmd = [
            "uv",
            "run",
            "pytest",
            "tests/",
            "-q",
            f"--cov={COV_SOURCE}",
            "--cov-report=",
        ]

        print("Running tests with coverage...", flush=True)
        rc = run(cmd, env=env)

        report_cmds = [["uv", "run", "coverage", "json", "-o", str(json_path)]]
        if args.html:
            report_cmds.append(
                ["uv", "run", "coverage", "html", "-d", str(REPORT_DIR / "html")]
            )
        if args.lcov:
            report_cmds.append(
                ["uv", "run", "coverage", "lcov", "-o", str(REPORT_DIR / "lcov.info")]
            )
        if args.xml:
            report_cmds.append(
                ["uv", "run", "coverage", "xml", "-o", str(REPORT_DIR / "coverage.xml")]
            )

        report_rc = 0
        for report_cmd in report_cmds:
            cmd_rc = run(report_cmd, env=env)
            if cmd_rc != 0 and report_rc == 0:
                report_rc = cmd_rc

        if not json_path.exists():
            print("No coverage data produced (pytest failed before reporting?).")
            return rc or report_rc or 1
        report = parse_report(json_path)

    print_report(report, args.weak)

    if args.svg:
        svg_path = REPORT_DIR / "coverage.svg"
        svg_path.write_text(render_svg(report, args.weak), encoding="utf-8")
        print(f"SVG chart written to {svg_path}")

    if args.markdown:
        with open(args.markdown, "a", encoding="utf-8") as handle:
            handle.write(render_markdown(report, args.weak))
        print(f"\nMarkdown summary appended to {args.markdown}")

    if not args.from_json:
        print("\nReports in coverage-report/ (gitignored):")
        print("  coverage.json  coverage-report/.coverage")
        if args.html:
            print("  html           coverage-report/html/index.html")
        if args.lcov:
            print("  lcov.info      coverage-report/lcov.info")
        if args.xml:
            print("  coverage.xml   coverage-report/coverage.xml")
        if args.svg:
            print("  coverage.svg   coverage-report/coverage.svg")

    if rc != 0:
        print("\nTests failed — see pytest output above.")
        return rc
    if report_rc != 0:
        print("\nCoverage report generation failed — see output above.")
        return report_rc
    if args.fail_under is not None and report.total_pct < args.fail_under:
        print(f"\nCoverage {report.total_pct:.1f}% < threshold {args.fail_under}%")
        return 1
    print("\nDone.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
