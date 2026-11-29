#!/usr/bin/env python3
"""Build the category icon set from Lucide.

Downloads a hand-picked list of icons from the pinned ``lucide-static`` release
and writes them, with search keywords, to two files:

    static/icons/category-icons.json   read by the server (validation, suggestion)
    static/js/category-icons.js        read by the browser (``CATEGORY_ICONS``)

Both hold the same icons. The app never goes to the network at run time; run
this only to change the list or the Lucide version:

    python3 scripts/build_category_icons.py
"""

import json
import os
import sys
import ssl
import urllib.request
from concurrent.futures import ThreadPoolExecutor

LUCIDE = "lucide-static@0.460.0"
BASE = f"https://unpkg.com/{LUCIDE}/icons/"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# name -> space-separated keywords (lowercase, English, some Finnish).
ICONS = {
    # defaults
    "plug-zap": "ev electric charger charging lataus",
    "wrench": "repair maintenance service fix tools korjaus huolto",
    "square-parking": "parking park pysakointi",
    "car": "car auto vehicle payment leasing",
    "shirt": "clothing clothes shirt apparel fashion vaatteet",
    "building-2": "condo apartment building fees hoitovastike office",
    "hand-coins": "debt loan lend credit velka laina",
    "dog": "dog puppy koira",
    "laptop": "electronics laptop computer notebook tietokone",
    "clapperboard": "entertainment film movie cinema elokuva",
    "dumbbell": "exercise gym fitness workout weights sali urheilu",
    "fuel": "gas fuel petrol diesel bensa polttoaine",
    "gift": "gift gifts present birthday lahja",
    "wine": "wine bar drinks alcohol nightlife pub",
    "shopping-cart": "groceries grocery supermarket food shop shopping ruoka kauppa",
    "hammer": "hammer diy renovation construction tools",
    "shield-check": "insurance protection security vakuutus",
    "trending-up": "investments investment stocks growth funds invest sijoitus osake",
    "sandwich": "lunch sandwich snack lounas",
    "pill": "medical medicine pharmacy pills drugs health apteekki laake",
    "circle-ellipsis": "other misc miscellaneous general muu",
    "tram-front": "public transportation tram transit metro commute joukkoliikenne",
    "house": "rent house home housing mortgage vuokra koti asunto",
    "utensils-crossed": "restaurant dining eating dinner ravintola",
    "smartphone": "telecom phone mobile cell puhelin",
    "plane": "travel flight flights airline trip matka lento",
    "zap": "utilities electricity power energy electric sahko",
    "briefcase": "work business job career office tyo",
    "banknote": "job salary wage income pay paycheck cash palkka",
    "lightbulb": "side project idea freelance startup",
    "landmark": "kela bank government benefits pankki",
    "receipt": "expense reimbursement receipt bill invoice kuitti lasku",
    # hobbies
    "mountain": "climbing climb mountain hiking bouldering alpine kiipeily vuori",
    "mountain-snow": "ski skiing snow snowboard winter hiihto laskettelu",
    "bike": "bike bicycle cycling scooter moped pyora",
    "music": "music concert spotify band instrument musiikki",
    "camera": "camera photo photography valokuva",
    "palette": "art painting hobby hobbies craft paint taide",
    "gamepad-2": "games gaming video game console peli",
    "book-open": "books book reading library kirja",
    "tent": "camping tent outdoors camp",
    "fish": "fishing fish aquarium kalastus kala",
    "guitar": "guitar band lessons music instrument kitara",
    "drama": "theatre theater drama show opera teatteri",
    "ticket": "ticket tickets event events concert lippu",
    "trophy": "sports trophy competition league kilpailu",
    "volleyball": "sports ball volleyball team sport pallo",
    "swords": "martial fencing combat hobby",
    "puzzle": "puzzle hobbies toys board game",
    "dices": "gambling dice board games betting casino",
    # family
    "baby": "baby child kids infant diapers lapsi vauva",
    "heart": "love heart dating partner family sydan",
    "users": "family friends people group social perhe",
    "heart-handshake": "relationship wedding marriage couple",
    "graduation-cap": "education graduation university tuition studies koulutus opiskelu",
    "school": "school daycare kindergarten tuition koulu paivakoti",
    "backpack": "school supplies kids backpack",
    # home and garden
    "sprout": "garden plants gardening sprout plant puutarha kasvi",
    "sofa": "furniture sofa couch living room huonekalu",
    "lamp": "lamp lighting decor lamppu",
    "washing-machine": "laundry washing machine cleaning pesula pyykki",
    "bed": "bed sleep mattress bedroom sanky",
    "bath": "bath bathroom shower sauna",
    "paintbrush": "paint painting decorate diy maali",
    "trash-2": "waste trash garbage recycling jate roska",
    "key-round": "key keys rental deposit lock avain",
    "door-open": "door home entrance moving",
    "flower-2": "flowers flower florist kukka",
    "tree-pine": "forest tree garden christmas outdoor puu metsa",
    "refrigerator": "fridge appliance appliances kitchen jaakaappi",
    "cooking-pot": "cooking pot kitchen recipe meal ruoanlaitto",
    # food and drink
    "coffee": "coffee cafe latte espresso kahvi kahvila",
    "pizza": "pizza takeaway fast food delivery",
    "beer": "beer pub brewery bar olut",
    "cake": "cake bakery dessert birthday leivos",
    "apple": "apple fruit fruits healthy omena",
    "croissant": "bakery bread pastry breakfast leipa",
    "ice-cream-cone": "ice cream dessert sweets candy jaatelo",
    "cup-soda": "soda drink drinks beverage juoma",
    "salad": "salad vegetables healthy veg",
    "beef": "meat butcher beef steak liha",
    "egg-fried": "breakfast brunch egg",
    "popcorn": "popcorn snacks cinema",
    "soup": "soup meal dinner",
    "martini": "cocktail cocktails drinks bar",
    "utensils": "food eat meal cutlery",
    # pets
    "cat": "cat kitten pet cats kissa",
    "paw-print": "pet pets paw animal vet animals lemmikki elain",
    "bird": "bird birds parrot pet lintu",
    "rabbit": "rabbit bunny pet",
    "bone": "dog food treats bone",
    # health and beauty
    "scissors": "haircut hair barber salon hairdresser kampaamo",
    "sparkles": "beauty cosmetics skincare spa makeup kauneus",
    "stethoscope": "doctor clinic checkup physician health lääkäri",
    "smile": "dentist dental teeth dentistry hammaslaakari",
    "heart-pulse": "health wellness cardiology therapy terveys",
    "eye": "optician glasses eye eyes vision silmalasit",
    "glasses": "glasses optician eyewear",
    "syringe": "vaccine vaccination injection",
    "brain": "therapy psychologist mental health counselling mind",
    "bandage": "first aid injury medical",
    "hospital": "hospital emergency clinic sairaala",
    "activity": "fitness activity health tracker cardio",
    "flame": "heating fire burn",
    "droplets": "water bill droplets plumbing vesi",
    # money
    "piggy-bank": "savings save piggy bank deposit saving saastot saasto",
    "wallet": "wallet cash pocket money allowance",
    "credit-card": "credit card fees card payment bank charge luottokortti",
    "coins": "coins money change fees cash raha",
    "percent": "interest tax rate discount percent korko",
    "file-text": "tax taxes document paperwork bureaucracy vero verot",
    "calculator": "accounting accountant calculator bookkeeping",
    "scale": "legal lawyer law fine court laki",
    "hand-heart": "charity donation donate giving gift lahjoitus",
    "badge-euro": "euro fees fee subscription membership money",
    "circle-dollar-sign": "dollar usd money currency",
    "gem": "jewelry jewellery luxury gem ring koru",
    "bitcoin": "crypto bitcoin cryptocurrency",
    "chart-line": "chart stocks trading portfolio markets",
    "chart-pie": "budget breakdown pie share",
    "handshake": "deal business partnership contract",
    "id-card": "id passport licence license permit official",
    "stamp": "stamp postage mail fee official",
    "siren": "fine penalty ticket parking fine sakko",
    # transport
    "bus": "bus coach transit bussi",
    "train-front": "train rail railway commuter juna",
    "ship": "ship ferry boat cruise laiva lautta",
    "car-taxi-front": "taxi uber bolt cab ride rideshare taksi",
    "sailboat": "sailing sailboat boat marina vene",
    "truck": "truck delivery shipping moving courier rahti",
    "car-front": "car vehicle driving drive",
    "route": "route trip mileage commute reitti",
    "traffic-cone": "roadworks toll road traffic tie",
    "plane-takeoff": "departure airport flight airline lentokentta",
    "luggage": "luggage baggage suitcase holiday trip matkalaukku",
    "map": "map trip sightseeing tourism kartta",
    "map-pin": "location place visit destination",
    "compass": "adventure explore navigation",
    # tech
    "monitor": "monitor screen tv display computer desktop",
    "headphones": "headphones audio music podcast kuulokkeet",
    "cloud": "cloud hosting storage icloud subscription pilvi",
    "wifi": "internet wifi broadband network netti",
    "server": "server hosting domain vps",
    "tv": "tv television streaming netflix",
    "printer": "printer printing print tulostin",
    "gamepad": "controller gaming console",
    "watch": "watch smartwatch wearable kello",
    "code": "software programming code developer dev app",
    "bot": "ai bot robot assistant chatgpt",
    "battery-charging": "battery charging power",
    "cigarette": "cigarette cigarettes smoking tobacco tupakka",
    # shopping and misc
    "shopping-bag": "shopping bag retail store mall clothes",
    "store": "store shop retail market kauppa",
    "package": "package parcel delivery order post paketti",
    "tag": "tag sale discount label",
    "footprints": "shoes shoe footwear walking kengat",
    "sun": "sun holiday summer sunbathing sunglasses kesa",
    "umbrella": "umbrella rain weather beach",
    "tree-palm": "beach resort holiday vacation island loma",
    "hotel": "hotel lodging accommodation stay airbnb majoitus",
    "bed-double": "hotel stay accommodation night",
    "newspaper": "news newspaper magazine subscription lehti",
    "mail": "mail email post letter",
    "phone": "phone call landline",
    "scroll-text": "subscription membership contract policy",
    "library": "library books public",
    "church": "church religion donation tithe",
    "hard-hat": "construction contractor builder rakennus",
    "construction": "construction roadworks renovation",
    "recycle": "recycling waste eco",
    "leaf": "nature eco organic green vegan",
    "star": "favorite special premium treat",
    "party-popper": "party celebration event birthday juhla",
    "film": "movies film streaming video",
    "mic": "karaoke podcast microphone recording",
    "pen-line": "stationery writing office supplies pen",
    "paperclip": "office supplies stationery",
    "briefcase-business": "business work client consulting",
    "building": "building company office city",
    "factory": "industry factory manufacturing",
    "calendar": "calendar event booking annual yearly",
    "thermometer": "heating temperature climate",
    "spray-can": "cleaning spray cleaner siivous",
    "shovel": "garden digging snow construction",
    "warehouse": "storage storing warehouse garage varasto",
    "parking-meter": "parking meter pay parking",
    "ambulance": "ambulance emergency",
    "globe": "world international online web global",
    "languages": "language lessons translation course kieli",
}

