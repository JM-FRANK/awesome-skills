#!/usr/bin/env python3
"""Build a Pandoc Markdown citation oracle from an arXiv TeX source tree."""

import argparse
import re
import subprocess
import tomllib
from pathlib import Path


INPUT = re.compile(r"\\(?:input|include)\{([^}]+)\}")


def inline_inputs(text: str, source_dir: Path, seen: set[Path] | None = None) -> str:
    seen = set() if seen is None else seen

    def replace(match: re.Match[str]) -> str:
        path = source_dir / match.group(1)
        if not path.is_file():
            path = Path(str(path) + ".tex")
        path = path.resolve()
        if path in seen or not path.is_file():
            return match.group(0)
        seen.add(path)
        return inline_inputs(path.read_text(encoding="utf-8", errors="replace"), path.parent, seen)

    return INPUT.sub(replace, text)


def document_body(text: str) -> str:
    if "\\begin{document}" in text:
        text = text.split("\\begin{document}", 1)[1]
    text = re.split(r"\\bibliography\{|\\end\{document\}", text, maxsplit=1)[0]
    text = text.replace("\\maketitle", "")
    text = text.replace("{myquote}", "{quote}")
    text = re.sub(r"\\newcite(?=\[|\{)", r"\\citet", text)
    text = re.sub(r"\\citeauthor(?=\[|\{)", r"\\citet", text)
    text = re.sub(r"\\citeposs?(?=\[|\{)", r"\\citet", text)
    return text


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("main_tex", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--settings", type=Path, default=Path(__file__).resolve().parents[1] / ".paper2md.setting.toml")
    args = parser.parse_args()

    settings = tomllib.loads(args.settings.read_text(encoding="utf-8"))
    pandoc = Path(settings["paths"]["pandoc"])
    if not pandoc.is_absolute():
        pandoc = (args.settings.parent / pandoc).resolve()

    source = args.main_tex.resolve()
    expanded = inline_inputs(source.read_text(encoding="utf-8", errors="replace"), source.parent)
    temporary = args.output.with_suffix(".tex")
    temporary.write_text(document_body(expanded), encoding="utf-8")
    subprocess.run(
        [
            str(pandoc),
            str(temporary),
            "-f",
            "latex",
            "-t",
            "markdown+citations+tex_math_dollars",
            "--wrap=none",
            f"--resource-path={source.parent}",
            "-o",
            str(args.output),
        ],
        check=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
