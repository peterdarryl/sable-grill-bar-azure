"""Vocabulary: how the people who keep the books spell things, mapped to one name.

Everything that is a business decision (not code) lives here, so a new spelling
is a one-line change. Unknown labels are never dropped: they are kept as written
and reported by the data-quality rule ``UNKNOWN_LABEL``.
"""

from __future__ import annotations

import re

MONTHS = {
    m: i
    for i, names in enumerate(
        [
            ("JANUARY", "JAN"),
            ("FEBRUARY", "FEB"),
            ("MARCH", "MAR"),
            ("APRIL", "APR"),
            ("MAY",),
            ("JUNE", "JUN"),
            ("JULY", "JUL"),
            ("AUGUST", "AUG"),
            ("SEPTEMBER", "SEP", "SEPT"),
            ("OCTOBER", "OCT"),
            ("NOVEMBER", "NOV"),
            ("DECEMBER", "DEC"),
        ],
        start=1,
    )
    for m in names
}


def norm(text: object) -> str:
    """Upper-case, collapse spaces, strip trailing punctuation."""
    return re.sub(r"\s+", " ", str(text)).strip(" .;:").upper()


# --------------------------------------------------------------------------- grill
GRILL_PRODUCTS = {
    "BLACK TILAPIA": ("BLACK TILAPIA", "BLACK TILLAPIA", "BLACK T", "BLACK", "BT"),
    "RED TILAPIA": ("RED TILAPIA", "RED TILAPI", "RED T", "RT"),
    "CORVINA (BAR)": ("CORVINA", "COVINA", "COVINNA", "BAR FISH", "BAR/CORVINA"),
    "FRESH FISH": ("FRESH FISH", "FRESH F"),
    "CREVETTE (SHRIMP)": ("CREVETTE", "CREVETTES"),
    "PESCA": ("PESCA",),
    "MOROCCO": ("MOROCCO", "MORROCO"),
    "MAYONNAISE": ("MAYONAISE", "MAYONNAISE", "MAYO"),
    "MIONDO": ("MYONDO", "MIONDO"),
    "ROASTING SERVICE": ("ROASTING",),
    "PLANTAIN": ("PLANTAIN", "PLANTAINS", "DODO"),
}
GRILL_PRODUCT_CATEGORY = {
    "BLACK TILAPIA": "Fish & seafood",
    "RED TILAPIA": "Fish & seafood",
    "CORVINA (BAR)": "Fish & seafood",
    "FRESH FISH": "Fish & seafood",
    "CREVETTE (SHRIMP)": "Fish & seafood",
    "PESCA": "Fish & seafood",
    "MOROCCO": "Fish & seafood",
    "MAYONNAISE": "Sides & sauces",
    "MIONDO": "Sides & sauces",
    "PLANTAIN": "Sides & sauces",
    "ROASTING SERVICE": "Service",
}
_GRILL = {alias: name for name, al in GRILL_PRODUCTS.items() for alias in al}

# Staff / owner pseudonyms. People are never published individually in gold.
PEOPLE = (
    "ROLAND",
    "MARCE",
    "MARCEL",
    "MARC",
    "CLAIRE",
    "BRIGITTE",
    "BRIGITT",
    "ODILE",
    "MOUSSA",
    "JOSIANE",
    "KOFI",
    "SYLVIE",
    "SYLVIA",
    "LUCAS",
    "BETTY",
    "MAMI",
    "BOSS",
    "FAMILY HOUSE",
    "ACCOUNTANT",
    "ACCT",
)
OWNER = ("BOSS", "FAMILY HOUSE")

