"""Download Roboflow projects in COCO format into datasets/raw/roboflow_<name>/. Key comes from ROBOFLOW_API_KEY."""
import os, sys
from roboflow import Roboflow

PROJECTS = [  # (workspace, project, version)
    ("dio-roboflow-workspace", "e-waste-datasets-10k", 4),
    ("vision-experiments-fprmb", "electronic-waste-object-detection-system", 2),
    ("circularity-space-nbzxv", "e-waste-alwua", 9),
    ("hela-abfom", "object-detection-e-waste-zmpnp", 2),
    ("project-1byjf", "e-waste-detection-mbp59", 3),
]
root = sys.argv[1]
rf = Roboflow(api_key=os.environ["ROBOFLOW_API_KEY"])
for ws, proj, ver in PROJECTS:
    dest = os.path.join(root, f"roboflow_{proj}")
    if os.path.isdir(dest) and os.listdir(dest):
        print("skip (exists):", proj, flush=True); continue
    os.makedirs(dest, exist_ok=True)
    try:
        rf.workspace(ws).project(proj).version(ver).download("coco", location=dest, overwrite=True)
        print("OK:", proj, flush=True)
    except Exception as e:
        print("FAILED:", proj, type(e).__name__, str(e)[:200], flush=True)
