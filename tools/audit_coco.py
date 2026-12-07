"""Audit downloaded Roboflow COCO exports: counts per split/class, augmentation inflation, cross-set duplicates.

Usage: python -I tools/audit_coco.py datasets/raw
Writes datasets/audit_classes.json (class -> count per dataset) for building the taxonomy mapping.
"""
import collections
import glob
import json
import os
import re
import sys

from PIL import Image

root = sys.argv[1]
report, hashes = {}, collections.defaultdict(list)


def dhash(path: str) -> int:
    im = Image.open(path).convert("L").resize((9, 8))
    px = list(im.getdata())
    bits = 0
    for r in range(8):
        for c in range(8):
            bits = (bits << 1) | (px[r * 9 + c] > px[r * 9 + c + 1])
    return bits


for d in sorted(glob.glob(os.path.join(root, "roboflow_*"))):
    name = os.path.basename(d)
    info = {"splits": {}, "classes": collections.Counter()}
    for split in ("train", "valid", "test"):
        f = os.path.join(d, split, "_annotations.coco.json")
        if not os.path.exists(f):
            continue
        j = json.load(open(f))
        cats = {c["id"]: c["name"] for c in j["categories"]}
        cnt = collections.Counter(cats[a["category_id"]] for a in j["annotations"])
        # Roboflow augmentation copies are named <orig>.rf.<hash>.jpg -> count distinct originals
        originals = {re.sub(r"\.rf\.[0-9a-f]+(\.\w+)$", r"\1", im["file_name"]) for im in j["images"]}
        info["splits"][split] = {"images": len(j["images"]), "distinct_source_images": len(originals), "annotations": len(j["annotations"])}
        info["classes"].update(cnt)
        for im in j["images"]:
            p = os.path.join(d, split, im["file_name"])
            if os.path.exists(p) and (split == "train" and ".rf." in im["file_name"] and False) is False:
                try:
                    hashes[dhash(p)].append((name, split))
                except Exception:
                    pass
    report[name] = info

for name, info in report.items():
    print(f"\n== {name}")
    for s, v in info["splits"].items():
        print(f"  {s}: {v}")
    print("  classes:", len(info["classes"]), "| top:", info["classes"].most_common(12))

dups = [v for v in hashes.values() if len({n for n, _ in v}) > 1]
leaks = [v for v in hashes.values() if len({s for _, s in v}) > 1 and "train" in {s for _, s in v}]
print(f"\ncross-dataset duplicate groups: {len(dups)}  | train/valid-or-test overlap groups (any dataset): {len(leaks)}")
json.dump({n: dict(i["classes"]) for n, i in report.items()}, open(os.path.join(os.path.dirname(root.rstrip('/')), "audit_classes.json"), "w"), indent=1)
