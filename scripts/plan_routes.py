"""Generate a route readiness plan from the repository's inline YAML lists."""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
import check_env
import download_r


def routes():
    source = (check_env.SKILL_ROOT / "references/routing.yaml").read_text("utf8")
    blocks = re.split(r"(?m)^  - id: (?=R-)", source)[1:]
    seen = set()
    for chunk in blocks:
        route = {"id": chunk.splitlines()[0].strip()}
        for key in ("slot", "primary", "requires_assets", "requires_env", "modes"):
            m = re.search(r"(?m)^    " + key + r":[ ]*([^#\n]*)", chunk)
            val = m[1].strip() if m else ""
            if key in ("primary", "slot"):
                if not val:
                    raise ValueError(route)
                route[key] = val
            else:
                if not val and key == "requires_env" and route["primary"] == "null":
                    val = "[]"
                if not re.fullmatch(r"\[[\w., -]*\]", val):
                    raise ValueError((route, key, val))
                route[key] = [s.strip() for s in val[1:-1].split(",") if s.strip()]
        if route["slot"] in seen:
            raise ValueError("duplicate slot")
        seen.add(route["slot"])
        yield route
    if not seen:
        raise ValueError("no routes")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--mode", choices=["quick","full","defense"], default="full")
    ap.add_argument("--offline",action="store_true",help="缺 R 时不联网下载")
    args = ap.parse_args()
    assets = {a["id"] for a in check_env.resolve_paths()["assets"] if a["exists"]}
    env = args.out.with_suffix(".env.json")
    if env == args.out:
        ap.error("choose a different output name")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run([sys.executable, check_env.__file__, "--out", str(env)], capture_output=True)
    if proc.returncode not in (0,2) or not env.exists():
        raise RuntimeError(proc.stderr)
    info = json.loads(env.read_text("utf8"))
    packages = {r["name"][2:] for r in info["records"] if r["name"].startswith("包 ") and r["status"] == "OK"}
    plan = []
    for r in routes():
        if args.mode not in r["modes"]:
            continue
        needs = set(r["requires_env"])
        if "IA.image_dup_orb" in r["requires_assets"]:
            needs.add("cv2")
        missing = sorted((needs-packages) | (set(r["requires_assets"])-assets))
        state = "MISSING" if missing else "MANUAL" if r["primary"] == "null" else "CHECK_INPUT"
        plan.append(dict(id=r["id"], slot=r["slot"], primary=r["primary"], missing=missing, state=state))
    extra={"R-IMG-01":["scripts/blot_scan.py"],"R-NUM-01":["scripts/acquire_data.py","scripts/fetch_source_data.py","scripts/source_data_scan.py"],
           "R-NUM-02":["adapters/precision.R"],
           "R-NUM-05":["scripts/source_data_scan.py --magnitude-log"],
           "R-IMG-02":["adapters/spatial.py"],"R-NUM-03":["scripts/r_check.py statcheck"],
           "R-NUM-04":["scripts/rebuild.py","scripts/r_check.py design","scripts/r_check.py mixed","scripts/r_check.py meta"]}
    for row in plan:
        if row["id"] in extra:
            row["optional_workers"]=extra[row["id"]]
    runtime=download_r.ensure(args.out.parent/"r-downloads",offline=args.offline)
    download_r.announce(runtime)
    result = dict(mode=args.mode, blocking=info["blocking_fail"], routes=plan,r_runtime=runtime)
    args.out.write_text(json.dumps(result, indent=2), "utf8")
    print(len(plan), "routes. Global blocker:", info["blocking_fail"])
    return 2 if info["blocking_fail"] else 0


if __name__ == "__main__":
    sys.exit(main())
