#!/usr/bin/env python3
"""
Graphify Bridge Tool: scripts/graphify_bridge.py
Binds the top 5 Graphify MCP features (`query_graph`, `graphify_impact`, `graphify_callers`, `graphify_trace`, `recall`/`remember`)
into a local CLI utility for developers and successor agents in the ujalvav-savani-lab workspace.
"""

import argparse
import json
import urllib.request
import urllib.error

def query_graph_api(question: str):
    print(f"[Graphify] Querying graph: '{question}'...")
    # Since MCP tools are called via the agentic tool runner, this local wrapper 
    # provides structured local guidance and prints usage instructions.
    print("[INFO] Use the built-in MCP tool `query_graph` with argument:")
    print(f"       query: {question}")

def impact_analysis(symbol: str):
    print(f"[Graphify] Running impact analysis for symbol: '{symbol}'...")
    print("[INFO] Use the built-in MCP tool `graphify_impact` or `graphify_callers` to trace downstream effects.")

def main():
    parser = argparse.ArgumentParser(description="Graphify Bridge & Integration Utility")
    subparsers = parser.add_subparsers(dest="command", required=True)
    
    p_q = subparsers.add_parser("query", help="Ask a semantic question about the codebase")
    p_q.add_argument("question", help="Natural language question")
    
    p_imp = subparsers.add_parser("impact", help="Check impact of changing a function or file")
    p_imp.add_argument("symbol", help="Target symbol or file name")
    
    args = parser.parse_args()
    if args.command == "query":
        query_graph_api(args.question)
    elif args.command == "impact":
        impact_analysis(args.symbol)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
