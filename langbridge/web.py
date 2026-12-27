"""Local drag-and-drop web UI built on the standard library only."""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .converter import (EXTENSIONS, LANGUAGES, OUTPUT_EXTENSIONS,
                        convert, detect_language)
from .ir import ConversionError

PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>LangBridge — 代码语言翻译器</title>
<style>
  :root { --bg:#0f1420; --card:#171e2e; --line:#2a3550; --text:#e8edf7;
          --muted:#93a1bd; --accent:#4f8cff; --accent2:#22c3aa; }
  * { box-sizing:border-box; }
  body { margin:0; font-family:system-ui,-apple-system,"Segoe UI",sans-serif;
         background:var(--bg); color:var(--text); }
  header { padding:28px 20px 8px; text-align:center; }
  header h1 { margin:0; font-size:30px; letter-spacing:.5px; }
  header h1 span { color:var(--accent); }
  header p { color:var(--muted); margin:8px 0 0; }
  main { max-width:1100px; margin:20px auto 40px; padding:0 16px; }
  .bar { display:flex; gap:10px; align-items:center; flex-wrap:wrap;
         justify-content:center; margin-bottom:14px; }
  select, button { font:inherit; border-radius:10px; border:1px solid var(--line);
                   background:var(--card); color:var(--text); padding:9px 14px; }
  button { cursor:pointer; }
  button.primary { background:var(--accent); border-color:var(--accent);
                   color:#fff; font-weight:600; padding:9px 26px; }
  button:hover { filter:brightness(1.15); }
  .grid { display:grid; grid-template-columns:1fr 1fr; gap:14px; }
  @media (max-width:760px){ .grid{ grid-template-columns:1fr; } }
  .pane { background:var(--card); border:1px solid var(--line);
          border-radius:14px; overflow:hidden; }
  .pane h2 { margin:0; padding:10px 14px; font-size:14px; color:var(--muted);
             border-bottom:1px solid var(--line); display:flex;
             justify-content:space-between; align-items:center; }
  textarea { width:100%; height:380px; border:0; resize:vertical; padding:14px;
             background:transparent; color:var(--text); outline:none;
             font:14px/1.55 ui-monospace,Menlo,Consolas,monospace; }
  #drop { border:2px dashed var(--line); border-radius:14px; padding:22px;
          text-align:center; color:var(--muted); margin-bottom:14px;
          transition:.15s; cursor:pointer; }
  #drop.over { border-color:var(--accent2); color:var(--accent2);
               background:rgba(34,195,170,.07); }
  #warnings { color:#ffb454; font-size:14px; margin-top:12px; white-space:pre-wrap; }
  #status { color:var(--muted); font-size:14px; text-align:center; min-height:20px; }
  .mini { padding:4px 10px; font-size:13px; }
</style>
</head>
<body>
<header>
  <h1>Lang<span>Bridge</span></h1>
  <p>20 种编程语言 + B + x86-64 汇编 + 机器码 · 拖入文件，选择目标语言，一键转换</p>
</header>
<main>
  <div id="drop">📂 把源代码文件拖到这里，或点击选择文件
    <input type="file" id="file" accept="__ACCEPT__" hidden></div>
  <div class="bar">
    <label>源语言
      <select id="from">
        <option value="auto">自动识别</option>
__FROM_OPTIONS__
      </select></label>
    <button id="swap" title="交换语言">⇄</button>
    <label>目标语言
      <select id="to">
__TO_OPTIONS__
      </select></label>
    <button class="primary" id="go">转换 Convert</button>
  </div>
  <div class="grid">
    <section class="pane"><h2><span>源代码 Source</span>
      <button class="mini" id="sample">载入示例</button></h2>
      <textarea id="src" spellcheck="false"
        placeholder="在这里粘贴代码，或把文件拖到上方…"></textarea></section>
    <section class="pane"><h2><span>转换结果 Result</span>
      <span><button class="mini" id="copy">复制</button>
      <button class="mini" id="download">下载</button></span></h2>
      <textarea id="dst" spellcheck="false" readonly
        placeholder="转换结果会显示在这里"></textarea></section>
  </div>
  <div id="warnings"></div>
  <p id="status"></p>
</main>
<script>
const $ = id => document.getElementById(id);
let filename = "";
const SAMPLE = `#include <stdio.h>\n\nint fib(int n) {\n    if (n < 2) {\n        return n;\n    }\n    return fib(n - 1) + fib(n - 2);\n}\n\nint main(void) {\n    for (int i = 0; i < 10; i++) {\n        printf("%d\\n", fib(i));\n    }\n    return 0;\n}\n`;
$("sample").onclick = () => { $("src").value = SAMPLE; $("from").value = "c";
                              filename = "fib.c"; convert(); };
const drop = $("drop");
drop.onclick = () => $("file").click();
["dragover","dragenter"].forEach(e => drop.addEventListener(e, ev => {
  ev.preventDefault(); drop.classList.add("over"); }));
