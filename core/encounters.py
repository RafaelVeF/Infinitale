"""Local presets for both story encounters and practice duels."""
from dataclasses import dataclass
from unicodedata import normalize

TRACKS = {
    "epic": "001_Epic.mp3", "despair": "002_Despair.mp3",
    "adrenaline": "004_Adrenaline.mp3", "resurrection": "005_Ressurection.mp3",
    "phonky": "006_Phonky.mp3",
}
THEMES = {
    "citadelle": ("epic", (46, 31, 8), "Les remparts tiendront.", "Que les portes se referment !"),
    "crypte": ("despair", (17, 26, 51), "Ici, même les morts écoutent.", "Je les entends se lever."),
    "forge": ("adrenaline", (77, 12, 0), "Approche du brasier.", "La fournaise réclame son dû !"),
    "sanctuaire": ("resurrection", (8, 48, 34), "Tu foules une terre sacrée.", "Le dernier sceau se brise."),
    "abime": ("phonky", (47, 6, 62), "Ton ombre m’appartient.", "Regarde sous tes pieds."),
}
RANKS = {"normal": ("Duel", 48), "elite": ("Élite", 56), "boss": ("Boss", 68)}
FINISHERS = {
    "warden": ("lances", "barriers", "pinball"),
    "revenant": ("boomerang", "spiral", "scythe"),
    "cultist": ("mirrors", "beam", "crossfire"),
}


def key(value):
    return normalize("NFKD", str(value).lower()).encode("ascii","ignore").decode().strip()


def infer_theme(text, kind):
    for theme, words in (
        ("forge", "forge feu lave flamme dragon fire infern magma"),
        ("abime", "abime ombre chaos void shadow demon"),
        ("crypte", "crypte mort tombe spectr necro ghost cimetiere undead"),
        ("sanctuaire", "temple sanctuaire sacre foret nature druid forest"),
        ("citadelle", "chateau fort citadelle castle chevalier"),
    ):
        if any(word in key(text) for word in words.split()):
            return theme
    return {"revenant":"crypte", "cultist":"sanctuaire"}.get(kind,"citadelle")


@dataclass(frozen=True)
class Profile:
    rank: str = "normal"
    theme: str = "citadelle"
    music: str = ""
    intro: str = ""
    shift: str = ""

    @classmethod
    def parse(cls, data, kind, context):
        rank = key(data.get("rank"))
        theme = key(data.get("arena"))
        music = key(data.get("music"))
        if theme not in THEMES:
            theme = infer_theme(context,kind)
        if rank not in RANKS:
            rank = "normal"
        def line(field):
            value = data.get(field)
            return " ".join(value.split())[:62] if isinstance(value,str) else ""
        return cls(rank, theme, music if music in TRACKS else THEMES[theme][0] if rank != "normal" else "",
                   line("intro"), line("shift"))


def infer_rank(description):
    text = " ".join(key(description).replace("-", " ").split())
    if any(term in text for term in ("dragon ancestral", "dragon supreme", "dragon antique", "seigneur des",
            "seigneur du", "reine des", "roi des", "archiliche", "dieu de", "archidemon",
            "grand pretre", "souverain", "imperatrice", "boss final")):
        return "boss"
    if any(term in text for term in ("chevalier noir", "necromancien", "experiment",
            "veteran", "capitaine", "champion", "assassin", "dragon", "golem", "liche")):
        return "elite"
    return "normal"


def practice_payload(command):
    words = command.split()
    if words and key(words[0]) == "contre":
        words.pop(0)
    data = {}
    while words:
        token = key(words[0])
        if token in RANKS:
            data["rank"] = token
        elif token in THEMES:
            data["arena"] = token
        elif token in TRACKS:
            data["music"] = token
        elif token in FINISHERS:
            data["kind"] = token
        else:
            break
        words.pop(0)
    desc = " ".join(words)
    data.setdefault("rank", infer_rank(desc))
    text = key(desc)
    if text in ("ange", "ange dechu", "fallen_angel"):
        return {"name":"Ange", "kind":"fallen_angel"}
    kind = data.get("kind")
    if not kind:
        if any(w in text for w in ("spectr","mort","liche","fantome","revenant","squelette")):
            kind = "revenant"
        elif any(w in text for w in ("mage","sorc","necromancien","pretre","cultiste","demon","dragon")):
            kind = "cultist"
        else:
            kind = {"crypte":"revenant","sanctuaire":"cultist","abime":"cultist"}.get(data.get("arena"),"warden")
    name = desc or {"warden":"Le Gardien de fer","revenant":"La Veuve sans visage",
                    "cultist":"Le Prophète aveugle"}[kind]
    return dict(data, kind=kind, name=name[:1].upper()+name[1:], description=name)
