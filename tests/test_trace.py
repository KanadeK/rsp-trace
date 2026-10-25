import json
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from rsp_trace.core import Limits, trace_response


class TraceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def put(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
        return path

    def trace(self, name="main.rsp", **kwargs):
        return trace_response(name, cwd=self.root, dialect="gcc13", **kwargs)

    def test_order_repeats_and_provenance(self):
        self.put("main.rsp", "-O2 @common.rsp -g @common.rsp")
        self.put("common.rsp", '-I "include path"')
        result = self.trace()
        self.assertTrue(result["complete"])
        self.assertEqual(
            [x["value"] for x in result["arguments"]],
            ["-O2", "-I", "include path", "-g", "-I", "include path"],
        )
        self.assertEqual(len(result["files"]), 3)
        arg = result["arguments"][2]
        self.assertEqual(arg["origin"]["path"], "common.rsp")
        self.assertEqual(arg["via"][0]["column"], 5)
        self.assertEqual(result, self.trace())

    def test_nested_references_resolve_against_cwd(self):
        self.put("dir/main.rsp", "@flags.rsp")
        self.put("flags.rsp", "correct")
        self.put("dir/flags.rsp", "wrong")
        self.assertEqual(self.trace("dir/main.rsp")["arguments"][0]["value"], "correct")

    def test_cwd_can_be_nested_within_root(self):
        self.put("build/main.rsp", "@../flags.rsp")
        self.put("flags.rsp", "-g")
        result = trace_response(
            "main.rsp", cwd=self.root / "build", root=self.root, dialect="gcc13"
        )
        self.assertTrue(result["complete"])

    def test_cycle_discards_incomplete_argv(self):
        self.put("main.rsp", "prefix @other.rsp")
        self.put("other.rsp", "@main.rsp")
        result = self.trace()
        self.assertFalse(result["complete"])
        self.assertEqual(result["arguments"], [])
        self.assertEqual(result["findings"][0]["code"], "RP002")
        self.assertEqual(len(result["findings"][0]["via"]), 2)

    def test_missing_include(self):
        self.put("main.rsp", "@missing.rsp")
        result = self.trace()
        self.assertEqual(result["findings"][0]["code"], "RP001")
        self.assertEqual(result["findings"][0]["origin"]["column"], 1)

    def test_root_escape_is_rejected_before_read(self):
        self.put("main.rsp", "@../outside.rsp")
        self.assertEqual(self.trace()["findings"][0]["code"], "RP003")

    def test_directory_and_empty_at_rejected(self):
        self.put("main.rsp", "@.")
        self.assertEqual(self.trace()["findings"][0]["code"], "RP001")
        self.put("main.rsp", "@")
        self.assertEqual(self.trace()["findings"][0]["code"], "RP001")

    def test_quoted_at_is_still_an_include(self):
        self.put("main.rsp", '"@name with spaces.rsp"')
        self.put("name with spaces.rsp", "hello")
        self.assertEqual(self.trace()["arguments"][0]["value"], "hello")

    def test_option_embedded_at_is_not_an_include(self):
        self.put("main.rsp", "-Wl,@linker.rsp -DADDR=a@b")
        self.assertTrue(self.trace()["complete"])

    def test_hashed_files_and_read_only(self):
        import hashlib

        path = self.put("main.rsp", "-O2\n")
        before = path.read_bytes()
        result = self.trace()
        self.assertEqual(result["files"][0]["sha256"], hashlib.sha256(before).hexdigest())
        self.assertEqual(path.read_bytes(), before)

    def test_repeated_bytes_and_visits_are_bounded(self):
        self.put("main.rsp", "@empty.rsp @empty.rsp")
        self.put("empty.rsp", "")
        self.assertEqual(
            self.trace(limits=replace(Limits(), files=2))["findings"][0]["code"], "RP006"
        )
        self.put("main.rsp", "@a.rsp @a.rsp")
        self.put("a.rsp", "1234567890")
        self.assertEqual(
            self.trace(limits=replace(Limits(), total_bytes=25))["findings"][0]["code"], "RP006"
        )

    def test_depth_and_expanded_arguments_are_bounded(self):
        self.put("main.rsp", "@a.rsp @a.rsp")
        self.put("a.rsp", "a b")
        self.assertEqual(
            self.trace(limits=replace(Limits(), depth=1))["findings"][0]["code"], "RP006"
        )
        self.assertEqual(
            self.trace(limits=replace(Limits(), arguments=3))["findings"][0]["code"], "RP006"
        )

    def test_error_inside_include_has_include_chain(self):
        self.put("main.rsp", "@a.rsp")
        self.put("a.rsp", "'unfinished")
        problem = self.trace()["findings"][0]
        self.assertEqual(problem["origin"]["path"], "a.rsp")
        self.assertEqual(problem["via"][0]["path"], "main.rsp")

    def test_symlink_cannot_escape_root(self):
        with tempfile.TemporaryDirectory() as other:
            outside = Path(other) / "file.rsp"
            outside.write_text("secret", encoding="utf-8")
            try:
                (self.root / "link.rsp").symlink_to(outside)
            except OSError:
                self.skipTest("Symlink creation unavailable")
            self.put("main.rsp", "@link.rsp")
            result = self.trace()
            self.assertEqual(result["findings"][0]["code"], "RP003")
            self.assertNotIn("secret", json.dumps(result))

    def test_cli_workflow_and_terminal_safety(self):
        self.put("main.rsp", "safe \x1b[31mred")
        command = [sys.executable, "-m", "rsp_trace", "main.rsp", "--cwd", str(self.root)]
        result = subprocess.run(
            command + ["--dialect", "gcc13", "--format", "json"], capture_output=True, timeout=10
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(len(json.loads(result.stdout)["arguments"]), 2)
        self.assertNotIn(b"\x1b", result.stdout)
        self.assertEqual(subprocess.run(command, capture_output=True).returncode, 2)
        self.put("main.rsp", "@missing.rsp")
        self.assertEqual(
            subprocess.run(command + ["--dialect", "gcc13"], capture_output=True).returncode, 1
        )

    def test_invalid_base_directory_is_usage_error(self):
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "rsp_trace",
                "main.rsp",
                "--cwd",
                str(self.root / "missing"),
                "--dialect",
                "gcc13",
            ],
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 2)
        self.assertNotIn(b"Traceback", result.stderr)
