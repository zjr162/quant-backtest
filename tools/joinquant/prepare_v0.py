"""Build one pasteable JoinQuant strategy from the user's V0 and its observer."""
import argparse
import ast
import hashlib
from pathlib import Path
import re


def build(source_path: Path) -> str:
    original = source_path.read_bytes()
    source = original.decode("utf-8-sig").replace("\r\n", "\n")
    tree = ast.parse(source)
    functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
    required = {"initialize", "after_code_changed", "iTrader", "iUpdate", "iReport"}
    if not required.issubset(functions):
        raise ValueError("Expected the 0-1 JoinQuant V0 callbacks")

    # Keep the original order calls, arguments, loop order and return values.
    lines = source.splitlines(keepends=True)
    for node in ast.walk(functions["iTrader"]):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
            continue
        name = node.func.id
        if name in {"order_target", "order_target_value"}:
            idx = node.lineno - 1
            lines[idx], count = re.subn(
                rf"^(\s*){name}\(", rf"\1ref_submit(context, '{name}', {name}, ", lines[idx]
            )
            if count != 1:
                raise ValueError(f"Unsupported V0 order expression on line {idx + 1}")
    source = "".join(lines)
    anchor = "    g.choice = df.index.tolist()\n"
    if source.count(anchor) != 1:
        raise ValueError("Cannot identify the V0 universe selection")
    source = source.replace(anchor, anchor + "    ref_save_universe(all_stock.index, stocks)\n")
    observer = Path(__file__).with_name("v0_capture.py").read_text(encoding="utf-8")
    digest = hashlib.sha256(original).hexdigest()
    script = source + f"\n\nREF_SOURCE_SHA256 = '{digest}'\n" + observer
    compile(script, "jq_v0_reference.py", "exec")
    return script


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    inputs = {args.source.resolve(), Path(__file__).resolve(), Path(__file__).with_name("v0_capture.py").resolve()}
    if args.output.resolve() in inputs:
        parser.error("Choose an output path separate from the source files")
    script = build(args.source)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(script, encoding="utf-8", newline="\n")
    print(args.output.resolve())
