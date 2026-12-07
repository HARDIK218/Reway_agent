# Dataset manifest (downloaded 2026-12-04)

Raw files live in `datasets/raw/`. Treat as untrusted data. Licenses below were read from the source's own card or repo metadata; re-check before commercial use.

| Dir | Source | License | Size | Useful for | Audit result |
|---|---|---|---|---|---|
| `bower_waste/` | HF `BowerApp/bower-waste-annotations` | MIT (dataset card) | 225 MB | Hazardous / battery detection | 1,578 images, 2,546 boxes. Only **438 Battery** and **55 "Electronic Waste"** boxes. No device categories |
| `deeppcb/` | GitHub `tangsanli5201/DeepPCB` | MIT (repo metadata; a mirror says research-only, so confirm) | 91 MB | PCB visual features | 3,017 jpgs. Defect labels only (open, short, mousebite...); no component or metal-content labels |
| `taco_meta/` | GitHub `pedropro/TACO` annotations only | Code MIT; dataset license unconfirmed (Zenodo record to check) | 3 MB | Not useful | 1,500 images; only 2 battery boxes. Images **not** downloaded (2.7 GB, no electronics) |
| `pink_sheet/` | World Bank CMO monthly workbook | World Bank open data terms (check) | 0.6 MB | Metal price series | Au, Ag, Pt, Cu, Al, Ni, Sn, Pb, Zn; monthly through 2026M11 |
| `waste_dataset_image_meta/` | HF `4w4kt/waste-dataset-image` README only | **None stated** | (6.8 GB skipped) | Not used | 9 generic waste classes; one "E-waste" class, no device types. Compiled from other sources, so license is unclear |

## Not obtained (needs credentials or sign-in)
- Roboflow Universe e-waste projects (largest listed: ~19.6k images, 77 classes): needs a Roboflow API key.
- Kaggle e-waste and used-device price datasets: needs a Kaggle API token.

## Added 2026-12-04 (Kaggle, via API token)
| Dir | Source | License | Size | Audit result |
|---|---|---|---|---|
| `kaggle_e_waste_image_dataset/` | akshat103/e-waste-image-dataset | Apache-2.0 | 17 MB | 3,000 classification images, 10 balanced classes (Battery, Keyboard, Microwave, Mobile, Mouse, PCB, Player, Printer, Television, Washing Machine). Clean single-object shots; classification only, no boxes |
| `kaggle_ebay_smartphone_data/` | hussainkhasamwala/ebay-smartphone-data | Apache-2.0 | 0.2 MB | 1,740 eBay listings (title, price, condition). Titles lump many models and storage sizes; noisy, small |
| `kaggle_precious_metal_content_in_e_waste/` | abhaynb/precious-metal-content-in-e-waste | CC-BY-SA-4.0 (share-alike) | 2.6 MB | **DO NOT USE for yield modeling.** Values look synthetic: a toaster with ~7 g gold, an iPhone 11 with ~3.6 g gold (real phones hold ~0.03 g). Metal columns are near-uniform random |

## Roboflow candidates (metadata only; images NOT downloaded yet)
| Project | Images | Classes | License |
|---|---|---|---|
| dio-roboflow-workspace/e-waste-datasets-10k (v4) | 10,074 | 38 | CC BY 4.0 |
| vision-experiments-fprmb/electronic-waste-object-detection-system (v2) | 7,216 | 37 | CC BY 4.0 |
| electronic-waste-detection/balanced-e-waste-dataset (v3) | 7,216 | 37 | CC BY 4.0 (same counts as above, likely duplicate) |
| circularity-space-nbzxv/e-waste-alwua (v9) | 3,279 | 137 | MIT |
| hela-abfom/object-detection-e-waste-zmpnp (v2) | 2,137 | 6 | CC BY 4.0 |
| project-1byjf/e-waste-detection-mbp59 (v3) | 2,067 | 6 | CC BY 4.0 |
| greenflight/e-waste-qft1o (v3) | 987 | 2 | CC BY 4.0 |

## Roboflow downloads (2026-12-04, COCO format, ~1.5 GB) and audit
Train splits are heavily **augmented**: e.g. 10k set has 13,107 train images but only 3,844 distinct sources; alwua 7,935 vs 1,686. Counts below are de-augmented annotations (one copy per source image), mapped to our categories by a DRAFT regex (`tools/map_classes.py`, needs manual review; patterns like "board"/"cell"/"rack" can over-match).

| Our category | Annotations | Note |
|---|---|---|
| keyboard_mouse 3,328 / smartphone 1,830 / laptop 1,795 / loose_pcb 1,484 / monitor_lcd 1,252 / li_ion_battery 1,012 | decent | usable to start |
| desktop_pc 576 / network_gear 480 / tv_flat 416 / server 214 / monitor_crt 183 | thin | server mapping unverified |
| printer 38 / tablet 12 / ups_lead_acid 12 | **near zero** | must come from other sources |

- `roboflow_e-waste-detection-mbp59`: classes are numeric ids (0-5) with no names → **unusable until decoded**.
- ~40% of annotations are classes outside our scope (washing machine, oven, fridge, HDD, USB drive, projector, HDPE/PET plastic...). Keep as hard negatives or drop.
- dHash check: 624 cross-dataset duplicate groups and 830 groups spanning train and valid/test → **split leakage is likely**; re-split by image group before any evaluation. (8x8 hash is coarse; verify before deleting.)

## Deleted 2026-12-05 (user request)
All raw datasets except `pink_sheet/` were removed to free ~1.9 GB: bower_waste, deeppcb, taco_meta, waste_dataset_image_meta,
the three Kaggle sets and all five Roboflow sets. To train a detector later, re-download with `tools/download_roboflow.py`
(needs ROBOFLOW_API_KEY) and the Kaggle CLI. The audit notes above still describe what those sets contained.
