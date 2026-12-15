#!/usr/bin/env node
/*
 * Re-render GitHub-flavored markdown tables with aligned pipes (markdownlint MD060).
 *
 * Deterministic fix for the "aligned" table-column style: parses each table,
 * computes every column's widest cell, and rewrites all rows padded to match.
 * Never edits cells — only the padding between them.
 *
 * Width is DISPLAY width (string-width), because markdownlint's MD060 measures
 * columns with the same package: emoji and CJK count as two columns, so padding
 * by code-point count (Python's len()/ljust) fails MD060 on such tables.
 * string-width is pinned to the version markdownlint uses (see package.json).
 *
 * Usage:
 *   node align_tables.mjs FILE [FILE...]          # rewrite in place
 *   node align_tables.mjs --check FILE [FILE...]  # exit 1 if changes would be made
 *
 * Only blocks where every line starts and ends with `|` and the second line is a
 * delimiter row are treated as tables; anything else is left byte-identical.
 * Escaped pipes (\|) are literal cell content, matching GFM.
 */

import { readFileSync, writeFileSync } from "node:fs";
import stringWidth from "string-width";

// Split on pipes that are not backslash-escaped (GFM: \| is literal, all other
// pipes delimit cells — including inside code spans, matching GitHub's parser).
const UNESCAPED_PIPE = /(?<!\\)\|/;
const DELIMITER_CELL = /^:?-+:?$/;

const isTableLine = (line) => {
  const s = line.trim();
  return s.length >= 2 && s.startsWith("|") && s.endsWith("|");
};

// Drop the empties outside the outer pipes.
const splitCells = (line) =>
  line.trim().split(UNESCAPED_PIPE).slice(1, -1).map((c) => c.trim());

const isDelimiterRow = (line) => {
  const cells = splitCells(line);
  return cells.length > 0 && cells.every((c) => DELIMITER_CELL.test(c));
};

function renderTable(block) {
  const indent = block[0].slice(0, block[0].length - block[0].trimStart().length);
  const rows = block.map(splitCells);
  const ncols = Math.max(...rows.map((r) => r.length));

  const widths = Array(ncols).fill(3); // delimiter cells need at least ---
  rows.forEach((row, i) => {
    if (i === 1) return; // delimiter row adapts to content widths, not vice versa
    row.forEach((cell, c) => {
      widths[c] = Math.max(widths[c], stringWidth(cell));
    });
  });

  return rows.map((row, i) => {
    const cells = widths.map((w, c) => {
      const cell = row[c] ?? "";
      if (i === 1) {
        // Rebuild the delimiter preserving alignment colons.
        const left = cell.startsWith(":");
        const right = cell.endsWith(":") && cell.length > 1;
        return (left ? ":" : "") + "-".repeat(w - left - right) + (right ? ":" : "");
      }
      return cell + " ".repeat(w - stringWidth(cell));
    });
    return indent + "| " + cells.join(" | ") + " |";
  });
}

function alignFile(path, check) {
  // Read raw: no newline translation, so CRLF files can be detected below.
  const original = readFileSync(path, "utf8");
  const lines = original.split(/\r\n|\n|\r/);
  if (lines.at(-1) === "") lines.pop(); // trailing newline, not an empty line

  const result = [];
  let i = 0;
  let inFence = false;
  while (i < lines.length) {
    const stripped = lines[i].trimStart();
    if (stripped.startsWith("```") || stripped.startsWith("~~~")) {
      inFence = !inFence;
      result.push(lines[i++]);
    } else if (inFence) {
      result.push(lines[i++]);
    } else if (isTableLine(lines[i])) {
      let j = i;
      while (j < lines.length && isTableLine(lines[j])) j++;
      const block = lines.slice(i, j);
      if (block.length >= 2 && isDelimiterRow(block[1])) {
        result.push(...renderTable(block));
      } else {
        result.push(...block); // pipe-ish lines but not a table — untouched
      }
      i = j;
    } else {
      result.push(lines[i++]);
    }
  }

  // Preserve the file's line-ending convention (a CRLF checkout must not be
  // silently converted to LF — every line would diff).
  const eol = original.includes("\r\n") ? "\r\n" : "\n";
  const updated = result.join(eol) + (/\n$/.test(original) ? eol : "");
  if (updated === original) return false;
  if (!check) writeFileSync(path, updated, "utf8");
  return true;
}

const argv = process.argv.slice(2);
const check = argv.includes("--check");
const paths = argv.filter((a) => a !== "--check");
if (paths.length === 0) {
  console.error("usage: node align_tables.mjs [--check] FILE [FILE...]");
  process.exit(2);
}

let changed = 0;
for (const path of paths) {
  if (alignFile(path, check)) {
    changed++;
    console.log(`${check ? "would realign" : "realigned"}: ${path}`);
  } else {
    console.log(`already aligned: ${path}`);
  }
}
process.exit(check && changed ? 1 : 0);
