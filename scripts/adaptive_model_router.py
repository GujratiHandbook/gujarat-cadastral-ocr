"""Adaptive model router for ujalvav-savani-lab orchestration.

Routes tasks to the most stable available model based on:
- Task type (code, debug, vision, analysis, planning)
- Model health (cooldown on 429/503/timeout, success rate)
- Historical performance (latency, success count)

Health state is persisted in benchmarks/model_health.json.
"""
import json
import time
from pathlib import Path
from datetime import datetime, timedelta

LAB = Path(__file__).resolve().parent.parent
HEALTH_FILE = LAB / "benchmarks" / "model_health.json"

# --- Model catalog (name, provider, capabilities, base latency ms) ---
MODELS = {
    "qwen4-35b-a3b": {
        "provider": "nvidia",
        "capabilities": ["code", "debug", "analysis", "planning", "long-context"],
        "base_latency_ms": 2600,
        "context_window": 1_000_000,
    },
    "gemini-3.5-flash-lite": {
        "provider": "google",
        "capabilities": ["code", "fast-edits", "shell", "lookup"],
        "base_latency_ms": 2000,
        "context_window": 1_000_000,
    },
    "gemini-3.5-flash": {
        "provider": "google",
        "capabilities": ["code", "debug", "analysis"],
        "base_latency_ms": 3000,
        "context_window": 1_000_000,
    },
    "deepseek-v4.1-flash": {
        "provider": "deepseek",
        "capabilities": ["code", "debug", "analysis"],
        "base_latency_ms": 4000,
        "context_window": 128_000,
    },
    "nemotron-3.5-super-vl-120b-a12b": {
        "provider": "nvidia",
        "capabilities": ["vision", "ocr", "image"],
        "base_latency_ms": 2600,
        "context_window": 128_000,
    },
}

# --- Task type to capability mapping ---
TASK_CAPABILITY_MAP = {
    "code": "code",
    "debug": "debug",
    "vision": "vision",
    "ocr": "ocr",
    "analysis": "analysis",
    "planning": "planning",
    "fast-edit": "fast-edits",
    "shell": "shell",
    "lookup": "lookup",
    "long-context": "long-context",
}

# --- Cooldown rules ---
COOLDOWN_SECONDS = {
    429: 300,   # 5 min for quota
    503: 600,   # 10 min for service unavailable
    401: 1800,  # 30 min for auth
    403: 1800,
    "timeout": 120,  # 2 min for timeout
    "error": 60,     # 1 min for generic error
}


def load_health():
    """Load model health state from disk."""
    if HEALTH_FILE.exists():
        return json.loads(HEALTH_FILE.read_text(encoding="utf-8"))
    return {"models": {}, "last_updated": None}


def save_health(health):
    """Save model health state to disk."""
    HEALTH_FILE.parent.mkdir(parents=True, exist_ok=True)
    health["last_updated"] = datetime.now().isoformat()
    HEALTH_FILE.write_text(json.dumps(health, indent=2), encoding="utf-8")


def get_model_state(health, model_name):
    """Get or initialize model state."""
    if model_name not in health["models"]:
        health["models"][model_name] = {
            "success_count": 0,
            "fail_count": 0,
            "cooldown_until": None,
            "last_success": None,
            "last_failure": None,
            "avg_latency_ms": None,
            "total_tokens": 0,
        }
    return health["models"][model_name]


def is_available(model_name, health):
    """Check if model is available (not in cooldown)."""
    state = get_model_state(health, model_name)
    if state["cooldown_until"]:
        cooldown_end = datetime.fromisoformat(state["cooldown_until"])
        if datetime.now() < cooldown_end:
            return False
        else:
            state["cooldown_until"] = None  # cooldown expired
    return True


def record_success(model_name, latency_ms=None, tokens=0):
    """Record a successful call."""
    health = load_health()
    state = get_model_state(health, model_name)
    state["success_count"] += 1
    state["last_success"] = datetime.now().isoformat()
    if latency_ms:
        if state["avg_latency_ms"] is None:
            state["avg_latency_ms"] = latency_ms
        else:
            state["avg_latency_ms"] = (state["avg_latency_ms"] + latency_ms) / 2
    state["total_tokens"] += tokens
    save_health(health)


