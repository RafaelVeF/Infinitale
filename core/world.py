import json
import unicodedata
from dataclasses import dataclass, field


def clean(value: object, limit: int) -> str:
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def key(name: str) -> str:
    folded = unicodedata.normalize("NFKD", name.casefold())
    return "".join(char for char in folded if not unicodedata.combining(char))


@dataclass
class WorldMemory:
    places: dict = field(default_factory=dict)
    npcs: dict = field(default_factory=dict)
    facts: dict = field(default_factory=dict)

    @classmethod
    def from_dict(cls, raw: object, visited: list[str]) -> "WorldMemory":
        data = raw if isinstance(raw, dict) else {}
        world = cls()
        for name in visited:
            world.place(name)
        for record in cls._records(data.get("places"), 10000):
            label = clean(record.get("name"), 45)
            if not label:
                continue
            place = world.place(label)
            place["description"] = clean(record.get("description"), 180)
            for field_name in ("paths", "leads"):
                values = record.get(field_name)
                if isinstance(values, list):
                    place[field_name] = list(dict.fromkeys(
                        text for value in values if (text := clean(value, 80))
                    ))
        world.apply("", {"npcs": data.get("npcs"), "facts": data.get("facts")}, limit=10000)
        return world

    def to_dict(self) -> dict:
        return {"places": list(self.places.values()), "npcs": list(self.npcs.values()),
                "facts": list(self.facts.values())}

    def place(self, name: str) -> dict:
        return self.places.setdefault(key(name), {"name": name, "description": "", "paths": [], "leads": []})

    def travel(self, previous: str, current: str) -> None:
        origin, destination = self.place(previous), self.place(current)
        if key(previous) != key(current) and destination["name"] not in origin["paths"]:
            origin["paths"].append(destination["name"])

    @staticmethod
    def _records(value: object, limit: int):
        if isinstance(value, list):
            yield from (record for record in value[:limit] if isinstance(record, dict))

    def apply(self, location: str, payload: object, limit: int = 8) -> None:
        if not isinstance(payload, dict):
            return
        if location:
            place = self.place(location)
            description = clean(payload.get("place_description"), 180)
            if description and not place["description"]:
                place["description"] = description
            leads = payload.get("leads")
            if isinstance(leads, list):
                place["leads"] = list(dict.fromkeys(
                    text for value in leads[:6] if (text := clean(value, 80))
                ))
        for record in self._records(payload.get("npcs"), limit):
            name = clean(record.get("name"), 48)
            if not name:
                continue
            existing = self.npcs.pop(key(name), {"name": name})
            for field_name, length in (("role", 80), ("goal", 120), ("power", 60),
                                       ("location", 45), ("status", 120), ("knowledge", 140)):
                value = clean(record.get(field_name), length)
                if value:
                    existing[field_name] = value
            self.npcs[key(name)] = existing
        for record in self._records(payload.get("facts"), limit):
            label = clean(record.get("key"), 60)
            value = clean(record.get("value"), 180)
            if label and value:
                self.remember(label, value)

    def remember(self, label: str, value: str) -> None:
        self.facts.pop(key(label), None)
        self.facts[key(label)] = {"key": label, "value": value}

    def rename_npc(self, previous: str, current: str) -> None:
        if key(previous) == key(current):
            return
        record = self.npcs.pop(key(previous), None)
        if record:
            self.npcs[key(current)] = {**record, **self.npcs.get(key(current), {}), "name": current}

    def context(self, location: str, dialogue_with: str | None) -> str:
        current = self.place(location)
        nearby = {key(name) for name in current["paths"]}
        nearby.update(k for k, place in self.places.items() if current["name"] in place["paths"])
        names = {key(location), *nearby}
        local_npcs, other_npcs = [], []
        for npc in reversed(self.npcs.values()):
            target = local_npcs if (key(npc.get("location", "")) in names
                                    or key(npc["name"]) == key(dialogue_with or "")) else other_npcs
            target.append(npc)
        related = [place for k, place in self.places.items() if k in nearby][:6]
        snapshot = {
            "lieu": {**current, "paths": current["paths"][-12:]},
            "voisinage": [{**place, "paths": place["paths"][-6:]} for place in related],
            "autres_lieux_connus": [place["name"] for k, place in self.places.items() if k not in names][-16:],
            "pnj": local_npcs[:6] + other_npcs[:3],
            "faits": list(self.facts.values())[-12:],
        }
        return json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"))
