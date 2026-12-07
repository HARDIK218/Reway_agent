"""Draft mapping of source class names -> Reway's 14 categories, with de-augmented annotation counts."""
import collections, glob, json, os, re, sys
root = sys.argv[1]
RULES = [  # first match wins; patterns are case-insensitive on the class name
    ("smartphone", r"smart ?phone|^phone$|mobile|cell ?phone|iphone"),
    ("tablet", r"tablet|ipad"),
    ("laptop", r"laptop|notebook"),
    ("desktop_pc", r"^pc$|system unit|desktop|computer-?case|cpu|tower"),
    ("server", r"server|rack"),
    ("monitor_crt", r"crt"),
    ("monitor_lcd", r"flat-?panel-?monitor|^monitor$|lcd|computer-?monitor|display"),
    ("tv_flat", r"^tv$|television|flat-?panel-?tv"),
    ("printer", r"printer|scanner|copier"),
    ("network_gear", r"router|modem|switch|network|wifi|hub"),
    ("ups_lead_acid", r"ups|lead.?acid|uninterrupt"),
    ("keyboard_mouse", r"keyboard|mouse"),
    ("loose_pcb", r"pcb|motherboard|circuit|board"),
    ("li_ion_battery", r"batter|power ?bank|cell"),
]
sub = lambda s: re.sub(r"\.rf\.[0-9a-f]+(\.\w+)$", r"\1", s)
total = collections.defaultdict(collections.Counter); unmapped = collections.Counter(); per_ds = {}
for d in sorted(glob.glob(os.path.join(root, "roboflow_*"))):
    n = os.path.basename(d); per_ds[n] = collections.Counter()
    for split in ("train", "valid", "test"):
        f = os.path.join(d, split, "_annotations.coco.json")
        if not os.path.exists(f): continue
        j = json.load(open(f)); cats = {c["id"]: c["name"] for c in j["categories"]}
        keep, seen = set(), set()
        for im in j["images"]:                      # keep one copy of each augmented original
            o = sub(im["file_name"])
            if o not in seen: seen.add(o); keep.add(im["id"])
        for a in j["annotations"]:
            if a["image_id"] not in keep: continue
            name = cats[a["category_id"]]
            tgt = next((c for c, p in RULES if re.search(p, name, re.I)), None)
            if tgt: total[tgt][n] += 1; per_ds[n][tgt] += 1
            else: unmapped[(n, name)] += 1
print(f"{'category':16} {'total':>6}  per-dataset")
for c, _ in RULES:
    print(f"{c:16} {sum(total[c].values()):6}  {dict(total[c])}")
print("\nTop unmapped classes (not in our 14):")
for (n, name), k in unmapped.most_common(30): print(f"  {k:5} {name}  [{n[9:30]}]")
