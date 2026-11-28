#!/usr/bin/env python3
"""
The Vault - Public Data Builder
Reads vault-data.json, computes all 5 Top 10 rankings, strips purchase prices,
and writes public-data.json for the public site.

Run from C:/DerAuslander/sneakers with: python build.py
Called automatically by build.bat
"""

import json
import os
import re
import sys
from datetime import datetime, timezone

VAULT_FILE  = "vault-data.json"
PUBLIC_FILE = "public-data.json"

# Tiers excluded from the Top 10 rankings. Emerald ("The Last Dance") is
# deliberately NOT here - a Last Dance pair keeps its earned record on the
# leaderboards even though it's out of the wear rotation.
RANKING_EXCLUDED_TIERS = {"iron", "phantom"}
# Tiers excluded from rotation / UP NEXT candidacy. Emerald IS here: a Last
# Dance pair is worn by choice, so the app never surfaces it as "up next".
ROTATION_EXCLUDED_TIERS = {"iron", "phantom", "emerald"}

def parse_price(raw):
    """Strip non-numeric chars and parse as float. Returns None if invalid."""
    if not raw:
        return None
    cleaned = re.sub(r"[^0-9.]", "", str(raw))
    try:
        val = float(cleaned)
        return val if val > 0 else None
    except ValueError:
        return None

def warn_malformed_prices(data):
    """Scan colorwayMeta once and warn about prices that are non-empty but unparseable.
    Called before compute_rankings so the user sees malformed-price notices upfront,
    not buried after ranking summaries."""
    colorway_meta = data.get("colorwayMeta", {})
    bad = []
    for key, meta in colorway_meta.items():
        raw = meta.get("purchasePrice")
        if raw and parse_price(raw) is None:
            bad.append((key, raw))
    if bad:
        print(f"\n  WARNING: {len(bad)} colorway(s) have malformed prices that will be excluded from rankings:")
        for key, raw in bad:
            print(f"    {key}: {raw!r}")
        print()

def days_between(date_a, date_b):
    """Return integer days between two ISO date strings (date_b - date_a)."""
    fmt = "%Y-%m-%d"
    return (datetime.strptime(date_b, fmt) - datetime.strptime(date_a, fmt)).days