["dragleave","drop"].forEach(e => drop.addEventListener(e, ev => {
  ev.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", ev => {
  const f = ev.dataTransfer.files[0]; if (f) readFile(f); });
$("file").onchange = ev => { const f = ev.target.files[0]; if (f) readFile(f); };
function readFile(f) {
  filename = f.name;
  f.text().then(text => { $("src").value = text;
    $("status").textContent = "已载入 " + f.name; convert(); });
}
$("swap").onclick = () => {
  const from = $("from").value, to = $("to").value;
  if (from !== "auto") { $("from").value = to; $("to").value = from; }
  if ($("dst").value) { $("src").value = $("dst").value; filename = ""; }
};
async function convert() {
  const body = { code: $("src").value, from: $("from").value,
                 to: $("to").value, filename };
  $("status").textContent = "转换中…";
  try {
    const res = await fetch("/api/convert", { method:"POST",
      headers:{"Content-Type":"application/json"}, body: JSON.stringify(body) });
    const data = await res.json();
    if (!res.ok) throw new Error(data.error || res.statusText);
    $("dst").value = data.code;
    $("warnings").textContent = data.warnings.length
      ? "⚠ " + data.warnings.join("\n⚠ ") : "";
    $("status").textContent = data.source_language + " → " +
      data.target_language + " 转换完成";
  } catch (err) {
    $("warnings").textContent = "❌ " + err.message;
    $("status").textContent = "";
  }
}
$("go").onclick = convert;
$("copy").onclick = async () => {
  await navigator.clipboard.writeText($("dst").value);
  $("status").textContent = "已复制到剪贴板";
};
$("download").onclick = () => {
  const ext = __EXTENSIONS__[$("to").value] || ".txt";
  const base = (filename || "converted").replace(/\.[^.]*$/, "");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([$("dst").value], {type:"text/plain"}));
  a.download = base + ext; a.click(); URL.revokeObjectURL(a.href);
};
</script>
</body>
</html>
"""

_LABELS = {"c": "C", "cpp": "C++", "python": "Python",
           "javascript": "JavaScript", "typescript": "TypeScript",
           "java": "Java", "csharp": "C#", "go": "Go", "rust": "Rust",
           "php": "PHP", "ruby": "Ruby", "kotlin": "Kotlin",
           "swift": "Swift", "dart": "Dart", "scala": "Scala",
           "lua": "Lua", "perl": "Perl", "r": "R", "julia": "Julia",
           "haskell": "Haskell", "b": "B", "asm": "x86-64 汇编 (NASM)",
           "binary": "机器码 Binary (hex)"}
_OPTIONS = "\n".join(
    f'        <option value="{lang}">{_LABELS.get(lang, lang)}</option>'
    for lang in LANGUAGES)
_TO_OPTIONS = "\n".join(
    f'        <option value="{lang}"'
    f'{" selected" if lang == "python" else ""}>'
    f'{_LABELS.get(lang, lang)}</option>'
    for lang in LANGUAGES)
PAGE = (PAGE.replace("__ACCEPT__", ",".join(sorted(EXTENSIONS)))
            .replace("__FROM_OPTIONS__", _OPTIONS)
            .replace("__TO_OPTIONS__", _TO_OPTIONS)
            .replace("__EXTENSIONS__", json.dumps(OUTPUT_EXTENSIONS)))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # keep the console quiet
        pass

    def _send(self, status, body: bytes, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
        elif self.path == "/api/health":
            self._send(200, b'{"ok": true}', "application/json")
        else:
            self._send(404, b'{"error": "not found"}', "application/json")

    def do_POST(self):
        if self.path != "/api/convert":
            self._send(404, b'{"error": "not found"}', "application/json")
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            if length < 0 or length > 2_000_000:
                raise ValueError("request body too large")
            payload = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(payload, dict):
                raise ValueError("JSON body must be an object")
            source_lang = payload.get("from", "auto")
            if source_lang in ("auto", "", None):
                source_lang = detect_language(payload.get("filename", ""))
                if not source_lang:
                    raise ConversionError(
                        "无法自动识别源语言，请手动选择 / cannot detect source language")
            result = convert(payload.get("code", ""), source_lang,
                             payload.get("to", "python"))
            body = json.dumps({
                "code": result.code,
                "warnings": result.warnings,
                "source_language": result.source_language,
                "target_language": result.target_language,
                "extension": OUTPUT_EXTENSIONS[result.target_language],
            }).encode("utf-8")
            self._send(200, body, "application/json; charset=utf-8")
        except ConversionError as exc:
            self._send(400, json.dumps({"error": str(exc)}).encode("utf-8"),
                       "application/json; charset=utf-8")
        except (ValueError, TypeError) as exc:
            self._send(400, json.dumps({"error": f"bad request: {exc}"}).encode(),
                       "application/json; charset=utf-8")


def make_server(host="127.0.0.1", port=8765) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), Handler)


def serve(host="127.0.0.1", port=8765):
    server = make_server(host, port)
    print(f"LangBridge web UI: http://{host}:{server.server_address[1]}/")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
