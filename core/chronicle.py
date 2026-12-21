"""Durable chronology, separate from the short context supplied to the narrator."""
from collections import Counter
from dataclasses import dataclass, field
import re

from core.world import key


def snapshot(p):
    return (p.hp,p.mana,p.gold,p.location,Counter(p.inventory),set(p.spells),
            {key(n):v.get("score",0) for n,v in p.relations.items()},p.dialogue_with)


@dataclass
class Chronicle:
    nodes: list = field(default_factory=list)
    totals: Counter = field(default_factory=Counter)
    partial: bool = False
    last: dict = field(default_factory=dict,repr=False)

    def save(self):
        return dict(nodes=self.nodes,totals=dict(self.totals),partial=self.partial)

    @classmethod
    def load(cls, raw, history):
        if not isinstance(raw,dict):
            book = cls(partial=True)
            for entry in history:
                match = re.match(r"\[Tour (\d+)\] (.*)",entry)
                book.append(int(match[1]) if match else 1,"Archive",match[2] if match else entry,"")
            return book
        book = cls(partial=bool(raw.get("partial")),totals=Counter(raw.get("totals",{})))
        for node in raw.get("nodes",[]):
            if isinstance(node,dict) and isinstance(node.get("title"),str):
                book.nodes.append(node)
                for tag in node.get("tags",[]):
                    book.last[tag] = len(book.nodes)-1
        return book

    def append(self, turn, kind, title, place, details="", people=(), facts=()):
        tags = ([f"Lieu · {place}"] if place else [])
        tags += ["PNJ · "+n for n in people if n]
        tags += ["Fait · "+f for f in facts if f]
        tags = list(dict.fromkeys(tags))
        links = {}
        for tag in tags:
            previous = self.last.get(key(tag))
            if previous is not None and (not tag.startswith("Lieu") or previous<len(self.nodes)-1):
                links[tag] = previous
            self.last[key(tag)] = len(self.nodes)
        self.nodes.append(dict(turn=turn,kind=kind,title=title,place=place,details=details,
                               tags=[key(t) for t in tags],links=links))

    def record_turn(self,p,before,action,events,effects,after,opening=False):
        hp,mana,gold,place,items,spells,relations,npc = before
        now = Counter(p.inventory)
        changes = {name:info.get("score",0)-relations.get(key(name),0)
                   for name,info in p.relations.items()
                   if relations.get(key(name))!=info.get("score",0)}
        people = list(changes)
        for name in (npc,p.dialogue_with):
            if name:
                people.append(name)
        world = effects.get("world")
        facts = []
        if isinstance(world,dict):
            for field_name,label,target in (("npcs","name",people),("facts","key",facts)):
                rows = world.get(field_name)
                if isinstance(rows,list):
                    target.extend(row[label] for row in rows[:8] if isinstance(row,dict)
                                  and isinstance(row.get(label),str))
        moved = p.location!=place
        self.totals.update(actions=int(not after and not opening),journeys=int(moved),talk=int(bool(npc or p.dialogue_with)),
                           lost=max(0,hp-p.hp),healed=max(0,p.hp-hp),mana=max(0,mana-p.mana),
                           restored=max(0,p.mana-mana),earned=max(0,p.gold-gold),spent=max(0,gold-p.gold),
                           acquired=sum((now-items).values()),removed=sum((items-now).values()),
                           learned=len(set(p.spells)-spells),favor=sum(v>0 for v in changes.values()),
                           distrust=sum(v<0 for v in changes.values()))
        kind = "Suite" if after else "Voyage" if moved else "Dialogue" if npc or p.dialogue_with else "Choix"
        info = list(events)
        if moved:
            info.insert(0,f"{place} → {p.location}")
        info += [f"{n}  {v:+d}" for n,v in changes.items() if v]
        info += [f"Fait · {f}" for f in facts]
        if opening:
            kind,action = "Début","L’éveil"
        self.append(p.turn,kind,"Après le combat" if after else action,p.location,
                    "\n".join(info),people,facts)
        return self.nodes[-1]

    def battle(self,p,encounter,d,won):
        from core.combat import FALLEN_ANGEL
        boss = d.rank=="boss" or d.enemy_kind==FALLEN_ANGEL
        outcome = "Victoire" if won else "Défaite" if d.hp<=0 else "Fuite"
        lost = p.hp+d.metrics["healed"]-d.hp
        self.totals.update(d.metrics)
        self.totals.update(fights=1,wins=int(won),bosses=int(boss and won),
                           elites=int(won and d.rank=="elite"),defeats=int(d.hp<=0),
                           fled=int(not won and d.hp>0),dealt=d.max_enemy_hp-d.enemy_hp,
                           lost=lost,mana=p.mana-d.mana,flawless=int(won and not lost),
                           removed=len(p.inventory)-len(d.inventory))
        info = [f"{outcome} · {d.turn} tour(s) · {lost} PV perdus",
                f"{d.max_enemy_hp-d.enemy_hp} dégâts infligés",
                *[f"T{turn}  {message}" for turn,_,message in d.history]]
        self.append(p.turn,"Boss" if boss else "Combat",f"{outcome} · {encounter.name}",
                    p.location,"\n".join(info),[encounter.name])