def record_failure(model_name, error_code=None, error_msg=None):
    """Record a failed call and set cooldown."""
    health = load_health()
    state = get_model_state(health, model_name)
    state["fail_count"] += 1
    state["last_failure"] = datetime.now().isoformat()
    
    # Determine cooldown duration
    cooldown_sec = COOLDOWN_SECONDS.get("error", 60)
    if error_code:
        cooldown_sec = COOLDOWN_SECONDS.get(error_code, 60)
    elif error_msg and "timeout" in error_msg.lower():
        cooldown_sec = COOLDOWN_SECONDS["timeout"]
    
    state["cooldown_until"] = (datetime.now() + timedelta(seconds=cooldown_sec)).isoformat()
    save_health(health)


def select_model(task_type, preferred=None):
    """Select the best available model for a task type.
    
    Args:
        task_type: One of "code", "debug", "vision", "ocr", "analysis", "planning", "fast-edit", "shell", "lookup", "long-context"
        preferred: Optional list of preferred model names (tried first)
    
    Returns:
        Model name or None if no model available
    """
    health = load_health()
    capability = TASK_CAPABILITY_MAP.get(task_type, task_type)
    
    # Build candidate list
    candidates = []
    for model_name, meta in MODELS.items():
        if capability in meta["capabilities"]:
            candidates.append(model_name)
    
    # Sort by preference first
    if preferred:
        candidates.sort(key=lambda m: preferred.index(m) if m in preferred else 999)
    
    # Filter available models
    available = [m for m in candidates if is_available(m, health)]
    
    if not available:
        return None
    
    # Sort by health score: success rate, then latency
    def health_score(model_name):
        state = get_model_state(health, model_name)
        total = state["success_count"] + state["fail_count"]
        success_rate = state["success_count"] / total if total > 0 else 0.5
        latency = state["avg_latency_ms"] or MODELS[model_name]["base_latency_ms"]
        # Higher score is better: success rate minus normalized latency
        return success_rate - (latency / 10000)
    
    available.sort(key=health_score, reverse=True)
    return available[0]


def get_fallback_chain(task_type, exclude=None):
    """Get a fallback chain of models for a task type.
    
    Args:
        task_type: Task type string
        exclude: List of model names to exclude
    
    Returns:
        List of model names in preference order
    """
    health = load_health()
    capability = TASK_CAPABILITY_MAP.get(task_type, task_type)
    
    candidates = []
    for model_name, meta in MODELS.items():
        if capability in meta["capabilities"]:
            if exclude and model_name in exclude:
                continue
            candidates.append(model_name)
    
    # Sort by health score
    def health_score(model_name):
        state = get_model_state(health, model_name)
        total = state["success_count"] + state["fail_count"]
        success_rate = state["success_count"] / total if total > 0 else 0.5
        latency = state["avg_latency_ms"] or MODELS[model_name]["base_latency_ms"]
        return success_rate - (latency / 10000)
    
    candidates.sort(key=health_score, reverse=True)
    return candidates


def get_health_report():
    """Generate a health report for all models."""
    health = load_health()
    report = []
    for model_name in MODELS:
        state = get_model_state(health, model_name)
        total = state["success_count"] + state["fail_count"]
        success_rate = state["success_count"] / total if total > 0 else 0
        available = is_available(model_name, health)
        report.append({
            "model": model_name,
            "available": available,
            "success_rate": f"{success_rate:.1%}",
            "success_count": state["success_count"],
            "fail_count": state["fail_count"],
            "avg_latency_ms": state["avg_latency_ms"],
            "cooldown_until": state["cooldown_until"],
        })
    return report


if __name__ == "__main__":
    # Demo
    print("=== Model Health Report ===")
    for r in get_health_report():
        print(f"{r['model']}: {r['available']} | success {r['success_rate']} | latency {r['avg_latency_ms']}")
    
    print("\n=== Model Selection ===")
    for task in ["code", "debug", "vision", "analysis", "planning"]:
        selected = select_model(task)
        print(f"{task}: {selected}")
    
    print("\n=== Fallback Chain (code) ===")
    chain = get_fallback_chain("code")
    print(chain)
