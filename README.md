# LangBridge

**▶ 在线演示（浏览器里直接转换，无需安装）：https://manwcismo.github.io/langbridge/**

![LangBridge 演示：C 代码一键转成 Python](docs/demo.png)

**23 个目标的代码翻译器** —— 20 种编程语言 + B 语言 + x86-64 汇编 + 原始机器码，
把常见教学代码在它们之间互转。拖入一个 `.rs` 文件，选择输出 Go，
就能拿到等价代码；反过来也行。

> LangBridge translates common teaching code between 20 programming
> languages, the historical B language, x86-64 assembly and raw machine
> code, through a shared intermediate representation (IR).
> Zero runtime dependencies, Python 3.10+, MIT licensed.

![license](https://img.shields.io/badge/license-MIT-green)
![python](https://img.shields.io/badge/python-3.10%2B-blue)

## 支持的语言

| 语言 | 标识 | 扩展名 | 入口样板 |
|---|---|---|---|
| C | `c` | `.c .h` | `int main(void)` / `printf` |
| C++ | `cpp` | `.cpp .cc .cxx .hpp` | `#include <iostream>` / `std::cout` |
| Python | `python` | `.py` | 顶层代码 / `print` |
| JavaScript | `javascript` | `.js .mjs` | 顶层代码 / `console.log` |
| TypeScript | `typescript` | `.ts` | 类型标注 / `console.log` |
| Java | `java` | `.java` | `public class Main` / `System.out.println` |
| C# | `csharp` | `.cs` | `using System;` / `Console.WriteLine` |
| Go | `go` | `.go` | `package main` / `fmt.Println` |
| Rust | `rust` | `.rs` | `fn main` / `println!` |
| PHP | `php` | `.php` | `<?php` / `$变量` / `echo` |
| Ruby | `ruby` | `.rb` | `def … end` / `puts` |
| Kotlin | `kotlin` | `.kt .kts` | `fun main()` / `println` |
| Swift | `swift` | `.swift` | 顶层代码 / `print` |
| Dart | `dart` | `.dart` | `void main()` / `print` |
| Scala | `scala` | `.scala .sc` | `object Main` / `println` |
| Lua | `lua` | `.lua` | `function … end` / `print` |
| Perl | `perl` | `.pl .pm` | `sub` / `my $x` / `print` |
| R | `r` | `.r` | `f <- function(x)` / `cat` |
| Julia | `julia` | `.jl` | `function … end` / `println` |
| Haskell | `haskell` | `.hs .lhs` | `main = do` / `print` |
| B | `b` | `.b` | `main() { extrn printf; … }` |
| x86-64 汇编 | `asm` | `.asm .s` | NASM 风格 / Linux syscall |
| 机器码 | `binary` | `.bin .hex` | 原始 x86-64 字节（hex dump 显示） |

所有语言都先解析成同一套 IR，再从 IR 生成目标语言，所以任意两种语言
之间都能互转（23 × 22 个方向），不需要为每一对语言单独写转换器。

## 快速开始

不需要安装任何第三方包，克隆后直接用：

```bash
git clone https://github.com/manwcismo/langbridge.git
cd langbridge

# 按扩展名自动识别源语言
python -m langbridge examples/fibonacci.rs --to go
python -m langbridge examples/Fibonacci.java --to python
python -m langbridge examples/grade.py --to rust -o grade.rs

# 汇编 / 机器码
python -m langbridge examples/grade.py --to asm
python -m langbridge examples/grade.py --to binary -o grade.bin   # 写原始字节
python -m langbridge examples/add.hex --from binary --to python

# 从 stdin 读、到 stdout 写
echo 'print(1 + 2)' | python -m langbridge - --from python --to kotlin
```

也可以安装成命令：

```bash
pip install .
langbridge examples/fibonacci.c --to javascript
langbridge --version
```

退出码：`0` 成功；`1` 转换失败（语法不支持等，原因打到 stderr）；
`2` 读/写文件失败、输入不是 UTF-8 文本，或参数错误（如无法按扩展名
识别源语言又没给 `--from`）。`--from` / `--to` 还接受别名
`py`、`js`、`c++`、`c#`、`assembly`、`bin`。机器码作源时，
`.bin` 原始字节、`.hex` 十六进制文本、以及
`--from binary` 从 stdin 读原始字节都支持。

## 网页版（拖拽转换）

```bash
python -m langbridge --web
# 打开 http://127.0.0.1:8765/
```

把源代码文件拖进去（或粘贴代码），选择目标语言，一键转换、复制或下载。
纯标准库实现，无 CDN、无第三方依赖。binary 目标在网页里显示 hex dump。

## 作为库使用

```python
from langbridge import convert

result = convert(open("fibonacci.kt").read(), "kotlin", "ruby")
print(result.code)
print(result.warnings)   # 有损转换会在这里说明
```

## 支持的代码子集

面向**教学代码和小型脚本**，各语言覆盖同一套子集：

- 变量声明、赋值、复合赋值（`+=` 等）、`++` / `--`
- 算术、比较、逻辑运算，三目表达式（无三目的语言自动改写）
- `if / else if / else`、`while`、`for`、range 循环、for-each
- 函数、递归、默认参数、`return`、`break` / `continue`
- 打印互转：`printf` / `print` / `console.log` / `System.out.println` /
  `Console.WriteLine` / `fmt.Println` / `println!` / `echo` / `puts` 等，
  含 printf 格式串展开、f-string / 模板字符串 / 字符串插值
- 字符串、数字、布尔、列表/数组与下标、`len()` 类长度表达式
- 注释尽量保留

`examples/` 里每种语言都有一个 Fibonacci 小例子，可以逐个试。


## 汇编与机器码（诚实说明）

- **汇编**是 x86-64 NASM 风格子集。IR → 汇编生成可读的完整小程序
  （`_start`、Linux syscall 打印整数/字符串、函数与递归、条件/循环标签、
  固定大小数组），可用 `nasm -f elf64 prog.asm && ld prog.o -o prog`
  汇编链接运行。汇编 → IR 解析同一子集（含 `mov/add/sub/cmp/jmp/je/jne/
  jl/jg/call/ret`、标签、寄存器变量），能把生成的汇编提升回结构化代码。
- **机器码**是原始 x86-64 字节（不是 ELF 可执行文件）。目标为 binary 时
  输出 hex dump，CLI 写 `.bin` 时写原始字节；编码覆盖
  `mov/add/sub/cmp/条件跳转/call/ret/push/pop` 等指令子集，与汇编子集衔接。
- **任意二进制程序无法可靠还原成高级语言**，LangBridge 不假装能做到：
  binary 作为源时只反汇编并提升上述指令子集（简单程序如
  `mov eax,5; add eax,3; ret` 可以转回 Python 并执行；完整程序的机器码
  只能得到近似的结构，变量名、字符串等信息已经丢失）。

## 已知限制

这是教学子集翻译器，不是完整的语言前端。以下情况不支持或只是近似，
近似处都会给出 `warning:`：

- 类/OOP（Java/C#/Scala 的类包装会被剥离、方法变普通函数并警告）、
  指针、结构体、异常、生成器、装饰器、模块系统、多文件项目
- 转静态类型语言时类型靠推断；推不出来时猜 `int` 并警告。
  Python 函数参数默认按 `int` 处理，字符串参数请加类型标注
- 整数除法、字符串拼接、`len()` 等语义差异是近似转换
- Haskell 只承诺教学子集（函数方程、guards、`let`、if、递归、列表、
  `main = do` 打印）；生成时用 `IORef` 模拟可变变量
- B 语言无浮点、无长度运算；全局变量会移入 `main()` 并警告
- Lua/Julia 下标从 1 开始，转换时保留原样并警告；Lua 无 `continue`
- Perl/R 通过变换复用大括号解析器，复杂正则/引用代码不支持
- 汇编子集是整数运算（浮点截断并警告）、最多 6 个参数、
  for-each 需要本程序内声明的固定大小数组
- 输入语句（`scanf` / `input` / `prompt`）暂不支持
- 注释位置可能略有移动

## 项目结构

```
langbridge/
  ir.py              中间表示（所有语言的枢纽）
  clike.py           大括号语言解析器（C/C++/Java/C#/Go/Rust/TS/JS/PHP/
                     Kotlin/Swift/Dart/Scala/B，及 Perl/R 变换后复用）
  pyfront.py         Python 解析器（基于 ast）
  rubyfront.py       Ruby 解析器
  scriptfront.py     Lua/Julia/Perl/R/Haskell 解析器
  generate.py        C/Python/JavaScript 生成器
  generate_more.py   C++/Java/C#/Go/Rust/TS/PHP/Ruby/Kotlin/Swift/Dart/
                     Scala/B 生成器
  generate_script.py Lua/Perl/R/Julia/Haskell 生成器
  asm.py             x86-64 汇编生成/解析 + 机器码编码/解码
  converter.py       convert() 公共 API、语言与扩展名注册表
  cli.py / web.py    命令行与拖拽网页 UI
examples/            每种语言一个小例子
tests/               单元测试（含真实执行验证）
```

## 测试

```bash
python -m unittest discover -s tests -v
```

测试包含：每种语言的示例转 Python 后**实际执行**核对输出、Python 转
每种语言的结构断言、跨语言抽测（Java→Go、Rust→C++ 等），以及环境有
对应工具链时的真实编译运行（g++、Node、Perl、gcc 等按可用性跳过）；
汇编往返、机器码编码/解码往返、生成的机器码实际执行也在测试内。

## 许可证

MIT，见 [LICENSE](LICENSE)。
