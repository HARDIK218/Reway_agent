"""Evaluate OWLv2 counting against human-labelled Roboflow test images.

Usage: python -I tools/eval_detector.py datasets/raw N_IMAGES
Per category: presence precision/recall and exact-count rate at several score thresholds. Images are sampled from each
dataset's TEST split, one copy per source photo. Only categories our taxonomy maps are scored; other objects in a photo are ignored.
"""
import collections, glob, json, os, random, re, sys, time
sys.path.insert(0, os.path.dirname(__file__)); sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from taxonomy import map_class
from reway_agent.detectors.owlv2 import OwlV2Detector, nms

root, n_total = sys.argv[1], int(sys.argv[2])
DATASETS = ["roboflow_e-waste-datasets-10k", "roboflow_electronic-waste-object-detection-system", "roboflow_object-detection-e-waste-zmpnp"]
sub = lambda s: re.sub(r"\.rf\.[0-9a-f]+(\.\w+)$", r"\1", s)
random.seed(0)
samples = []
for d in DATASETS:
    j = json.load(open(f"{root}/{d}/test/_annotations.coco.json")); cats = {c["id"]: c["name"] for c in j["categories"]}
    gt = collections.defaultdict(collections.Counter); seen = set(); imgs = []
    for a in j["annotations"]:
        c = map_class(cats[a["category_id"]])
        if c: gt[a["image_id"]][c] += 1
    for im in j["images"]:
        o = sub(im["file_name"])
        if im["id"] in gt and o not in seen: seen.add(o); imgs.append((f"{root}/{d}/test/{im['file_name']}", dict(gt[im["id"]])))
    random.shuffle(imgs); samples += imgs[: n_total // len(DATASETS)]

det = OwlV2Detector(threshold=0.05)
THRESH = [0.1, 0.2, 0.3, 0.4]
cache, t0 = [], time.time()
for i, (path, gt) in enumerate(samples):
    cache.append((gt, det.predict(open(path, "rb").read(), 0.05)))
    if i % 10 == 0: print(f"{i}/{len(samples)} {time.time()-t0:.0f}s", flush=True)

print(f"\nimages: {len(samples)}  | seconds/image: {(time.time()-t0)/len(samples):.1f}")
for th in THRESH:
    tp, fp, fn = collections.Counter(), collections.Counter(), collections.Counter(); exact = collections.Counter(); present = collections.Counter(); abserr = collections.Counter()
    for gt, pred in cache:
        counts = {}
        for c, (boxes, scores) in pred.items():
            idx = [k for k, s in enumerate(scores) if s >= th]
            counts[c] = len(nms([boxes[k] for k in idx], [scores[k] for k in idx])) if idx else 0
        for c in {*gt, *counts}:
            g, p = gt.get(c, 0), counts.get(c, 0)
            if g and p: tp[c] += 1
            elif p and not g: fp[c] += 1
            elif g and not p: fn[c] += 1
            if g: present[c] += 1; exact[c] += (g == p); abserr[c] += abs(g - p)
    print(f"\n== threshold {th}")
    print(f"{'category':15} {'imgs':>5} {'recall':>7} {'precis':>7} {'exact%':>7} {'MAE':>5}")
    for c in sorted(present, key=lambda k: -present[k]):
        r = tp[c] / present[c]; pr = tp[c] / (tp[c] + fp[c]) if tp[c] + fp[c] else 0
        print(f"{c:15} {present[c]:5} {r:7.2f} {pr:7.2f} {100*exact[c]/present[c]:6.0f}% {abserr[c]/present[c]:5.2f}")
