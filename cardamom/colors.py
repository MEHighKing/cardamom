"""Cardamom's own shades for the nine colours a column can have."""

import re

# key in Fizzy's data: (light theme, dark theme)
PALETTE = {
    "default": ("#3f6ad8", "#7ea2f2"),  # Blue
    "1": ("#7d8597", "#8d95a5"),        # Gray
    "2": ("#a47f5b", "#b0926f"),        # Tan
    "3": ("#d99a00", "#cf9f35"),        # Yellow
    "4": ("#6f9a1f", "#93b548"),        # Lime
    "5": ("#0f9aa0", "#3fb0b5"),        # Aqua
    "6": ("#6f62d9", "#938af0"),        # Violet
    "7": ("#a14cc8", "#b878d8"),        # Purple
    "8": ("#d6518f", "#dd7ba9"),        # Pink
    "done": ("#4a5263", "#c3c9d4"),
}


def color_key(value):
    """"var(--color-card-4)" -> "4". Some endpoints wrap it in an object."""
    if isinstance(value, dict):
        value = value.get("value")
    match = re.fullmatch(r"var\(--color-card-(default|[1-8])\)", value or "")
    return match[1] if match else "default"


def palette_css(dark):
    """One class per colour: a tonal card, a stronger header and its chips."""
    # (surface, card tint, header tint, chip tint, text mix)
    surface, ink = ("#2b2b30", "#ffffff") if dark else ("#ffffff", "#000000")
    card, header, chip, text = (0.20, 0.34, 0.32, 0.60) if dark else (0.12, 0.24, 0.20, 0.55)
    rules = []
    for key, (light_value, dark_value) in PALETTE.items():
        color = dark_value if dark else light_value
        rules.append(f"""
.tone-{key} .card {{ background-color: mix({surface}, {color}, {card}); }}
.tone-{key} .card:hover {{ background-color: mix({surface}, {color}, {card + 0.06:.2f}); }}
.tone-{key} .column-header {{ background-color: mix({surface}, {color}, {header}); }}
.tone-{key} .column-header, .tone-{key} .card-number {{ color: mix({color}, {ink}, {text}); }}
.tone-{key} .card-list > row.open .card {{ box-shadow: 0 0 0 2px {color}, 0 2px 8px alpha(black, .16); }}
.tone-{key} .card-panel {{ background-color: mix({surface}, {color}, {card / 2:.2f}); }}
.tone-{key} .chip {{ background-color: alpha({color}, {chip}); color: mix({color}, {ink}, {text}); }}
""")
    return "".join(rules)
