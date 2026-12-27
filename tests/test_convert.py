import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from langbridge import ConversionError, convert, detect_language

C_FIB = """
#include <stdio.h>
// fibonacci
int fib(int n) {
    if (n < 2) { return n; }
    return fib(n - 1) + fib(n - 2);
}
int main(void) {
    int total = 0;
    for (int i = 0; i < 10; i++) {
        total += fib(i);
        printf("%d\\n", fib(i));
    }
    printf("total=%d\\n", total);
    return 0;
}
"""

PY_GRADE = """
# grade demo
def grade(score):
    if score >= 90:
        return "A"
    elif score >= 60:
        return "B"
    else:
        return "C"

total = 0
for i in range(1, 11):
    total += i
print(total)
print(grade(85))
print("even" if total % 2 == 0 else "odd")
"""

JS_SQUARES = """
// squares
const square = (n) => n * n;
let values = [1, 2, 3, 4];
let sum = 0;
for (const v of values) {
  sum += square(v);
}
console.log(`sum=${sum}`);
console.log(sum > 20 ? "big" : "small");
"""


def run_python(code: str) -> str:
    proc = subprocess.run([sys.executable, "-c", code],
                          capture_output=True, text=True, timeout=10)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


def run_node(code: str) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "out.js"
        path.write_text(code, encoding="utf-8")
        proc = subprocess.run(["node", str(path)],
                              capture_output=True, text=True, timeout=10)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


def run_c(code: str) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "out.c"
        exe = Path(tmp) / "out"
        src.write_text(code, encoding="utf-8")
        build = subprocess.run(
            ["gcc", "-std=c11", "-Wall", "-Wextra", "-o", str(exe), str(src), "-lm"],
            capture_output=True, text=True, timeout=30)
        assert build.returncode == 0, build.stderr
        proc = subprocess.run([str(exe)], capture_output=True, text=True, timeout=10)
    assert proc.returncode == 0, proc.stderr
    return proc.stdout


class TestDirections(unittest.TestCase):
    def test_c_to_python_executes(self):
        result = convert(C_FIB, "c", "python")
        out = run_python(result.code)
        self.assertTrue(out.endswith("total=88\n"))
        self.assertIn("# fibonacci", result.code)
        self.assertIn("for i in range(10):", result.code)

    @unittest.skipUnless(shutil.which("node"), "node not available")
    def test_c_to_javascript_executes(self):
        result = convert(C_FIB, "c", "javascript")
        self.assertTrue(run_node(result.code).endswith("total=88\n"))
        self.assertIn("console.log", result.code)

    @unittest.skipUnless(shutil.which("gcc"), "gcc not available")
    def test_python_to_c_executes(self):
        result = convert(PY_GRADE, "python", "c")
        self.assertEqual(run_c(result.code), "55\nB\nodd\n")
        self.assertIn("#include <stdio.h>", result.code)
        self.assertIn("int main(void)", result.code)

    @unittest.skipUnless(shutil.which("node"), "node not available")
    def test_python_to_javascript_executes(self):
        result = convert(PY_GRADE, "python", "javascript")
        self.assertEqual(run_node(result.code), "55\nB\nodd\n")

    def test_javascript_to_python_executes(self):
        result = convert(JS_SQUARES, "javascript", "python")
        self.assertEqual(run_python(result.code), "sum=30\nbig\n")

    @unittest.skipUnless(shutil.which("gcc"), "gcc not available")
    def test_javascript_to_c_executes(self):
        result = convert(JS_SQUARES, "javascript", "c")
        self.assertEqual(run_c(result.code), "sum=30\nbig\n")

    def test_round_trip_c_python_c(self):
        py = convert(C_FIB, "c", "python").code
        back = convert(py, "python", "c").code
        self.assertIn("int fib(int n)", back)
        if shutil.which("gcc"):
            self.assertTrue(run_c(back).endswith("total=88\n"))