def compute_rankings(data):
    inventory     = data.get("inventory", [])
    wear_log      = data.get("wearLog", {})
    colorway_meta = data.get("colorwayMeta", {})
    tier_meta     = data.get("tierMeta", {})
    colorway_owned = data.get("colorwayOwned", {})
    colorways     = data.get("colorways", {})

    def tier_of(key):
        return tier_meta.get(key, "silver")

    def excluded(key):
        """Iron/phantom tiers and unowned colorways are excluded from rankings.
        Emerald is NOT excluded here - its record stays on the leaderboards."""
        if tier_of(key) in RANKING_EXCLUDED_TIERS:
            return True
        if colorway_owned.get(key) is False:
            return True
        return False

    # ── 1. Most Worn ────────────────────────────────────────────────────────
    wear_counts = {}
    for shoe in inventory:
        shoe_id = shoe["id"]
        for entry in wear_log.get(str(shoe_id), wear_log.get(shoe_id, [])):
            cw  = entry["colorway"]
            key = f"{shoe_id}_{cw}"
            if excluded(key):
                continue
            if key not in wear_counts:
                wear_counts[key] = {"shoeId": shoe_id, "shoeName": shoe["name"],
                                     "shortName": shoe["shortName"], "colorway": cw,
                                     "count": 0, "lastWorn": entry["date"]}
            wear_counts[key]["count"] += 1
            if entry["date"] > wear_counts[key]["lastWorn"]:
                wear_counts[key]["lastWorn"] = entry["date"]

    # Tie on wear count → the pair whose last wear is furthest in the past
    # ranks higher. lastWorn is an ISO date string, so a plain ascending
    # sort puts the oldest last-worn date first.
    worn_ranked = sorted(
        wear_counts.values(),
        key=lambda x: (-x["count"], x["lastWorn"])
    )[:10]

    # ── 2. Most Expensive ───────────────────────────────────────────────────
    price_entries = []
    for shoe in inventory:
        shoe_id = shoe["id"]
        for cw in colorways.get(shoe["shortName"], []):
            key   = f"{shoe_id}_{cw}"
            if excluded(key):
                continue
            meta  = colorway_meta.get(key, {})
            price = parse_price(meta.get("purchasePrice"))
            if price is None:
                continue
            price_entries.append({
                "shoeId": shoe_id, "shoeName": shoe["name"],
                "shortName": shoe["shortName"], "colorway": cw,
                "price": price, "purchaseDate": meta.get("purchaseDate", "")
            })

    price_ranked = sorted(
        price_entries,
        key=lambda x: (-x["price"], x["purchaseDate"])
    )[:10]

    # ── 3. Best Value (cost per wear) ───────────────────────────────────────
    value_entries = []
    for shoe in inventory:
        shoe_id = shoe["id"]
        for cw in colorways.get(shoe["shortName"], []):
            key   = f"{shoe_id}_{cw}"
            if excluded(key):
                continue
            meta  = colorway_meta.get(key, {})
            price = parse_price(meta.get("purchasePrice"))
            if price is None:
                continue
            # Count wears - wearLog keys may be int or string
            wears_list = wear_log.get(str(shoe_id), wear_log.get(shoe_id, []))
            wears = len([e for e in wears_list if e["colorway"] == cw])
            if wears == 0:
                continue
            value_entries.append({
                "shoeId": shoe_id, "shoeName": shoe["name"],
                "shortName": shoe["shortName"], "colorway": cw,
                "price": price, "wears": wears,
                # Unrounded - this is a SORT KEY, not a display value (it's
                # stripped by strip_ranking_prices before the public file is
                # written). Sorting on a rounded value let two near-equal
                # cost-per-wear entries tie here and fall to the wears
                # tiebreaker, while the JS in sneaker-vault.html sorts on the
                # raw float. Keeping this raw puts the two in lockstep.
                "costPerWear": price / wears
            })

    value_ranked = sorted(
        value_entries,
        key=lambda x: (x["costPerWear"], -x["wears"])
    )[:10]

    # ── 4. Longest On Ice ───────────────────────────────────────────────────
    ice_entries = []
    for shoe in inventory:
        shoe_id = shoe["id"]
        for cw in colorways.get(shoe["shortName"], []):
            key  = f"{shoe_id}_{cw}"
            if excluded(key):
                continue
            meta = colorway_meta.get(key, {})
            purchase_date = meta.get("purchaseDate")
            if not purchase_date:
                continue
            wears_list = wear_log.get(str(shoe_id), wear_log.get(shoe_id, []))
            cw_wears   = [e for e in wears_list if e["colorway"] == cw]
            if not cw_wears:
                continue
            first_worn   = sorted(cw_wears, key=lambda e: e["date"])[0]["date"]
            days_on_ice  = days_between(purchase_date, first_worn)
            if days_on_ice < 0:
                continue
            ice_entries.append({
                "shoeId": shoe_id, "shoeName": shoe["name"],
                "shortName": shoe["shortName"], "colorway": cw,
                "daysOnIce": days_on_ice,
                "purchaseDate": purchase_date, "firstWorn": first_worn
            })

    ice_ranked = sorted(
        ice_entries,
        key=lambda x: (-x["daysOnIce"], x["purchaseDate"])
    )[:10]

    # ── 5. Longest Gap ──────────────────────────────────────────────────────
    gap_entries = []
    for shoe in inventory:
        shoe_id = shoe["id"]
        for cw in colorways.get(shoe["shortName"], []):
            key        = f"{shoe_id}_{cw}"
            if excluded(key):
                continue
            wears_list = wear_log.get(str(shoe_id), wear_log.get(shoe_id, []))
            cw_wears   = sorted(
                [e for e in wears_list if e["colorway"] == cw],
                key=lambda e: e["date"]
            )
            if len(cw_wears) < 2:
                continue
            for i in range(1, len(cw_wears)):
                from_date = cw_wears[i - 1]["date"]
                to_date   = cw_wears[i]["date"]
                gap_days  = days_between(from_date, to_date)
                if gap_days > 0:
                    gap_entries.append({
                        "shoeId": shoe_id, "shoeName": shoe["name"],
                        "shortName": shoe["shortName"], "colorway": cw,
                        "days": gap_days, "from": from_date, "to": to_date,
                        "entryKey": f"{shoe_id}_{cw}_{from_date}"
                    })

    gap_ranked = sorted(
        gap_entries,
        key=lambda x: (-x["days"], x["from"])
    )[:10]

    return {
        "wornRanked":  worn_ranked,
        "priceRanked": price_ranked,
        "valueRanked": value_ranked,
        "iceRanked":   ice_ranked,
        "gapRanked":   gap_ranked,
    }

def strip_prices(colorway_meta):
    """Return a copy of colorwayMeta with purchasePrice removed from every entry."""
    stripped = {}
    for key, meta in colorway_meta.items():
        entry = dict(meta)
        entry.pop("purchasePrice", None)
        stripped[key] = entry
    return stripped

