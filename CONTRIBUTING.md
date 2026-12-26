# Contributing to LangBridge

Thanks for your interest! LangBridge is a small, dependency-free transpiler
for teaching code. Contributions of all sizes are welcome.

## Getting started

```bash
git clone https://github.com/manwcismo/langbridge.git
cd langbridge
python -m unittest discover -s tests -v
```

No third-party packages are needed — Python 3.10+ standard library only.
If Node.js and GCC are available, the test suite also compiles and runs
the generated JavaScript and C.

## How it works

Every language has a front end (source → IR) and a back end (IR → source):

- `langbridge/ir.py` — the shared intermediate representation
- `langbridge/clike.py` — brace-language parser (C/C++/Java/C#/Go/Rust/
  TypeScript/JavaScript/PHP/Kotlin/Swift/Dart/Scala/B)
- `langbridge/pyfront.py` — Python front end built on `ast`
- `langbridge/rubyfront.py` / `scriptfront.py` — Ruby, Lua, Julia,
  Perl, R, Haskell front ends
- `langbridge/generate.py` / `generate_more.py` / `generate_script.py`
  — code generators for all 20 programming languages plus B
- `langbridge/asm.py` — x86-64 assembly and raw machine-code subset

To support a new construct, add it to the IR if needed, teach each front
end to produce it, teach each back end to emit it, and add tests that
**execute** the converted code where possible.

## Guidelines

- Keep zero runtime dependencies.
- When a conversion is lossy, emit a warning instead of silently guessing.
- Add a test for every new construct, ideally checking the output runs.
- Run the full test suite before opening a pull request.

## Reporting bugs

Please include the input code, the source/target languages, the output you
got, and the output you expected. Minimal examples help a lot.
