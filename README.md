# rsp-trace

Explain where the arguments in a GCC response file come from, without running a
compiler. Expand nested `@file` references into an ordered ledger with original
file/line/column, UTF-8 byte offset, include chain and hashes of the files inspected.

This is useful when a generated build hides options in several response files:
which file added that include directory, why did the same flags appear twice, and
which working directory is a nested reference resolved against?

## Install and try

Requires Python 3.11+. No runtime dependencies, compiler, Docker, network or credentials
are required by the application. It is distributed through GitHub, not PyPI.

```text
git clone https://github.com/KanadeK/rsp-trace.git
cd rsp-trace
python -m venv .venv
```

Activate with `source .venv/bin/activate` on Linux/macOS or `.venv\Scripts\Activate.ps1`
in PowerShell. You can also invoke the environment's Python executable directly.

```text
python -m pip install .
rsp-trace build.rsp --cwd examples --dialect gcc13
rsp-trace build.rsp --cwd examples --dialect gcc15 --format json
rsp-trace cycle-a.rsp --cwd examples --dialect gcc13
```

The first two commands exit **0** and show ten arguments, including repeated flags
from `common.rsp`. The last command exits **1**, identifying the deliberate include
cycle. The example is an argument inspection fixture, not a complete C build.
`python -m rsp_trace` is equivalent to the console command.

## Choose the actual quoting rules

`--dialect` is required. It is never guessed from the host OS or a compiler on PATH.

| Profile | Reference behavior |
|---|---|
| `gcc13` | GCC 13.3.0: backslash escapes the next character in all quote contexts, including newline |
| `gcc15` | GCC 15.2.0: single quotes preserve backslashes; double quotes only escape dollar, backtick, double quote, backslash and LF; backslash-LF is removed outside single quotes |

For example, run `rsp-trace quoting.rsp --cwd examples --dialect gcc13` and then
repeat with `gcc15`. The old profile removes the backslashes in the quoted paths;
the newer profile preserves them. These profile names are reference versions, not
a promise about every vendor compiler with that major version. No MSVC, clang-cl,
linker-specific, Java, or Windows CRT response-file syntax is implemented.

Both profiles recognize ASCII whitespace, single/double quotes, adjacent quoted and
unquoted fragments, empty quoted arguments and leading `@` includes after decoding.
`#` is ordinary text, not a comment. No variable, glob, command or tilde expansion
occurs. `-Wl,@file` is passed through; the GCC driver does not expand it as a standalone
response reference. Input is UTF-8 without BOM. CRLF is **not** silently normalized:
these profiles model byte-level Linux reads, not Windows C-runtime text translation.

## Paths, missing files and bounds

`--cwd` is the compiler's working directory, defaulting to the current directory.
The entry file and **all** nested relative includes resolve against it. They do not
resolve against the including file's parent. `--root` is the permitted response-file
tree (default: cwd); it may be a wider ancestor when a build uses `../flags.rsp`.
Resolved symlink targets must remain within root. Directory/special-file inputs fail.
Only referenced response files are read, never source files named in ordinary arguments.

Unlike GCC's permissive handling, this preflight rejects missing includes, NUL, BOM,
unclosed quotes and dangling backslashes. GCC can leave missing `@files` as literal
arguments, and may accept malformed quoting; a successful trace therefore covers a
deliberately stricter subset. The tool reports the first failure with its include chain.
On any failure, `complete` is false and `arguments` is empty; a partial argv is never
presented as a complete result.

Default limits: 1 MiB per file, 8 MiB total bytes including repeated reads, 256 file
visits, 16 levels of includes, 10,000 arguments, 64 KiB per decoded argument. Exceeding
a limit fails explicitly. Repeated includes preserve their order and multiplicity;
only repeats on the active include stack are cycles. The Python API exposes a frozen
`Limits` object for controlled use; the CLI uses the documented fixed limits.

Host path semantics apply. This is not a Windows-to-Unix path translator, a filesystem
sandbox against concurrent replacement, or a compiler-option validator. The tool
cannot predict later compiler/linker expansion, environment injection, or which
options win semantically. Do not treat traced arguments as safe to execute.

## Output and exit codes

Text reports quote input-derived values so terminal controls cannot execute. JSON
uses escaped Unicode and `schema_version: 1`, with:

- `complete`, `dialect`, explicit `root` and `cwd`, and `total_bytes_read`;
- `arguments`: ordered `index`, decoded `value`, `origin` and `via` include chain;
- `files`: one record per visit, with relative path, byte count, SHA-256 and `via`;
- `findings`: code, message, origin and include chain when expansion fails.

Lines and columns are 1-based, counted by LF and Unicode code points; byte offsets
are zero-based UTF-8 positions. JSON can reveal command definitions, paths or secrets
embedded in flags. Review it before sharing; the tool is an inspector, not a redactor.

Exit **0**: complete trace. Exit **1**: response-file problem (`RP001` unreadable or
invalid include, `RP002` cycle, `RP003` root escape, `RP004` encoding/NUL/BOM,
`RP005` quoting, `RP006` resource limit). Exit **2**: invalid CLI usage or base-directory
configuration. No input is rewritten and no cache is created.

## Verification, references and removal

See [CONTRIBUTING.md](CONTRIBUTING.md). Unit/integration tests cover quoting, empty
arguments, Unicode offsets, working-directory resolution, repeated includes, cycles,
path bounds, budget exhaustion, terminal safety and subprocess exit codes. Linux CI
also pulls the official versioned GCC 13.3.0 and 15.2.0 images and compares preprocessing
with `@file` against the traced argument list, using only synthetic test fixtures.
Other environments explicitly skip these optional compiler tests. Docker is a test
dependency only; the package does not import or invoke it.

The [GCC manual](https://gcc.gnu.org/onlinedocs/gcc/Overall-Options.html) explains
response files. Profile references are the upstream
[GCC 13.3.0 implementation](https://github.com/gcc-mirror/gcc/blob/releases/gcc-13.3.0/libiberty/argv.c)
and [GCC 15.2.0 implementation](https://github.com/gcc-mirror/gcc/blob/releases/gcc-15.2.0/libiberty/argv.c).
[mvdan/responsefile](https://github.com/mvdan/responsefile) provides a Go parsing/writing
library. This project provides a focused inspection CLI and provenance ledger. Its
Python implementation is original; no GCC or competitor source is copied or vendored.
The project uses the [MIT license](LICENSE).

```text
python -m pip uninstall rsp-trace
```

Deactivate and delete a dedicated `.venv` and clone when no longer needed.

## 中文说明

离线展开 GCC 的 `@响应文件`，为每个参数给出来源文件、行列、字节位置和包含链，
保留重复包含顺序并记录文件哈希。必须明确选择 `gcc13` 或 `gcc15` 引号规则，避免
不同版本的反斜杠行为被混为一谈。嵌套相对路径按编译器工作目录解析。循环、越界、
缺文件、异常编码和超限会明确失败，不输出不完整的参数向量。工具不执行编译器、
不修改文件、不判断参数安全性；具体限制及可运行示例见上文。