# Ordered: the first pattern found in the label wins.
EXPENSE_PATTERNS: list[tuple[str, str, str]] = [
    # (regex, item, category)
    (r"CHARCOAL", "CHARCOAL", "Charcoal & gas"),
    (r"\bGAS\b", "GAS", "Charcoal & gas"),
    (r"CLEAN", "CLEANING", "Cleaning"),
    (r"\bOMO\b|SOAP|FOAM|BROOM", "CLEANING PRODUCTS", "Cleaning"),
    (r"CRAYFISH", "CRAYFISH", "Fish & seafood"),
    (r"^TRAN?SP?ORT|WRECK", "TRANSPORT", "Transport"),
    (r"PEPPER|SPICE|GRIND|GRANDING|TOMATO|GARLIC", "SPICES & GRINDING", "Cooking supplies"),
    (r"^[O0]NION", "ONION", "Cooking supplies"),
    (r"CARR?OT|CAROTT", "CARROTS", "Cooking supplies"),
    (r"^MAGG?I", "MAGGI CUBES", "Cooking supplies"),
    (r"^OIL", "COOKING OIL", "Cooking supplies"),
    (r"SALT|VINEGA", "SALT & VINEGAR", "Cooking supplies"),
    (r"TISSUE|NAPKIN|PLASTIC|PAPER|WRAPPING|RAPPING|STICKS|FOIL", "PACKAGING & TISSUE", "Packaging"),
    (r"ELECTRI|WATER|CABLE|CANAL", "UTILITIES", "Utilities & repairs"),
    (r"FIXING|METER|REPAIR|BULB|PLUMB|FLASH|PAVEE", "REPAIRS", "Utilities & repairs"),
    (r"UMBRELLA|GLASSES|RAPOON|RACK|APRON|UNIFORM|\bBOWL?\b|GREE?A?SE", "EQUIPMENT", "Equipment"),
    (r"RECEIPT|PRINTING", "STATIONERY", "Other"),
    (r"BROKEN", "BROKEN BOTTLES", "Breakage"),
]
GRILL_INGREDIENT_CATEGORY = {
    "Fish & seafood": "Fish & seafood",
    "Sides & sauces": "Cooking supplies",
    "Service": "Other",
}


def grill_product(label: str) -> tuple[str, str] | None:
    """(product, category) for a grill sales label, or None if it is not a product."""
    name = _GRILL.get(norm(label))
    return (name, GRILL_PRODUCT_CATEGORY[name]) if name else None


def is_person(label: str) -> bool:
    words = set(re.split(r"[^A-Z]+", norm(label)))
    return any(p in words if " " not in p else p in norm(label) for p in PEOPLE) and ("MYONDO" not in words)


def expense_item(label: str) -> tuple[str, str, str, bool]:
    """(item, category, class, known) for an expense label.

    class is ``operating``, ``people`` (wages and advances), ``owner`` (cash taken by or
    for the owner) or ``transfer`` (cash that only changes hands, never a cost).
    """
    lab = norm(label)
    if any(o in lab for o in OWNER):
        return "OWNER WITHDRAWAL", "Owner", "owner", True
    if is_person(lab) or lab == "TIPS":
        return "STAFF", "Staff", "people", True
    if lab in ("FRESH FISH BAL", "BAD FISH", "COLD STORE GUY"):
        return "FRESH FISH", "Fish & seafood", "operating", True
    if lab == "MAMI MYONDO":
        return "MIONDO", "Cooking supplies", "operating", True
    if lab.startswith("DEBT"):
        return "DEBT REPAID", "Transfer", "transfer", True
    prod = grill_product(lab)
    if prod:
        return prod[0], GRILL_INGREDIENT_CATEGORY[prod[1]], "operating", True
    for pattern, item, cat in EXPENSE_PATTERNS:
        if re.search(pattern, lab):
            return item, cat, "operating", True
    return lab, "Other", "operating", False