def strip_ranking_prices(rankings):
    """Remove price/costPerWear from ranking entries so dollar amounts stay private.
    purchaseDate is stripped from price/value rankings (it's financial context) but
    preserved on iceRanked (where it's the start of the on-ice window) and gapRanked."""
    # Fields to strip per ranking - only remove purchaseDate where it implies price context
    STRIP_FIELDS = {
        "wornRanked":  ("price", "costPerWear", "purchaseDate"),
        "priceRanked": ("price", "costPerWear", "purchaseDate"),
        "valueRanked": ("price", "costPerWear", "purchaseDate"),
        "iceRanked":   ("price", "costPerWear"),
        "gapRanked":   ("price", "costPerWear"),
    }
    stripped = {}
    for key, entries in rankings.items():
        fields = STRIP_FIELDS.get(key, ("price", "costPerWear", "purchaseDate"))
        stripped[key] = []
        for entry in entries:
            clean = dict(entry)
            for f in fields:
                clean.pop(f, None)
            stripped[key].append(clean)
    return stripped

def compute_last_worn_up_next(data):
    """Compute LAST WORN and UP NEXT for the public site and VR.

    LAST WORN - most recent wear across the entire log, no exclusions.
    UP NEXT   - owned, non-iron, non-new-pickup colorway with the oldest
                last-worn date. A never-worn pair outranks any worn one;
                first-encountered breaks ties. Same logic the admin site
                uses at runtime.

    Returns (last_worn_dict_or_None, up_next_dict_or_None).
    """
    inventory      = data.get("inventory", [])
    wear_log       = data.get("wearLog", {})
    colorway_meta  = data.get("colorwayMeta", {})
    tier_meta      = data.get("tierMeta", {})
    colorway_owned = data.get("colorwayOwned", {})
    colorways      = data.get("colorways", {})
    vaulted        = data.get("vaulted", {})

    shoe_by_id = {s["id"]: s for s in inventory}

    today = datetime.now().strftime("%Y-%m-%d")

    # Build (key → most-recent date) for every colorway that's been worn.
    last_worn_by_key = {}
    for shoe_id_str, entries in wear_log.items():
        for entry in entries:
            key = f"{shoe_id_str}_{entry['colorway']}"
            if key not in last_worn_by_key or entry["date"] > last_worn_by_key[key]:
                last_worn_by_key[key] = entry["date"]

    # ── ON FEET TODAY ──────────────────────────────────────────────────
    # Today's wear (if any). Separate from LAST WORN so the VR floor card
    # and flythrough can show today's shoe while the banner shows the
    # previous day's.
    on_feet_today = None
    for key, date in last_worn_by_key.items():
        if date == today:
            shoe_id_str, cw = key.split("_", 1)
            shoe = shoe_by_id.get(int(shoe_id_str))
            if shoe:
                on_feet_today = {
                    "key": key,
                    "shoeId": int(shoe_id_str),
                    "shoeName": shoe["name"],
                    "shortName": shoe["shortName"],
                    "colorway": cw,
                    "date": today,
                }
            break

    # ── LAST WORN + PREVIOUS WORN ──────────────────────────────────────
    # last_worn    = the absolute most recent wear (any date).
    # previous_worn = the most recent wear *before* last_worn's date.
    # The VR banner uses whichever one doesn't match today's date, so it
    # auto-expires without a rebuild.
    last_worn = None
    previous_worn = None
    best_date  = ""
    best_key   = None
    second_date = ""
    second_key  = None
    for key, date in last_worn_by_key.items():
        if date > best_date:
            second_date = best_date
            second_key  = best_key
            best_date = date
            best_key  = key
        elif date > second_date:
            second_date = date
            second_key  = key

    if best_key:
        shoe_id_str, cw = best_key.split("_", 1)
        shoe = shoe_by_id.get(int(shoe_id_str))
        if shoe:
            last_worn = {
                "key": best_key,
                "shoeId": int(shoe_id_str),
                "shoeName": shoe["name"],
                "shortName": shoe["shortName"],
                "colorway": cw,
                "date": best_date,
            }

    if second_key:
        shoe_id_str, cw = second_key.split("_", 1)
        shoe = shoe_by_id.get(int(shoe_id_str))
        if shoe:
            previous_worn = {
                "key": second_key,
                "shoeId": int(shoe_id_str),
                "shoeName": shoe["name"],
                "shortName": shoe["shortName"],
                "colorway": cw,
                "date": second_date,
            }

    # ── UP NEXT ─────────────────────────────────────────────────────────

    def is_new_pickup(purchase_date):
        if not purchase_date:
            return False
        try:
            return 0 <= days_between(purchase_date, today) <= 7
        except ValueError:
            return False

    pick_key  = None
    pick_date = None          # None = never worn (wins over any date)
    have_pick = False

    for shoe in inventory:
        for cw in colorways.get(shoe["shortName"], []):
            key = f"{shoe['id']}_{cw}"
            if colorway_owned.get(key) is False:
                continue
            if tier_meta.get(key, "silver") in ROTATION_EXCLUDED_TIERS:
                continue
            if vaulted.get(key):   # held out of rotation (keeps rankings, drops from UP NEXT)
                continue
            if is_new_pickup(colorway_meta.get(key, {}).get("purchaseDate")):
                continue

            last_date = last_worn_by_key.get(key)   # None if never worn

            if not have_pick:
                pick_key  = key
                pick_date = last_date
                have_pick = True
                continue

            if pick_date is None:                    # current pick never-worn → keep
                continue
            if last_date is None:                    # entry never-worn → take it
                pick_key  = key
                pick_date = None
                continue
            if last_date < pick_date:                # both worn → older wins
                pick_key  = key
                pick_date = last_date

    up_next = None
    if pick_key:
        shoe_id_str, cw = pick_key.split("_", 1)
        shoe = shoe_by_id.get(int(shoe_id_str))
        if shoe:
            up_next = {
                "key": pick_key,
                "shoeId": int(shoe_id_str),
                "shoeName": shoe["name"],
                "shortName": shoe["shortName"],
                "colorway": cw,
                "date": pick_date,      # None if never worn
            }

    return last_worn, previous_worn, up_next, on_feet_today

