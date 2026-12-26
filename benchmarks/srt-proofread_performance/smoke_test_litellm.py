#!/usr/bin/env python3
"""Phase 0: Smoke-test all 12 models and probe supported reasoning_effort levels via LiteLLM."""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))
from vd_rip_utils import srt_proofread

DEFAULT_MODELS = [
    "gpt-6-luna",
    "gpt-6.2-sol",
    "gpt-6.3-astra",
    "gemini-4-helium",
    "gemini-4-neon",
    "gemini-4-carbon",
    "claude-haiku-5-5",
    "claude-sonnet-5-5",
    "claude-opus-5-6",
    "muse-ember",
    "muse-spark",
    "muse-wonder",
]


def probe_model(model: str, api_base: str, api_key: str) -> dict:
    res = {"model": model, "basic": None, "efforts": {}}
    state: dict = {}
    usage: dict = {}
    try:
        out = srt_proofread.call_openai_compatible(
            api_base=api_base,
            api_key=api_key,
            model=model,
            system_prompt=srt_proofread.SYSTEM_PROMPT,
            user_prompt="[EDITABLE]\n[1] Zoinks, Scoob! Look at Belma!",
            temperature=0.0,
            timeout=60.0,
            compat_state=state,
            usage_out=usage,
        )
        res["basic"] = {"ok": True, "edits": len(out.get("edits", [])), "compat": state, "usage": usage}
    except Exception as exc:
        res["basic"] = {"ok": False, "error": str(exc)[:240], "compat": state}
        return res

    for eff in ("low", "medium", "high", "xhigh", "max"):
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}
        body = {
            "model": model,
            "messages": [{"role": "user", "content": "Reply with just: OK"}],
            "reasoning_effort": eff,
            "max_tokens": 512,
        }
        req = urllib.request.Request(
            f"{api_base.rstrip('/')}/chat/completions",
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=45) as r:
                d = json.loads(r.read().decode("utf-8"))
                u = d.get("usage") or {}
                rt = (u.get("completion_tokens_details") or {}).get("reasoning_tokens", 0)
                res["efforts"][eff] = f"OK(out={u.get('completion_tokens', 0)},reas={rt})"
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", errors="replace")[:160].replace("\n", " ")
            res["efforts"][eff] = f"ERR({e.code}: {msg})"
        except Exception as e:
            res["efforts"][eff] = f"ERR({str(e)[:120]})"
    return res


def main() -> int:
    p = argparse.ArgumentParser(description="Smoke-test LiteLLM models and reasoning_effort support.")
    p.add_argument("--api-base", default="http://127.0.0.1:4000/v1")
    p.add_argument("--env-file", default="~/.config/litellm/.env")
    p.add_argument("--api-key-env", default="LITELLM_MASTER_KEY")
    p.add_argument("--models", nargs="+", default=DEFAULT_MODELS)
    args = p.parse_args()

    env_path = Path(args.env_file).expanduser()
    env = srt_proofread.parse_dotenv(env_path) if env_path.is_file() else {}
    api_key = os.environ.get(args.api_key_env) or env.get(args.api_key_env)
    if not api_key:
        raise SystemExit(f"Missing {args.api_key_env} in environment or {env_path}")

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        results = list(ex.map(lambda m: probe_model(m, args.api_base, api_key), args.models))

    failed = 0
    for r in results:
        print(f"\n=== {r['model']} ===")
        print("  basic  :", r["basic"])
        if not (r["basic"] or {}).get("ok"):
            failed += 1
        for k, v in r["efforts"].items():
            print(f"  {k:6s} : {v}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
