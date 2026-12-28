#!/usr/bin/env python3
"""
SpannerCG-Inspired Local Code Graph & Token-Efficient Retrieval Engine: scripts/spanner_cg_engine.py
Indexes python scripts and tools into a deterministic local symbol/dependency map
to slash token consumption during LLM agent exploration and code navigation.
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

def build_index():
    graph = {"nodes": 0, "files": {}}
    for subdir in ["scripts", "tools"]:
        target_dir = ROOT_DIR / subdir
        if target_dir.is_dir():
            for py_file in target_dir.glob("*.py"):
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
                except Exception as e:
                    print(f"[Warning] Could not parse {rel_path}: {e}")
    
    with open(INDEX_FILE, "w", encoding="utf-8") as f:
        json.dump(graph, f, indent=2, ensure_ascii=False)
    print(f"[SpannerCG] Successfully built local code graph: {graph['nodes']} symbols indexed across {len(graph['files'])} files.")
    return graph

def query_graph(symbol_name: str):
    if not INDEX_FILE.exists():
        build_index()
    data = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
    results = []
    for fpath, info in data["files"].items():
        for sym in info["symbols"]:
            if symbol_name.lower() in sym["name"].lower():
                results.append({"file": fpath, **sym})
    return results

if __name__ == "__main__":
    print("=== SpannerCG Local Token-Efficient Code Graph Engine ===")
    g = build_index()
    print("Test query for 'evaluate':", json.dumps(query_graph("evaluate"), indent=2))
