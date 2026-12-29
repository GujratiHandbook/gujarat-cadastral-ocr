#!/usr/bin/env python3
"""
SpannerCG-Inspired Local Code Graph & Token-Efficient Retrieval Engine: scripts/spanner_cg_engine.py
Active, real-time code graph indexer and query tool integrated directly into the ujalvav-savani-lab workspace.
"""

import os
import json
import ast
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
INDEX_FILE = ROOT_DIR / "spanner_cg_index.json"

class CodeGraphIndexer(ast.NodeVisitor):
    def __init__(self, filepath: str):
        self.filepath = filepath
        self.symbols = []
        self.imports = []

    def visit_FunctionDef(self, node):
        self.symbols.append({
            "type": "function",
            "name": node.name,
            "lineno": node.lineno,
            "args": [arg.arg for arg in node.args.args]
        })
        self.generic_visit(node)

    def visit_ClassDef(self, node):
        self.symbols.append({
            "type": "class",
            "name": node.name,
            "lineno": node.lineno
        })
        self.generic_visit(node)

    def visit_Import(self, node):
        for alias in node.names:
            self.imports.append(alias.name)
        self.generic_visit(node)

    def visit_ImportFrom(self, node):
        if node.module:
            self.imports.append(node.module)
        self.generic_visit(node)

def _current_py_files() -> list[Path]:
    files = []
    for subdir in ["scripts", "tools"]:
        target_dir = ROOT_DIR / subdir
        if target_dir.is_dir():
            files.extend(sorted(target_dir.glob("*.py")))
    return files

def _is_index_stale(py_files: list[Path]) -> bool:
    if not INDEX_FILE.exists():
        return True
    try:
        cached = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
        cached_paths = set(cached.get("files", {}).keys())
        current_paths = {str(p.relative_to(ROOT_DIR)) for p in py_files}
        if cached_paths != current_paths:
            return True
        index_mtime = INDEX_FILE.stat().st_mtime
        return any(p.stat().st_mtime > index_mtime for p in py_files)
    except Exception:
        return True

def build_index(force: bool = False) -> dict:
    py_files = _current_py_files()
    if not force and not _is_index_stale(py_files):
        return json.loads(INDEX_FILE.read_text(encoding="utf-8"))

    graph = {"nodes": 0, "files": {}}
    for py_file in py_files:
        rel_path = str(py_file.relative_to(ROOT_DIR))
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
            indexer = CodeGraphIndexer(rel_path)
            indexer.visit(tree)
            graph["files"][rel_path] = {
                "symbols": indexer.symbols,
                "imports": list(set(indexer.imports))
            }
            graph["nodes"] += len(indexer.symbols)
        except Exception:
            pass
    
    with open(INDEX_FILE, "w", encoding="utf-8") as f:
        json.dump(graph, f, indent=2, ensure_ascii=False)
    return graph

def query_graph(symbol_name: str) -> list:
    data = build_index()
    results = []
    for fpath, info in data.get("files", {}).items():
        for sym in info["symbols"]:
            if symbol_name.lower() in sym["name"].lower() or symbol_name.lower() in fpath.lower():
                results.append({"file": fpath, **sym})
    return results

def get_active_graph_summary() -> dict:
    data = build_index()
    return {
        "active_mode": "Real-Time Active AST Code Graph",
        "total_files_indexed": len(data.get("files", {})),
        "total_symbols_mapped": data.get("nodes", 0),
        "index_path": str(INDEX_FILE)
    }

if __name__ == "__main__":
    print("=== SpannerCG Real-Time Active Code Graph Engine ===")
    summary = get_active_graph_summary()
    print(json.dumps(summary, indent=2))
