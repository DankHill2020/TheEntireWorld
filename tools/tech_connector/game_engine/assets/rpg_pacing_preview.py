"""Read-only RPG progression, encounter and reinforcement pacing schedules."""

import hashlib

from jsonschema import Draft202012Validator


def _int(low,high):
    return {"type":"integer","minimum":low,"maximum":high}


def _object(fields,required):
    return {"type":"object","properties":fields,"required":required,"additionalProperties":False}


RPG_PACING_SCHEMA = _object({
    "level_cap":_int(3,30),
    "xp_per_previous_level":_int(1,1000000),
    "first_cycle_fights":_int(3,16),
    "last_cycle_fights":_int(3,16),
    "turns_per_fight":_int(2,12),
    "party_size":_int(1,12),
    "seed":_int(0,2147483647),
    "equipment_tiers":{"type":"array","minItems":1,"maxItems":12,"items":_object({
        "level":_int(1,30),
        "name":{"type":"string","pattern":"^[A-Za-z][A-Za-z0-9 _-]{0,23}$"},
    },["level","name"])},
},["level_cap","xp_per_previous_level","first_cycle_fights","last_cycle_fights",
   "turns_per_fight","party_size","seed","equipment_tiers"])
_VALIDATOR = Draft202012Validator(RPG_PACING_SCHEMA)


def _draw(seed,cycle,lane,index,limit):
    # Stable across interpreter versions and independent of Python's random
    # global state. Each lane is separately keyed so changes stay local.
    data=f"{seed}/{cycle}/{lane}/{index}".encode("ascii")
    return int.from_bytes(hashlib.sha256(data).digest()[:4],"big")%limit


def _weights(seed,cycle,fights):
    # Vary the turning point and each local step of the wave. Scale both
    # arms to a common peak while preserving their strict slopes.
    margin=max(1,fights//4)
    peak=margin+_draw(seed,cycle,0,0,fights-2*margin)
    up=[0]
    down=[0]
    for i in range(peak):
        up.append(up[-1]+1+_draw(seed,cycle,1,i,21))
    for i in range(fights-peak-1):
        down.append(down[-1]+1+_draw(seed,cycle,2,i,21))
    # Common peak = product of the two endpoint totals. Keep integer
    # weights, so largest-remainder apportionment needs no float equality.
    pulse=[n*down[-1] for n in up]+[n*up[-1] for n in reversed(down[:-1])]
    peak_weight=up[-1]*down[-1]
    weights=[peak_weight+3*p for p in pulse]
    return peak,pulse,peak_weight,weights


def _allocate(total, minimums, weights):
    amount=total-sum(minimums)
    if amount<0:
        raise ValueError("The XP budget cannot support the requested encounter structure.")
    denom=sum(weights)
    shares=[divmod(amount*w,denom) for w in weights]
    result=[base+share for base,(share,_) in zip(minimums,shares)]
    left=total-sum(result)
    for i in sorted(range(len(result)),key=lambda i:(-shares[i][1],i))[:left]:
        result[i]+=1
    return result


def preview_rpg_pacing(spec):
    """Build seeded encounter, XP, equipment and reinforcement schedules without saving or running combat."""
    if error:=next(_VALIDATOR.iter_errors(spec),None):
        at=".".join(map(str,error.absolute_path)) or "spec"
        raise ValueError(f"Invalid RPG pacing input at {at}: {error.message}")
    cap,scale=int(spec["level_cap"]),int(spec["xp_per_previous_level"])
    first,last=int(spec["first_cycle_fights"]),int(spec["last_cycle_fights"])
    turns,party=int(spec["turns_per_fight"]),int(spec["party_size"])
    tiers=spec["equipment_tiers"]
    order=[row["level"] for row in tiers]
    if last<first:
        raise ValueError("The final cycle cannot have fewer encounters than the first.")
    if order!=sorted(set(order)) or order[0]!=1 or order[-1]>cap:
        raise ValueError("Equipment tiers must be unique, ascending and available from level 1 through the specified cap.")
    if len({row["name"].casefold() for row in tiers})!=len(tiers):
        raise ValueError("Use distinct equipment tier names.")

    def tier(level):
        return next(row["name"] for row in reversed(tiers) if row["level"]<=level)

    cycles=[]
    level_milestones=[{"level":1,"turn":0,"xp":0,"equipment_tier":tier(1),"party_actions":0}]
    seed=int(spec["seed"])
    next_turn,cumulative_xp=1,0
    for level in range(1,cap):
        fights=first+((last-first)*(level-1)+(cap-2)//2)//(cap-2)
        peak,pulse,height,weights=_weights(seed,level,fights)
        # Reserve enough integer budget for positive XP on every turn.
        # Two XP of separation between adjacent minima keeps the intended
        # peaks and valleys even if a remainder allocates one extra point.
        mins=[turns+2*(i if i<peak else fights-i-1) for i in range(fights)]
        mins[peak]=max(mins[peak-1],mins[peak+1])+2
        cycle_xp=level*scale
        allocations=_allocate(cycle_xp,mins,weights)
        baseline=1+3*(level-1)/(cap-2)
        current_tier=tier(level)
        begin_xp=cumulative_xp
        encounters=[]
        for i,amount in enumerate(allocations):
            first_turn=next_turn
            slot_weights=[2+_draw(seed,level,3+i,j,8)+min(j,turns-j-1) for j in range(turns)]
            spawn=_allocate(amount,[1]*turns,slot_weights)
            rows=[]
            for xp in spawn:
                cumulative_xp+=xp
                rows.append({"turn":next_turn,"reinforcement_xp_budget":xp,"cumulative_xp":cumulative_xp,
                             "equipment_tier":current_tier,"party_actions":party})
                next_turn+=1
            encounters.append({"fight":i+1,"start_turn":first_turn,"end_turn":next_turn-1,
                               "difficulty_intensity":round(baseline+pulse[i]/height,6),
                               "xp":amount,"xp_per_party_action":round(amount/(turns*party),6),
                               "equipment_tier":current_tier,"reinforcements":rows})
        cycles.append({"from_level":level,"to_level":level+1,"baseline":round(baseline,6),"peak_fight":peak+1,
                       "start_xp":begin_xp,"end_xp":cumulative_xp,"xp_to_advance":cycle_xp,
                       "encounter_count":fights,"encounters":encounters})
        level_milestones.append({"level":level+1,"turn":next_turn-1,"xp":cumulative_xp,
                                 "equipment_tier":tier(level+1),"party_actions":party*(next_turn-1)})
    return {"rpg_pacing_cycles":cycles,"milestones":level_milestones,"seed":seed,
            "total_turns":next_turn-1,"total_xp":cumulative_xp,
            "scope":"Difficulty is an authored intensity target. Reinforcement XP budgets are not a combat or enjoyment prediction."}
