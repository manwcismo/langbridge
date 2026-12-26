"""Tests for the expanded language set (20 languages + B + asm + binary)."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from langbridge import LANGUAGES, convert, detect_language  # noqa: E402
from langbridge.asm import (assemble_to_bytes, disassemble,  # noqa: E402
                            parse_hex_dump, wrap_elf)

ROOT = os.path.join(os.path.dirname(__file__), "..")
EXAMPLES = os.path.join(ROOT, "examples")

FIB_EXAMPLES = {
    "cpp": "fibonacci.cpp", "java": "Fibonacci.java",
    "csharp": "Fibonacci.cs", "go": "fibonacci.go",
    "rust": "fibonacci.rs", "typescript": "fibonacci.ts",
    "php": "fibonacci.php", "ruby": "fibonacci.rb",
    "kotlin": "fibonacci.kt", "swift": "fibonacci.swift",
    "dart": "fibonacci.dart", "scala": "Fibonacci.scala",
    "lua": "fibonacci.lua", "perl": "fibonacci.pl",
    "r": "fibonacci.r", "julia": "fibonacci.jl",
    "b": "fibonacci.b",
}
GRADE_MARKERS = {
    "cpp": "std::cout", "java": "System.out.println",
    "csharp": "Console.WriteLine", "go": "fmt.Println",
    "rust": "println!", "typescript": "number",
    "php": "<?php", "ruby": "puts", "kotlin": "fun main",
    "swift": "print(", "dart": "void main", "scala": "object Main",
    "lua": "function grade", "perl": "sub grade", "r": "function(score)",
    "julia": "function grade", "haskell": "main = do",
    "b": "extrn printf", "asm": "_start:", "binary": "00000000",
}


def run_python(code):
    proc = subprocess.run([sys.executable, "-c", code],
                          capture_output=True, text=True, timeout=10)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


class TestLanguageList(unittest.TestCase):
    def test_23_targets(self):
        self.assertEqual(len(LANGUAGES), 23)
        for lang in ("c", "cpp", "python", "javascript", "typescript",
                     "java", "csharp", "go", "rust", "php", "ruby",
                     "kotlin", "swift", "dart", "scala", "lua", "perl",
                     "r", "julia", "haskell", "b", "asm", "binary"):
            self.assertIn(lang, LANGUAGES)

    def test_extensions(self):
        cases = {"a.cpp": "cpp", "a.cc": "cpp", "a.hpp": "cpp",
                 "a.java": "java", "a.cs": "csharp", "a.go": "go",
                 "a.rs": "rust", "a.ts": "typescript", "a.php": "php",
                 "a.rb": "ruby", "a.kt": "kotlin", "a.swift": "swift",
                 "a.dart": "dart", "a.scala": "scala", "a.lua": "lua",
                 "a.pl": "perl", "a.r": "r", "a.jl": "julia",
                 "a.hs": "haskell", "a.b": "b", "a.asm": "asm",
                 "a.s": "asm", "a.bin": "binary"}
        for name, lang in cases.items():
            self.assertEqual(detect_language(name), lang, name)


class TestExamplesToPython(unittest.TestCase):
    def test_fib_examples_execute(self):
        for lang, filename in FIB_EXAMPLES.items():
            with self.subTest(lang=lang):
                with open(os.path.join(EXAMPLES, filename)) as fh:
                    result = convert(fh.read(), lang, "python")
                out = run_python(result.code)
                self.assertTrue(out.rstrip().endswith("total=88"), out)

    def test_haskell_example(self):
        with open(os.path.join(EXAMPLES, "Fibonacci.hs")) as fh:
            result = convert(fh.read(), "haskell", "python")
        self.assertEqual(run_python(result.code).split(), ["34", "55"])

    def test_asm_example(self):
        with open(os.path.join(EXAMPLES, "sum.asm")) as fh:
            result = convert(fh.read(), "asm", "python")
        self.assertEqual(run_python(result.code).strip(), "55")


class TestPythonToLanguages(unittest.TestCase):
    def test_grade_markers(self):
        with open(os.path.join(EXAMPLES, "grade.py")) as fh:
            source = fh.read()
        for lang, marker in GRADE_MARKERS.items():
            with self.subTest(lang=lang):
                result = convert(source, "python", lang)
                self.assertIn(marker, result.code)


class TestCrossLanguage(unittest.TestCase):
    def test_java_to_go(self):
        with open(os.path.join(EXAMPLES, "Fibonacci.java")) as fh:
            result = convert(fh.read(), "java", "go")
        self.assertIn("package main", result.code)
        self.assertIn("fmt.Println", result.code)

    def test_rust_to_cpp(self):
        with open(os.path.join(EXAMPLES, "fibonacci.rs")) as fh:
            result = convert(fh.read(), "rust", "cpp")
        self.assertIn("#include <iostream>", result.code)
        self.assertIn("std::cout", result.code)

    def test_kotlin_to_ruby_via_python_semantics(self):
        with open(os.path.join(EXAMPLES, "fibonacci.kt")) as fh:
            ruby = convert(fh.read(), "kotlin", "ruby").code
        self.assertIn("def fib", ruby)
        out = run_python(convert(ruby, "ruby", "python").code)
        self.assertTrue(out.rstrip().endswith("total=88"))


@unittest.skipUnless(shutil.which("g++"), "g++ not available")
class TestCppToolchain(unittest.TestCase):
    def test_grade_cpp_compiles_and_runs(self):
        with open(os.path.join(EXAMPLES, "grade.py")) as fh:
            code = convert(fh.read(), "python", "cpp").code
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "grade.cpp")
            exe = os.path.join(tmp, "grade")
            with open(src, "w") as fh:
                fh.write(code)
            subprocess.run(["g++", "-std=c++17", "-Wall", "-Wextra",
                            src, "-o", exe], check=True,
                           capture_output=True, text=True)
            out = subprocess.run([exe], capture_output=True, text=True,
                                 timeout=5)
        self.assertEqual(out.stdout.split(), ["55", "B", "odd"])


@unittest.skipUnless(shutil.which("perl"), "perl not available")
class TestPerlToolchain(unittest.TestCase):
    def test_grade_perl_runs(self):
        with open(os.path.join(EXAMPLES, "grade.py")) as fh:
            code = convert(fh.read(), "python", "perl").code
        proc = subprocess.run(["perl", "-e", code], capture_output=True,
                              text=True, timeout=5)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.split(), ["55", "B", "odd"])


class TestAsmAndBinary(unittest.TestCase):
    FIB_PY = (
        "def fib(n):\n"
        "    if n < 2:\n"
        "        return n\n"
        "    return fib(n - 1) + fib(n - 2)\n"
        "total = 0\n"
        "for i in range(10):\n"
        "    total += fib(i)\n"
        "    print(fib(i))\n"
        "print(f\"total={total}\")\n")

    def test_asm_roundtrip(self):
        asm = convert(self.FIB_PY, "python", "asm").code
        self.assertIn("call print_int", asm)
        back = convert(asm, "asm", "python").code
        out = run_python(back)
        self.assertTrue(out.rstrip().endswith("total=88"), out)

    def test_binary_executes_via_elf_wrap(self):
        result = convert(self.FIB_PY, "python", "binary")
        raw = parse_hex_dump(result.code)
        self.assertGreater(len(raw), 100)
        with tempfile.TemporaryDirectory() as tmp:
            exe = os.path.join(tmp, "fib")
            with open(exe, "wb") as fh:
                fh.write(wrap_elf(raw))
            os.chmod(exe, 0o755)
            proc = subprocess.run([exe], capture_output=True, text=True,
                                  timeout=5)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(proc.stdout.rstrip().endswith("total=88"),
                        proc.stdout)

    def test_instruction_encode_decode_roundtrip(self):
        asm = ("section .text\n"
               "    mov rax, 5\n"
               "    add rax, 3\n"
               "    sub rax, 1\n"
               "    cmp rax, 7\n"
               "    je done\n"
               "    mov rax, 0\n"
               "done:\n"
               "    ret\n")
        raw = assemble_to_bytes(asm)
        text = disassemble(raw)
        for needle in ("mov rax, 5", "add rax, 3", "sub rax, 1",
                       "cmp rax, 7", "je L", "ret"):
            self.assertIn(needle, text)

    def test_binary_source_lift(self):
        # mov eax, 5 ; add eax, 3 ; ret
        result = convert("b80500000083c003c3", "binary", "python")
        self.assertEqual(run_python(result.code).strip(), "8")
        self.assertTrue(any("arbitrary binaries" in w
                            for w in result.warnings))

    def test_b_language_historical_syntax(self):
        source = ('main() {\n'
                  '    extrn printf;\n'
                  '    auto x;\n'
                  '    x = 1;\n'
                  '    printf("%d*n", x);\n'
                  '}\n')
        result = convert(source, "b", "python")
        self.assertEqual(run_python(result.code).strip(), "1")


class TestWebLanguages(unittest.TestCase):
    def test_page_lists_all_languages(self):
        from langbridge.web import PAGE
        for lang in LANGUAGES:
            self.assertIn(f'value="{lang}"', PAGE)
        self.assertIn(".asm", PAGE)
        self.assertIn(".bin", PAGE)


if __name__ == "__main__":
    unittest.main()
