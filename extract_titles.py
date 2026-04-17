#!/usr/bin/env python
"""Extract conversation titles from a Gemini HTML export text file."""

import argparse
import html
import re
import sys
from pathlib import Path


def extract_titles(content: str) -> list[str]:
	# Pattern: class="conversation-title ... > <!----> TITLE <div
	pattern = r'class="conversation-title[^>]*>\s*<!---->\s*(.+?)\s*<div'
	raw_titles = re.findall(pattern, content)

	titles: list[str] = []
	for raw in raw_titles:
		title = html.unescape(raw).strip()
		if title:
			titles.append(title)
	return titles


def parse_args() -> argparse.Namespace:
	parser = argparse.ArgumentParser(
		description="Extract conversation titles from a Gemini HTML export text file."
	)
	parser.add_argument("input_file", type=Path, help="Path to the input HTML export text file")
	parser.add_argument(
		"-o",
		"--output",
		type=Path,
		default=Path("conversation_titles.txt"),
		help="Path for the output txt file (default: conversation_titles.txt)",
	)
	return parser.parse_args()


def main() -> int:
	args = parse_args()

	if not args.input_file.exists():
		print(f"Error: input file not found: {args.input_file}", file=sys.stderr)
		return 1

	content = args.input_file.read_text(encoding="utf-8")
	titles = extract_titles(content)

	output_lines = titles + ["", f"--- Total count: {len(titles)} ---"]
	args.output.write_text("\n".join(output_lines), encoding="utf-8")

	print(f"Extracted {len(titles)} conversation titles")
	print(f"Saved to: {args.output.resolve()}")
	return 0


if __name__ == "__main__":
	raise SystemExit(main())
