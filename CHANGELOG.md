# Changelog

## 0.2.0 — 2026-12-26

Expanded from 3 languages to 23 targets, all through the same IR.

- New programming languages: C++, TypeScript, Java, C#, Go, Rust, PHP,
  Ruby, Kotlin, Swift, Dart, Scala, Lua, Perl, R, Julia, Haskell.
  Each has a real parser (source -> IR) and generator (IR -> target),
  CLI extension detection, web UI entries, an example and tests.
  Entry boilerplate is stripped when parsing and emitted when
  generating (iostream/cout, public class Main, using System,
  package main/fmt, fn main/println!, <?php/$vars/echo, def/end, ...).
- B language (C's predecessor): historical syntax with `extrn`, `auto`
  and `*n` escapes, e.g. `main() { extrn printf; auto x; x = 1;
  printf("%d*n", x); }`.
- x86-64 NASM assembly subset: IR -> readable complete Linux program
  (syscall printing, functions/recursion, labels, fixed-size arrays);
  assembly -> IR lifts the same subset back to structured code.
- Raw x86-64 machine code (`binary`): hex dump in text contexts, raw
  bytes when the CLI writes a `.bin` file; encoder/decoder cover
  mov/add/sub/cmp/conditional jumps/call/ret and friends. Binary as a
  source only disassembles/lifts that subset — arbitrary binaries
  cannot be recovered as high-level code, and the README says so.
- Tests: 47 total, including executing every language's example after
  conversion to Python, real g++/Node/Perl runs when available, asm
  round-trip, and executing generated machine code.

## 0.1.0 — 2026-12-26

Initial release.

- Translate common teaching code between C, Python and JavaScript
  (all six directions) through a shared intermediate representation.
- CLI: `python -m langbridge input.c --to python`, with stdin/stdout
  support and source-language detection by file extension.
- Local drag-and-drop web UI (`python -m langbridge --web`),
  standard library only, no CDN.
- Supported subset: variables, arithmetic/comparison/logic, if/else,
  while, for/range, functions and recursion, print/printf/console.log,
  strings/numbers/booleans, comments, ++/--, compound assignment,
  ternary expressions, lists/arrays and indexing.
- Lossy conversions produce explicit warnings.