def main():
    if not os.path.exists(VAULT_FILE):
        print(f"  ERROR: {VAULT_FILE} not found. Run a BACKUP from the admin app first.")
        sys.exit(1)

    with open(VAULT_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)

    warn_malformed_prices(data)

    print(f"  Computing rankings from {VAULT_FILE}...")
    rankings = compute_rankings(data)

    # Print summary
    for label, key in [("Most Worn", "wornRanked"), ("Most Expensive", "priceRanked"),
                        ("Best Value", "valueRanked"), ("Longest On Ice", "iceRanked"),
                        ("Longest Gap", "gapRanked")]:
        print(f"    {label}: {len(rankings[key])} entries")

    print(f"  Computing Last Worn / Up Next / On Feet Today...")
    last_worn, previous_worn, up_next, on_feet_today = compute_last_worn_up_next(data)
    if on_feet_today:
        print(f"    On Feet:   {on_feet_today['shoeName']} - {on_feet_today['colorway']}")
    else:
        print(f"    On Feet:   (none today)")
    if last_worn:
        print(f"    Last Worn: {last_worn['shoeName']} - {last_worn['colorway']} ({last_worn['date']})")
    else:
        print(f"    Last Worn: (none)")
    if previous_worn:
        print(f"    Previous:  {previous_worn['shoeName']} - {previous_worn['colorway']} ({previous_worn['date']})")
    else:
        print(f"    Previous:  (none)")
    if up_next:
        print(f"    Up Next:   {up_next['shoeName']} - {up_next['colorway']} ({up_next['date'] or 'never worn'})")
    else:
        print(f"    Up Next:   (none)")

    # Build public data - full data minus purchasePrice, plus pre-computed rankings
    public_data = dict(data)
    public_data["colorwayMeta"] = strip_prices(data.get("colorwayMeta", {}))
    public_data["precomputedRankings"] = strip_ranking_prices(rankings)
    public_data["precomputedLastWorn"] = last_worn
    public_data["precomputedPreviousWorn"] = previous_worn
    public_data["precomputedUpNext"]   = up_next
    public_data["precomputedOnFeetToday"] = on_feet_today
    public_data["builtAt"] = datetime.now(tz=timezone.utc).isoformat().replace("+00:00", "Z")

    # Remove exportedAt if present (replace with builtAt)
    public_data.pop("exportedAt", None)

    with open(PUBLIC_FILE, "w", encoding="utf-8") as f:
        json.dump(public_data, f, indent=2)

    print(f"  {PUBLIC_FILE} written successfully.")

if __name__ == "__main__":
    print(f"\n  ╔══════════════════════════════════════╗")
    print(f"  ║     THE VAULT - PUBLIC DATA BUILD    ║")
    print(f"  ╚══════════════════════════════════════╝\n")
    main()
    print()