class TestFeatures(unittest.TestCase):
    def test_while_and_compound_assignment(self):
        src = "x = 5\nwhile x > 0:\n    x -= 1\nprint(x)\n"
        self.assertEqual(run_python(convert(src, "python", "python").code), "0\n")
        js = convert(src, "python", "javascript").code
        self.assertIn("while (x > 0)", js)

    def test_increment_decrement(self):
        src = "int main(void) { int i = 0; i++; ++i; i--; printf(\"%d\\n\", i); return 0; }"
        self.assertEqual(run_python(convert(src, "c", "python").code), "1\n")

    def test_ternary_and_logic(self):
        src = 'let a = 3; console.log(a > 2 && a < 5 ? "yes" : "no");'
        self.assertEqual(run_python(convert(src, "javascript", "python").code), "yes\n")

    def test_string_and_bool_literals(self):
        src = 'name = "Ada"\nready = True\nprint(name)\nprint(ready)\n'
        js = convert(src, "python", "javascript").code
        self.assertIn('let name = "Ada";', js)
        self.assertIn("let ready = true;", js)
        c = convert(src, "python", "c").code
        self.assertIn("#include <stdbool.h>", c)

    def test_printf_format_expansion(self):
        src = ('int main(void) { int n = 7; double pi = 3.5; '
               'printf("n=%d pi=%g\\n", n, pi); return 0; }')
        self.assertEqual(run_python(convert(src, "c", "python").code),
                         "n=7 pi=3.5\n")

    def test_range_with_step(self):
        src = "for i in range(10, 0, -2):\n    print(i)\n"
        js = convert(src, "python", "javascript").code
        self.assertIn("i -= 2", js)
        self.assertIn("i > 0", js)

    def test_fstring_and_template(self):
        py = 'name = "Bo"\nprint(f"hi {name}")\n'
        self.assertIn("console.log(`hi ${name}`);",
                      convert(py, "python", "javascript").code)
        js = 'let name = "Bo"; console.log(`hi ${name}`);'
        self.assertEqual(run_python(convert(js, "javascript", "python").code),
                         "hi Bo\n")

    def test_list_index_and_len(self):
        src = "nums = [10, 20, 30]\nprint(nums[1])\nprint(len(nums))\n"
        js = convert(src, "python", "javascript").code
        self.assertIn("nums.length", js)
        self.assertEqual(run_python(convert(src, "python", "python").code),
                         "20\n3\n")

    def test_comments_preserved(self):
        self.assertIn("# hello", convert("// hello\nlet x = 1;",
                                         "javascript", "python").code)
        self.assertIn("// hello", convert("# hello\nx = 1",
                                          "python", "javascript").code)

    def test_power_operator(self):
        src = "print(2 ** 10)\n"
        self.assertIn("Math.pow(2, 10)",
                      convert(src, "python", "javascript").code)
        c = convert(src, "python", "c").code
        self.assertIn("#include <math.h>", c)

    def test_warnings_for_lossy_conversions(self):
        src = 'msg = "a" + "b"\nprint(msg)\n'
        result = convert(src, "python", "c")
        self.assertTrue(any("string concatenation" in w for w in result.warnings))

    def test_aliases_and_detection(self):
        self.assertEqual(detect_language("a.c"), "c")
        self.assertEqual(detect_language("a.py"), "python")
        self.assertEqual(detect_language("a.js"), "javascript")
        self.assertIsNone(detect_language("a.txt"))
        result = convert("x = 1\n", "py", "js")
        self.assertEqual(result.target_language, "javascript")


class TestErrors(unittest.TestCase):
    def test_bad_python(self):
        with self.assertRaises(ConversionError):
            convert("def broken(:\n", "python", "c")

    def test_bad_c(self):
        with self.assertRaises(ConversionError):
            convert("int main(void) { int x = ; }", "c", "python")

    def test_unsupported_language(self):
        with self.assertRaises(ConversionError):
            convert("x = 1", "cobol", "python")

    def test_non_string_arguments_raise_conversion_error(self):
        with self.assertRaises(ConversionError):
            convert(None, "python", "c")
        with self.assertRaises(ConversionError):
            convert("x = 1", None, "c")
        self.assertIsNone(detect_language(None))
        self.assertEqual(detect_language("add.hex"), "binary")

    def test_class_rejected_clearly(self):
        with self.assertRaises(ConversionError):
            convert("class Foo:\n    pass\n", "python", "javascript")


if __name__ == "__main__":
    unittest.main()