# ----------------------------------------------------------------------------- bar
_B = "Beer"
_S = "Soft drinks & water"
_R = "Ready-to-drink & energy"
_W = "Wine & spirits"
BAR_PRODUCTS: dict[str, tuple[str, tuple[str, ...]]] = {
    "EXPORT": (_B, ()),
    "MUTZIG": (_B, ("MUTZIC", "MUITZIG")),
    "BEAUFORT LIGHT": (_B, ()),
    "BEAUFORT LAGER": (_B, ("BEAUFORT",)),
    "CHILL": (_B, ()),
    "MANYANG": (_B, ("MANYAN",)),
    "BOOSTER": (_B, ()),
    "DOPPEL MUNICH": (_B, ("DOPPEL M", "DOPPEL")),
    "ISENBECK": (_B, ("ISENBERG", "ISEMBECK")),
    "CASTEL": (_B, ()),
    "CASTEL MILK STOUT": (_B, ("CASTEL MILK",)),
    "HEINEKEN": (_B, ()),
    "BAVARIA": (_B, ("BAVARA",)),
    "SMALL GUINNESS": (_B, ("SMALL GUINESS", "SMAL GUINESS")),
    "BIG GUINNESS": (_B, ("BIG GUINESS",)),
    "GUINNESS SMOOTH BIG": (_B, ("GUINESS SMOOTH BIG", "BIG SMOOTH", "G SMOOTH BIG")),
    "GUINNESS SMOOTH SMALL": (_B, ("GUINESS SMOOTH", "GUINNESS SMOOTH", "S SMOOTH", "G SMOOTH", "SMOOTH")),
    "HARP": (_B, ()),
    "VANPUR": (_B, ("VANPOUR", "VAN PUR")),
    "KADJI BEER": (_B, ("KADJI",)),
    "UCB BOTTLE": (_B, ("U.C.B", "UCB")),
    "UCB SPECIAL": (_B, ()),
    "S.O.B": (_B, ("S.O.B.", "SOB")),
    "SMIRNOFF ICE": (_R, ("SMIRNOFF", "SMIRNOF", "ICE", "ICE BLACK")),
    "ORIGIN": (_R, ("0RIGIN",)),
    "XXL REACTOR": (_R, ("XXL REAS", "XXL REACTOR BIG", "REACTOR")),
    "FEROX REACTOR": (_R, ()),
    "POWER MALT": (_S, ("POWER M",)),
    "MALTA BOTTLE": (_S, ("MATA B", "MATA BOTTLE", "MALTA")),
    "BIG TOP": (_S, ("BOTTLE TOP",)),
    "1 LITRE TOP": (_S, ("1LITTEL", "1LITTER TOP", "1 LITTER TOP", "1 LETTER TOP", "1LITTEL TOP")),
    "SMALL BOTTLE TOP": (_S, ("SMALL B TOP", "SMALL TOP")),
    "TOP TONIC": (_S, ("TOP TONI",)),
    "SODA WATER": (_S, ("SODA W",)),
    "VIMTO BOTTLE": (_S, ("VINTO", "VINTO BOTTLE")),
    "VIMTO PLASTIC": (_S, ("VIMTO PL", "VIMTO")),
    "DJINO BOTTLE": (_S, ("DJINO",)),
    "DJINO PLASTIC": (_S, ()),
    "ORANGINA BOTTLE": (_S, ("ORANGIN", "ORANGINA")),
    "ORANGINA PLASTIC": (_S, ("ORANGINA P",)),
    "COCA COLA": (_S, ("COCA",)),
    "MINERAL WATER": (_S, ("MINERA W", "MINERA WATER", "SUPERMONT")),
    "SMALL TANGUI": (_S, ("S TANGUI",)),
    "MBOA": (_S, ()),
    "ELVINO": (_W, ("EL VINO",)),
    "TIO DE LA BOTA": (_W, ("TIO",)),
    "EL CASTILLA": (_W, ()),
    "AGOR": (_W, ()),
    "LOUIS": (_W, ()),
    "CANTELOU": (_W, ()),
    "RIO LINDO": (_W, ()),
    "WHISKEY": (_W, ()),
}
_BAR = {alias: name for name, (_c, aliases) in BAR_PRODUCTS.items() for alias in (name, *aliases)}


def bar_product(label: str) -> tuple[str, str, bool]:
    """(product, category, known)."""
    lab = norm(label)
    name = _BAR.get(lab) or _BAR.get(str(label).strip().upper())
    return (name, BAR_PRODUCTS[name][0], True) if name else (lab, "Other", False)


SUPPLIERS = [
    (r"BRASSERIES", "BRASSERIES"),
    (r"GUI+N+ESS", "GUINNESS"),
    (r"WATER|SUPERMONT", "WATER (SUPERMONT)"),
    (r"REACTOR", "REACTOR"),
    (r"VAN ?PUR", "VANPUR"),
    (r"BAVARIA", "BAVARIA"),
    (r"KADJI", "KADJI"),
    (r"SC?H?WEPPES|COCA|FANTA|ORANGINA|DJINO|POWER MALT|EXPORT", "SOFT DRINKS & OTHER"),
    (r"HEINEKEN", "HEINEKEN"),
    (r"EL ?VINO|TIO|EL CASTILLA|AGOR", "WINE"),
]


def supplier(label: str) -> str:
    lab = norm(label)
    return next((name for pat, name in SUPPLIERS if re.search(pat, lab)), lab)