# General icons come first: a tie between icons goes to the earlier one, so
# "pet food" lands on a general icon before a niche one. The rest keep the
# order they have above.
PRIORITY = ["paw-print", "shopping-cart", "utensils", "utensils-crossed", "house",
            "car", "wrench", "bike", "shopping-bag", "store", "wallet", "coins",
            "users", "heart", "briefcase", "graduation-cap", "flame"]
ICONS = {**{n: ICONS[n] for n in PRIORITY}, **ICONS}


def _strip_comment(text):
    """Lucide files open with a licence comment before the <svg> tag."""
    text = text.strip()
    if text.startswith("<!--"):
        text = text[text.index("-->") + 3:].strip()
    return text


def _context():
    """python.org builds on macOS ship without root certificates; certifi has them."""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


def main():
    context = _context()
    names = list(ICONS)
    for default in ("circle-ellipsis",):
        assert default in ICONS, default

    def fetch(name):
        url = f"{BASE}{name}.svg"
        try:
            with urllib.request.urlopen(url, timeout=30, context=context) as res:
                return name, _strip_comment(res.read().decode("utf-8"))
        except Exception as exc:
            return name, exc

    with ThreadPoolExecutor(max_workers=8) as pool:
        fetched = list(pool.map(fetch, names))

    bad = [(n, r) for n, r in fetched if isinstance(r, Exception) or not r.lstrip().startswith("<svg")]
    if bad:
        for name, why in bad:
            print(f"FAILED {name}: {why}", file=sys.stderr)
        sys.exit(f"{len(bad)} icon(s) missing from {LUCIDE}; fix the list and run again")

    icons = {}
    for name, text in fetched:
        text = text.strip()
        inner = text[text.index(">") + 1:text.rindex("</svg>")]
        # Lucide files are formatted over several lines; collapse them.
        inner = "".join(line.strip() for line in inner.splitlines())
        assert inner and "<script" not in inner.lower(), name
        keywords = sorted(set(ICONS[name].lower().split()))
        icons[name] = {"svg": inner, "keywords": keywords}

    payload = {"version": LUCIDE, "icons": icons}
    json_path = os.path.join(ROOT, "static", "icons", "category-icons.json")
    os.makedirs(os.path.dirname(json_path), exist_ok=True)
    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=1)
        fh.write("\n")

    js_path = os.path.join(ROOT, "static", "js", "category-icons.js")
    with open(js_path, "w", encoding="utf-8") as fh:
        fh.write(
            f"// GENERATED by scripts/build_category_icons.py from {LUCIDE}. Do not edit.\n"
            "// Regenerate with: python3 scripts/build_category_icons.py\n"
            f"// Icons are Lucide (ISC licence, see licences/Lucide-ISC.txt).\n"
            f"const CATEGORY_ICONS = {json.dumps(icons, ensure_ascii=False)};\n")
    print(f"{len(icons)} icons -> {json_path}, {js_path}")


if __name__ == "__main__":
    main()
