import argparse
import json
import os
import sys

from . import __version__
from .core import DIALECTS, trace_response


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Trace GCC @file arguments without running a compiler."
    )
    parser.add_argument("file", help="Response file path, resolved against --cwd")
    parser.add_argument(
        "--dialect",
        required=True,
        choices=DIALECTS,
        help="Explicit GCC quoting profile; never guessed from the host",
    )
    parser.add_argument(
        "--cwd", default=os.curdir, help="Compiler working directory (default: current)"
    )
    parser.add_argument("--root", help="Allowed response-file root (default: cwd)")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)
    try:
        report = trace_response(args.file, cwd=args.cwd, root=args.root, dialect=args.dialect)
    except (ValueError, OSError, RuntimeError) as exc:
        print("rsp-trace: " + ascii(str(exc)), file=sys.stderr)
        return 2
    if args.format == "json":
        print(json.dumps(report, ensure_ascii=True, indent=2))
    else:
        print(
            f"{report['dialect']}: complete={report['complete']}; "
            f"{len(report['arguments'])} argument(s), {len(report['files'])} file visit(s)"
        )
        for item in report["arguments"]:
            origin = item["origin"]
            print(
                f"[{item['index']}] {ascii(item['value'])} <- "
                f"{ascii(origin['path'])}:{origin['line']}:{origin['column']}"
            )
            if item["via"]:
                print(
                    "  via "
                    + " -> ".join(
                        f"{ascii(ref['path'])}:{ref['line']}:{ref['column']}" for ref in item["via"]
                    )
                )
        for item in report["findings"]:
            print(
                item["code"]
                + ": "
                + ascii(item["message"])
                + " at "
                + json.dumps(item["origin"], ensure_ascii=True)
            )
    return 0 if report["complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
