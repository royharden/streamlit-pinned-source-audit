"""Pinned syntax inspection only. Never imports or executes Streamlit source."""
import ast
import hashlib
import json
import os
from pathlib import Path
import stat
import sys

SNAPSHOT = "b4203e7950fcfbe321c9ccdcce519ab382ae56ce"
CONFIG = "lib/streamlit/config.py"
APP = "lib/streamlit/testing/v1/app_test.py"
HASHES = {
    CONFIG: "e9fb9e1e5894936f0f1a2bb47b90a742aead121e119a07f702d39be6ffdc22bf",
    APP: "6e826a0935702e56c8b30ad90e9ecfa62d95b660cd14ec1eb56bb0daff999689",
}
SOURCE_ROOT = Path(__file__).absolute().parent.parent.parent / "upstream" / "streamlit"


class AuditError(ValueError):
    """Carries a stable invariant name, never source text or host paths."""


def same(node, expression):
    return isinstance(node, ast.AST) and ast.dump(node) == ast.dump(ast.parse(expression, mode="eval").body)


def one(nodes, invariant):
    if len(nodes) != 1:
        raise AuditError(invariant)
    return nodes[0]


def local_nodes(node):
    """Walk one lexical scope; nested definitions cannot satisfy its contract."""
    yield node
    for child in ast.iter_child_nodes(node):
        if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            yield from local_nodes(child)


def analyze(sources):
    """Pure text/AST analyzer. Synthetic test inputs are NOT pinned evidence."""
    if set(sources) != set(HASHES):
        raise AuditError("source_set")
    trees = {}
    for file in HASHES:
        try:
            trees[file] = ast.parse(sources[file], filename=file)
        except (SyntaxError, ValueError, TypeError, RecursionError):
            raise AuditError("parse") from None
    options = [n for n in ast.walk(trees[CONFIG]) if isinstance(n, ast.Call)
               and isinstance(n.func, ast.Name) and n.func.id == "_create_option"
               and n.args and same(n.args[0], repr("browser.gatherUsageStats"))]
    option = one(options, "usage_stats_option")
    defaults = [k.value for k in option.keywords if k.arg == "default_val"]
    if len(defaults) != 1 or not same(defaults[0], "True"):
        raise AuditError("usage_stats_default")
    module = trees[APP]
    # Count every module-scope assignment to TMP_DIR, including changed values.
    tmp = [n for n in local_nodes(module) if isinstance(n, (ast.Assign, ast.AnnAssign))
           and any(isinstance(t, ast.Name) and t.id == "TMP_DIR"
                   for t in (n.targets if isinstance(n, ast.Assign) else [n.target]))]
    temp = one(tmp, "temporary_directory")
    if not (temp in module.body and isinstance(temp, ast.Assign)
            and len(temp.targets) == 1 and same(temp.value, "tempfile.TemporaryDirectory()")):
        raise AuditError("temporary_directory")
    cls = one([n for n in module.body if isinstance(n, ast.ClassDef) and n.name == "AppTest"], "app_test_class")
    methods = {}
    for name in ("from_string", "_from_string"):
        methods[name] = one([n for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                             and n.name == name], name + "_method")
        if not isinstance(methods[name], ast.FunctionDef):
            raise AuditError(name + "_method")
    delegations = [n for n in local_nodes(methods["from_string"]) if isinstance(n, ast.Return)]
    delegation = one(delegations, "from_string_delegation")
    if not same(delegation.value, "cls._from_string(script, default_timeout=default_timeout)"):
        raise AuditError("from_string_delegation")
    body = methods["_from_string"].body
    scope = list(local_nodes(methods["_from_string"]))
    paths = [n for n in scope if isinstance(n, (ast.Assign, ast.AnnAssign, ast.AugAssign))
             and any(isinstance(t, ast.Name) and t.id == "path"
                     for t in (n.targets if isinstance(n, ast.Assign) else [n.target]))]
    path = one(paths, "temporary_path")
    if not (path in body and isinstance(path, ast.Assign) and len(path.targets) == 1
            and same(path.value, "Path(TMP_DIR.name, script_name)")):
        raise AuditError("temporary_path")
    writes = [n for n in scope if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
              and same(n.func.value, "path") and n.func.attr == "write_text"]
    write = one(writes, "temporary_write")
    if not (any(isinstance(n, ast.Expr) and n.value is write for n in body)
            and same(write, 'path.write_text(aligned_script, encoding="utf-8")')):
        raise AuditError("temporary_write")
    if path.lineno >= write.lineno:
        raise AuditError("temporary_write_order")
    evidence = {name: {"file": file, "line": node.lineno} for name, file, node in (
        ("usage_stats_default", CONFIG, option), ("temporary_directory", APP, temp),
        ("from_string_delegation", APP, delegation), ("temporary_path", APP, path),
        ("temporary_write", APP, write))}
    return {"snapshot": SNAPSHOT, "usage_stats_default": True,
            "app_test_temp_write": True, "status": "pass"}, {"evidence": evidence}


def reject_links(path):
    # lstat each explicit ancestor, without listing or traversing directories.
    for component in reversed((path, *path.parents)):
        info = component.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
            raise AuditError("source_link")


def read_pinned(root=SOURCE_ROOT):
    """Reads only the two fixed names; validates all hashes before AST parsing."""
    sources = {}
    for relative, expected in HASHES.items():
        path = root / relative
        reject_links(path)
        with path.open("rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise AuditError("source_type")
            data = handle.read()
        if hashlib.sha256(data).hexdigest() != expected:
            raise AuditError("source_hash")
        try:
            sources[relative] = data.decode("utf-8")
        except UnicodeError:
            raise AuditError("source_encoding") from None
    return sources


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    try:
        # Operator separately verifies Git; this is an explicit preflight receipt,
        # not a claim that the analyzer invokes Git or authenticates that receipt.
        if args != ["--verified-commit", SNAPSHOT]:
            raise AuditError("git_preflight_required")
        result, diagnostic = analyze(read_pinned())
    except (AuditError, OSError) as error:
        result = {"status": "error"}
        diagnostic = {"error": str(error) if isinstance(error, AuditError) else "source_io"}
    print(json.dumps(result, separators=(",", ":")))
    print(json.dumps(diagnostic, sort_keys=True, separators=(",", ":")), file=sys.stderr)
    return 0 if result["status"] == "pass" else 2


if __name__ == "__main__":
    raise SystemExit(main())
