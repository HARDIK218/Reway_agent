"""Shared mapping of source class names -> Reway categories (draft regexes; review before relying on it)."""
import re
RULES = [
    ("smartphone", r"smart ?phone|^phone$|mobile|cell ?phone|iphone"), ("tablet", r"tablet|ipad"), ("laptop", r"laptop|notebook"),
    ("desktop_pc", r"^pc$|system unit|desktop|computer-?case|cpu|tower"), ("server", r"server|rack"), ("monitor_crt", r"crt"),
    ("monitor_lcd", r"flat-?panel-?monitor|^monitor$|lcd|computer-?monitor|display"), ("tv_flat", r"^tv$|television|flat-?panel-?tv"),
    ("printer", r"printer|scanner|copier"), ("network_gear", r"router|modem|switch|network|wifi|hub"),
    ("ups_lead_acid", r"ups|lead.?acid|uninterrupt"), ("keyboard_mouse", r"keyboard|mouse"),
    ("loose_pcb", r"pcb|motherboard|circuit|board"), ("li_ion_battery", r"batter|power ?bank|cell"),
]
def map_class(name: str):
    return next((c for c, p in RULES if re.search(p, name, re.I)), None)
