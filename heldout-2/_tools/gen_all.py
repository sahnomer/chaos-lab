"""Regenerate every heldout-2 fixture (standard library only): python3 heldout-2/_tools/gen_all.py"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
for script in ("gen_k8s_oom.py", "gen_k8s_pending.py", "gen_k8s_rollout.py", "gen_k8s_pull.py", "gen_k8s_edge.py",
               "gen_logs.py", "gen_cost.py", "gen_security.py", "gen_aws.py"):
    subprocess.run([sys.executable, os.path.join(HERE, script)], check=True, cwd=HERE, stdout=subprocess.DEVNULL)
    print("ok", script)
