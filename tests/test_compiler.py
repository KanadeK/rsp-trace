"""Optional real-compiler oracles. Only synthetic fixtures are executed.

CI explicitly pulls the official versioned compiler images before enabling these.
The application does not import this module or run any compiler/container.
"""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from rsp_trace.core import trace_response


class CompilerOracleTests(unittest.TestCase):
    def oracle(self, dialect, image, version):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "source file.c").write_text("VALUE\nTEXT\n", encoding="utf-8")
            (root / "nested.rsp").write_text('-DVALUE=42 "source file.c"', encoding="utf-8")
            command = [
                "docker",
                "run",
                "--rm",
                "--network",
                "none",
                "--mount",
                f"type=bind,source={root},target=/work,readonly",
                "--workdir",
                "/work",
                image,
                "gcc",
            ]
            actual_version = subprocess.check_output(command + ["-dumpfullversion"], timeout=45)
            self.assertEqual(actual_version.decode().strip(), version)
            cases = [
                '-E -P -x c -DVALUE=42 -DTEXT=hello "source file.c"',
                "-E -P -x c -DTEXT='\"hello world\"' @nested.rsp",
                r"""-E -P -x c '-DTEXT="C:\new\path"' @nested.rsp""",
                '-E -P -x c -DVALUE=\\\n7 -DTEXT=ok "source file.c"',
            ]
            for source in cases:
                with self.subTest(dialect=dialect, source=source):
                    (root / "main.rsp").write_bytes(source.encode())
                    report = trace_response("main.rsp", cwd=root, dialect=dialect)
                    self.assertTrue(report["complete"], report["findings"])
                    direct = [item["value"] for item in report["arguments"]]
                    original = subprocess.run(
                        command + ["@main.rsp"], capture_output=True, timeout=45
                    )
                    expanded = subprocess.run(command + direct, capture_output=True, timeout=45)
                    self.assertEqual(
                        (original.returncode, original.stdout),
                        (expanded.returncode, expanded.stdout),
                        (original.stderr, expanded.stderr),
                    )
                    self.assertEqual(original.returncode, 0, original.stderr)

    @unittest.skipUnless(os.environ.get("RSPTRACE_GCC13_IMAGE"), "GCC 13 container not enabled")
    def test_gcc13_response_vs_expanded_argv(self):
        self.oracle("gcc13", os.environ["RSPTRACE_GCC13_IMAGE"], "13.3.0")

    @unittest.skipUnless(os.environ.get("RSPTRACE_GCC15_IMAGE"), "GCC 15 container not enabled")
    def test_gcc15_response_vs_expanded_argv(self):
        self.oracle("gcc15", os.environ["RSPTRACE_GCC15_IMAGE"], "15.2.0")
