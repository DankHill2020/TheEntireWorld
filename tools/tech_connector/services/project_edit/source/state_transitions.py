"""Data-only transition tables for independent keyed histories.

Model choices bind source columns and decide effects. The compiler maintains
a public value and a private clock separately. Check the emitted one-pass
loop against per-key histories before handing anything back to the writer.
"""
from __future__ import annotations

import ast
import itertools
import re

from .tuple_contracts import row_shapes
from .input_coverage import complete_body
from ...prompt.literal_function_probe import observe_literal_calls
from ...prompt.planning_window_service import choose_fields as _pick, confirm_effects


def scheduled_counter(fn, request, infer):
    """Bind a bounded counter with two independent sources of transitions."""
    from .tuple_contracts import scalar_stream
    from ...prompt.request_evidence import temporal_roles
    kinds = scalar_stream(fn,request)
    if not kinds or not re.search(r"\b(?:timestamps?|ticks?|time[ -]steps?|seconds?)\b",request,re.I):
        return
    source, = kinds
    args = fn.args.posonlyargs+fn.args.args
    numbers = [p.arg for p in args if p.annotation.id=="int"]
    if (kinds[source]!="integer" or len(numbers)!=2 or len(args)!=3
            or not isinstance(fn.returns,ast.Name) or fn.returns.id!="list"
            or any(p.arg in ("_count","_deadline","_position","_instant","_result","enumerate",
                             "ValueError","min","max") for p in args)):
        return
    context = {"request":request,"interface":ast.unparse(fn).splitlines()[0],"times":source}
    duration = temporal_roles(request,numbers).get("duration")
    policy = _pick(infer,"Can this task be expressed as a bounded integer counter with a "
        "regular timer, processing sorted input instants and returning positions or times? "
        "Select other for unsupported behavior or missing rules. Distinguish the scheduled "
        "change on each expiry from the change on an allowed input.",context,
        {"output":["accepted positions","rejected positions","accepted times","rejected times","other"],
         "period":[duration] if duration else numbers, "initial":["empty","full","other"],
         "accept when":["positive","below capacity","always","other"],
         "on acceptance":["decrement","increment","empty","fill","other"],
         "scheduled action":["increment","decrement","fill","empty","other"],
         "nonpositive parameters":["raise ValueError","return empty","other"]})
    if "other" in policy.values():
        return
    policy["capacity"] = next(n for n in numbers if n != policy["period"])
    options = {"after acceptance":["start if idle","restart","preserve","other"],
               "after rejection":["preserve","restart","start if idle","other"],
               "after expiry":["stop at capacity","stop at zero","stop immediately","other"],
               "deadline equals input":["expire first","input first","other"]}
    if re.search(r"\bbefore (?:each |an? |the )?(?:event|input|arrival)\b",request,re.I):
        options["deadline equals input"] = ["expire first"]
    clock = _pick(infer,"Choose the timer transitions required by the original request. Preserve "
        "means do not start or change a timer. Starting only if idle leaves an existing timer "
        "alone. After expiry select when the recurring schedule must end.",context,options)
    if "other" in clock.values():
        return
    policy.update(clock,source=source)
    if not counter_possible(policy):
        choices = [test for test in ("positive","below capacity","always")
                   if counter_possible(dict(policy,**{"accept when":test}))]
        if not choices:
            return
        policy.update(_pick(infer,"Previous condition cannot reach a changing state from the initial "
            "state or tries to consume an unavailable unit. Choose when the requested action is "
            "possible. Choose other if the transition or initial state is wrong.",
            dict(context,proposed=policy),{"accept when":[*choices,"other"]}))
        if policy["accept when"]=="other":
            return
    return counter_checks(fn,request,policy)


def counter_possible(p):
    """A blocked initial transition and no other producer leave the entire stream inert."""
    test = p["accept when"]
    full = p["initial"]=="full"
    blocked = (test=="below capacity" and full) or (test=="positive" and not full)
    if blocked and p["after rejection"]=="preserve":
        return False
    if p["on acceptance"]=="decrement" and test!="positive":
        return False
    if p["on acceptance"]=="increment" and test!="below capacity":
        return False
    return True


def counter_code(p):
    size,period = p["capacity"],p["period"]
    changes = {"increment":f"min({size}, _count + 1)","decrement":"max(0, _count - 1)",
               "fill":size,"empty":"0"}
    condition = {"positive":"_count > 0","below capacity":f"_count < {size}","always":"True"}
    stop = {"stop at capacity":f"_count == {size}","stop at zero":"_count == 0",
            "stop immediately":"True"}
    comparison = "<=" if p["deadline equals input"]=="expire first" else "<"
    reject = "return []" if p["nonpositive parameters"]=="return empty" else "raise ValueError('Expected positive parameters')"
    lines = [f"if {period} <= 0 or {size} <= 0:", "    "+reject,
             "_result = []","_count = "+(size if p["initial"]=="full" else "0"),"_deadline = None",
             f"for _position, _instant in enumerate({p['source']}):",
             f"    while _deadline is not None and _deadline {comparison} _instant:",
             "        _count = "+changes[p["scheduled action"]],
             "        if "+stop[p["after expiry"]]+":", "            _deadline = None",
             "        else:", "            _deadline += "+period,
             "    if "+condition[p["accept when"]]+":"]
    for valid,mode in [(True,"after acceptance"),(False,"after rejection")]:
        actions = []
        if valid:
            actions.append("_count = "+changes[p["on acceptance"]])
        if valid == p["output"].startswith("accepted"):
            actions.append("_result.append("+("_position" if p["output"].endswith("positions") else "_instant")+")")
        if p[mode]=="restart":
            actions.append("_deadline = _instant + "+period)
        elif p[mode]=="start if idle":
            actions.extend(["if _deadline is None:","    _deadline = _instant + "+period])
        if actions and not valid:
            lines.append("    else:")
        lines.extend("        "+action for action in actions)
    return "\n".join(lines+["return _result"])


def _clock_trace(p, times, interval, capacity):
    """Reference semantics using elapsed ticks and remaining time, no absolute deadline."""
    if min(interval,capacity)<=0:
        return "ValueError" if p["nonpositive parameters"]=="raise ValueError" else "[]"
    count = capacity if p["initial"]=="full" else 0
    remaining = None
    result = []
    def apply(action):
        return {"fill":capacity,"empty":0,"increment":min(capacity,count+1),
                "decrement":max(0,count-1)}[action]
    previous = times[0] if times else 0
    for i,now in enumerate(times):
        if remaining is not None:
            remaining -= now-previous
            while remaining < 0 or (remaining==0 and p["deadline equals input"]=="expire first"):
                count = apply(p["scheduled action"])
                if p["after expiry"] in ("stop immediately", "stop at capacity" if count==capacity else "",
                                          "stop at zero" if count==0 else ""):
                    remaining = None
                    break
                remaining += interval
        previous = now
        allowed = {"positive":count!=0,"below capacity":count!=capacity,"always":True}[p["accept when"]]
        if allowed:
            count = apply(p["on acceptance"])
        mode = p["after acceptance" if allowed else "after rejection"]
        if mode=="restart" or (remaining is None and mode=="start if idle"):
            remaining = interval
        if allowed==p["output"].startswith("accepted"):
            result.append(now if p["output"].endswith("times") else i)
    return repr(result)


def counter_checks(fn,request,p):
    code = complete_body(fn,"",counter_code(p))
    examples = []
    for times,period,capacity in [([],1,1),([2,2,3,4,4,5,9,9],2,2),
                                  ([0,3,4,10,11],3,1),([1,1,1,1,8,8,8,9],2,3),
                                  ([5,7,10,13,14],4,2),([],0,1),([0],1,-1)]:
        args = {p["period"]:period,p["capacity"]:capacity,p["source"]:times}
        call = fn.name+repr(tuple(args[a.arg] for a in fn.args.posonlyargs+fn.args.args))
        examples.append(dict(clause=request,example=call,expected=_clock_trace(p,times,period,capacity)))
    rows = observe_literal_calls(code,fn.name,[x["example"] for x in examples],check_types=True)
    if [x.observed for x in rows] != [x["expected"] for x in examples]:
        raise ValueError("Absolute and relative time calculations disagree")
    return code,examples,p


def interval_projection(infer, context):
    """Distinguish elapsed duration from sample counts and sampling from end of time."""
    options = {"delay":["duration","duration minus one","no delay","other"],
               "end exactly at due time":["include","exclude","other"],
               "unfinished interval":["allow later outputs","stop at last observation","other"],
               "emit":["due time once","start time once","other"]}
    descriptions = {"duration":"after a full interval has elapsed from onset",
                    "duration minus one":"on the Nth sample counting onset as sample one",
                    "no delay":"immediately at onset", "include":"a tied expiry still qualifies",
                    "exclude":"a tied expiry cancels the result",
                    "allow later outputs":"a pending result may mature beyond the data",
                    "stop at last observation":"nothing can mature beyond the data",
                    "due time once":"return the qualification timestamp",
                    "start time once":"return the onset timestamp",
                    "other":"cannot represent this behavior"}
    window = _pick(infer,"Choose how to project maximal uninterrupted TRUE intervals. "
        "Elapsed time starts at zero. Count the initial sample only for inclusive sample counts. "
        "Determine whether an input ending also ends the clock, independently of a false signal. "
        "Choose other when unsupported.", dict(context,meanings=descriptions),options)
    if "other" in window.values():
        return
    from ...prompt.request_evidence import temporal_evidence
    statements = temporal_evidence(context["request"])
    grounded = {}
    for name,kind in (("end exactly at due time","equality"),("unfinished interval","horizon")):
        if scope := statements.get(kind):
            grounded[name] = scope
    if grounded:
        answers = _pick(infer,"Resolve each question using its own cited instruction. "
            "Full request supplies context. For a tied end, include means keep the output, "
            "exclude means do not produce it. For an open interval, decide whether output "
            "can still occur beyond the input horizon.",dict(context,evidence=grounded),
            {k:options[k] for k in grounded})
        window.update(answers)
    remaining = {k:v for k,v in options.items() if k not in grounded}
    window.update(confirm_effects(infer, context,remaining,descriptions,{k:window[k] for k in remaining}))
    if "other" not in window.values():
        return window


def membership_history(fn, request, infer):
    """Compose binary membership changes, a relation and an interval projection."""
    from ...prompt.planning_window_service import distinct_bindings
    rows = row_shapes(fn,request) if fn else {}
    if (len(rows)!=1 or fn.args.defaults or fn.args.kwonlyargs or fn.args.vararg or fn.args.kwarg
            or not isinstance(fn.returns,ast.Name) or fn.returns.id!="list"):
        return
    (source,fields), = rows.items()
    params = fn.args.posonlyargs+fn.args.args
    if (len(fields)!=4 or len(params)!=2 or any(a.arg.startswith("_tc_") or a.arg in
            ("sorted","len","set","bool","ValueError") for a in params)):
        return
    param, = [a for a in params if a.arg!=source]
    if not isinstance(param.annotation,ast.Name) or param.annotation.id!="int":
        return
    context = dict(request=request,columns=fields,parameter=param.arg)
    # Categorical labels must be grounded in a declared pair, never generated names.
    pairs = re.findall(r"""\b(?:[a-zA-Z_]\w*s)\s+['"]?([A-Z][\w-]*)['"]?\s+and\s+['"]?([A-Z][\w-]*)['"]?(?=[.,;\s]|$)""",request)
    if len(pairs)!=1 or pairs[0][0]==pairs[0][1]:
        return
    context["groups"] = pairs[0]
    roles = distinct_bindings(dict.fromkeys(["time","group","member","switch"],fields),
        lambda open_roles,fixed,prior:_pick(infer,"Assign input columns to distinct roles. "
            "The switch is the Boolean field controlling membership.",dict(context,fixed=fixed),open_roles))
    if not roles:
        return
    context["roles"] = roles
    updates = _pick(infer,"Choose set membership semantics. Evaluate the relation on the "
        "entire current groups, independent of traversal. Different representatives means "
        "some member of one differs from some member of the other. Choose other if additional "
        "conditions or operations are needed.",context,{
            "true":["add","discard","other"],"false":["add","discard","other"],
            "timestamp order":["increasing","other"],"equal times":["arrival","reverse arrival","other"],
            "observe":["after batch","other"],
            "relation":["both nonempty","either nonempty","neither nonempty","different representatives",
                        "common member","identical groups","first only","second only","other"]})
    if "other" in updates.values() or updates["true"]==updates["false"]:
        return
    window = interval_projection(infer,context)
    if not window:
        return
    p = dict(source=source,duration=param.arg,groups=pairs[0],
             offsets={k:fields.index(v) for k,v in roles.items()},**updates,**window)
    return _interval_checks(fn,request,p)


def _interval_body(p):
    # Build a sparse signal first, then project spans independently of batch boundaries.
    tests = {"both nonempty":"bool(_tc_a and _tc_b)", "either nonempty":"bool(_tc_a or _tc_b)",
        "neither nonempty":"not (_tc_a or _tc_b)",
        "different representatives":"bool(_tc_a and _tc_b and len(_tc_a | _tc_b)>1)",
        "common member":"bool(_tc_a & _tc_b)", "identical groups":"_tc_a == _tc_b",
        "first only":"bool(_tc_a and not _tc_b)", "second only":"bool(_tc_b and not _tc_a)"}
    output = ["_tc_batches = {}",f"for _tc_row in {p['source']}:",
              f"    _tc_t = _tc_row[{p['offsets']['time']}]",
              "    if _tc_t not in _tc_batches:", "        _tc_batches[_tc_t] = []",
              "    _tc_batches[_tc_t].append(_tc_row)", "_tc_a = set()", "_tc_b = set()",
              "_tc_output = []", "_tc_begin = None", "for _tc_t in sorted(_tc_batches):"]
    records = "_tc_batches[_tc_t]" + ("[::-1]" if p["equal times"]=="reverse arrival" else "")
    output.append(f"    for _tc_row in {records}:")
    for name,group in zip(("_tc_a","_tc_b"),p["groups"]):
        output += [f"        if _tc_row[{p['offsets']['group']}] == {group!r}:",
                   f"            if _tc_row[{p['offsets']['switch']}]:",
                   f"                {name}.{p['true']}(_tc_row[{p['offsets']['member']}])",
                   "            else:",
                   f"                {name}.{p['false']}(_tc_row[{p['offsets']['member']}])"]
    bound = "<=" if p["end exactly at due time"]=="include" else "<"
    delay = {"duration":p["duration"],"duration minus one":p["duration"]+" - 1","no delay":"0"}[p["delay"]]
    measure = "_tc_due" if p["emit"]=="due time once" else "_tc_begin"
    output += ["    if "+tests[p["relation"]]+":", "        if _tc_begin is None:",
               "            _tc_begin = _tc_t", "            _tc_due = _tc_t + "+delay,
               "    elif _tc_begin is not None:", f"        if _tc_due {bound} _tc_t:",
               f"            _tc_output.append({measure})","        _tc_begin = None"]
    final = "if _tc_begin is not None"
    if p["unfinished interval"]=="stop at last observation":
        final += " and _tc_due <= _tc_t"
    return "\n".join([*output,final+":",f"    _tc_output.append({measure})","return _tc_output"])


def _sample_signal(events, duration, p):
    """Independent dense sampling on small finite histories."""
    if not events:
        return []
    active = {k:{} for k in p["groups"]}
    start = min(r[0] for r in events)
    end = max(r[0] for r in events)
    delay = {"duration":duration, "duration minus one":duration-1, "no delay":0}[p["delay"]]
    limit = end + (delay if p["unfinished interval"]=="allow later outputs" else 0)
    history = []
    for t in range(start,limit+1):
        for when,group,value,switch in (events if p["equal times"]=="arrival" else reversed(events)):
            if when==t:
                active[group][value] = (p["true"]=="add")==switch
        a,b = ([x for x,yes in g.items() if yes] for g in active.values())
        signal = {"both nonempty":a and b, "either nonempty":a or b, "neither nonempty":not (a or b),
                  "different representatives":any(x!=y for x in a for y in b),
                  "common member":any(x in b for x in a),
                  "identical groups":sorted(a)==sorted(b), "first only":a and not b,
                  "second only":b and not a}[p["relation"]]
        history.append(bool(signal))
    result = []
    for i,on in enumerate(history):
        if not on or (i and history[i-1]) or i+delay>=len(history):
            continue
        count = delay + int(p["end exactly at due time"]=="exclude")
        if all(history[i:i+count]):
            result.append(start+i+(delay if p["emit"]=="due time once" else 0))
    return result


def _interval_checks(fn,request,p):
    code = complete_body(fn,"",_interval_body(p))
    a,b = p["groups"]
    on = p["true"]=="add"
    histories = [[],[(4,a,1,on)],[(0,b,1,on),(0,a,1,on),(3,a,2,on)],
                 [(3,b,1,on),(2,a,1,on),(3,b,1,not on),(3,b,2,on),(4,a,1,on)]]
    for t in (1,2,3):
        histories.append([(t,b,2,not on),(0,b,2,on),(0,a,1,on),(5,b,3,on)])
        histories.append([(0,b,2,on),(0,a,1,on),(t,b,2,not on),(t,b,2,on)])
    checks = []
    order = [list(p["offsets"].values()).index(i) for i in range(4)]
    for events in histories:
        rows = [tuple(r[i] for i in order) for r in events]
        args = {p["source"]:rows,p["duration"]:2}
        call = fn.name+repr(tuple(args[a.arg] for a in fn.args.posonlyargs+fn.args.args))
        checks.append(dict(clause=request,example=call,expected=repr(_sample_signal(events,2,p))))
    rows = observe_literal_calls(code,fn.name,[x["example"] for x in checks],check_types=True)
    if [x.observed for x in rows]!=[x["expected"] for x in checks]:
        raise ValueError("Sparse intervals and dense observations disagree")
    return code,checks,p


def _labels(request):
    """Use only a declared choice list. Do not mine verbs from the instructions."""
    identifier = r"""['"]?[a-zA-Z_]\w*['"]?"""
    found = re.findall(
        rf"(?:\)\s*[:,–-]|\b(?:operations?|actions?|commands?|kinds?|types?|tags?)\s+(?:is|are|can be))"
        rf"\s*({identifier}(?:\s*,\s*{identifier})*?,?\s+or\s+{identifier})(?=\s*[.;\n]|$)", request, re.I)
    if len(found) != 1:
        return ()
    labels = tuple(re.findall(r"[a-zA-Z_]\w*", re.sub(r"\s+or\s+", ",", found[0], flags=re.I)))
    return labels if len(set(labels)) == len(labels) else ()


def interpret(fn, request, infer):
    """Choose this family only for closed, tagged, time-ordered map projections."""
    if (not isinstance(fn, ast.FunctionDef) or fn.args.defaults or fn.args.kwonlyargs
            or fn.args.vararg or fn.args.kwarg or not isinstance(fn.returns, ast.Name)
            or fn.returns.id != "dict"):
        return
    labels = _labels(request)
    rows = row_shapes(fn, request)
    if len(labels) < 2 or len(rows) != 1:
        return
    (stream, columns), = rows.items()
    args = fn.args.posonlyargs + fn.args.args
    numbers = [a.arg for a in args if isinstance(a.annotation, ast.Name) and a.annotation.id == "int"]
    if (len(columns) < 3 or len(args) != len(numbers) + 1 or len(numbers) > 2
            or any(a.arg.startswith("_tc_") or a.arg == "sorted" for a in args)):
        return
    packet = dict(request=request, columns=columns, tags=labels, parameters=numbers)
    fields = dict(result_key_column=columns, command_column=columns, timestamp_column=columns,
                  include_through=[*numbers, "unbounded"], expire_after=[*numbers, "never"],
                  replay=["ascending time, stable", "input order", "unsupported"],
                  result=["per key scalar from a record", "other"])
    from ...prompt.request_evidence import traversal_order
    ordering = {"chronological": "ascending time, stable", "source": "input order"}.get(traversal_order(request))
    if ordering:
        del fields["replay"]
        packet["traversal"] = ordering
    from ...prompt.planning_window_service import distinct_bindings
    if len(numbers) == 2:
        fields["include_through"] = fields["expire_after"] = numbers

    from ...prompt.request_evidence import temporal_roles
    times = temporal_roles(request, numbers)
    for kind, field in (("instant", "include_through"), ("duration", "expire_after")):
        if kind in times:
            fields[field] = [times[kind]]

    def choose(open_roles, fixed, prior):
        return _pick(infer, "Bind each input to a distinct role. Use other if this is not "
                     "an independent tagged history per key producing a dictionary of values. "
                     "include_through is an absolute snapshot time. expire_after is a duration.",
                     {**packet, "fixed": fixed, "invalid_duplicates": prior}, open_roles)
    choice = distinct_bindings(fields, choose)
    if not choice:
        raise ValueError("Conflicting history roles")
    if ordering:
        choice["replay"] = ordering
    if choice["replay"] == "unsupported" or choice["result"] == "other":
        return
    keys = [columns.index(choice[role]) for role in list(fields)[:3]]
    if len(set(keys)) != 3 or not set(numbers) <= {choice["include_through"], choice["expire_after"]}:
        raise ValueError("Conflicting history bindings")
    cutoff = choice["include_through"] if choice["include_through"] in numbers else None
    ttl = choice["expire_after"] if choice["expire_after"] in numbers else None
    packet["roles"] = choice
    # Select atomic mutations, not independent flags which could contradict
    # one another. Use the same vocabulary for every declared command.
    menu = {
        "delete": ("remain absent", "remove", False),
        "ignore": ("remain absent", "preserve", False),
    }
    descriptions = {
        "delete": "clear the entry entirely",
        "ignore": "leave all state unchanged",
        "greater than": "still valid at equality",
        "greater than or equal": "expired at equality",
    }
    if ttl:
        menu["refresh only"] = ("remain absent", "preserve", True)
        descriptions["refresh only"] = "extend validity of existing entry without changing its value"
    from ...prompt.request_evidence import mapped_value, lower_bound_test
    projected = mapped_value(request, columns)
    for i, name in enumerate(columns):
        if projected and name != projected:
            continue
        for verb, create, update, meaning in [
            ("insert", i, "preserve", "create only if missing"),
            ("replace", i, i, "create or overwrite"),
            ("update", "remain absent", i, "overwrite only if present"),
        ]:
            action = f"{verb} with {name}"
            menu[action] = (create, update, update == i)
            descriptions[action] = meaning + " using incoming " + name
            if ttl and update == i:
                menu[action + " retaining age"] = (create, update, False)
                descriptions[action + " retaining age"] = descriptions[action] + " without resetting age"
    menu["unsupported"] = None
    descriptions["unsupported"] = "requires other computation"
    decisions = {label: list(menu) for label in labels}
    boundary = lower_bound_test(request, ttl) if ttl else None
    if ttl and not boundary:
        decisions["expire_if_gap"] = ["greater than", "greater than or equal"]
    packet["projection"] = projected
    packet["boundary"] = boundary
    effects = _pick(infer, "Choose a single atomic operation for each command. The stored "
                    "value is the requested public result. Writes reset age unless stated otherwise. "
                    "Insert leaves an existing entry alone. Replace also creates a missing entry. "
                    "Update requires an existing entry.", packet, decisions)
    effects = confirm_effects(infer, packet, decisions, descriptions, effects)
    if "unsupported" in effects.values():
        return
    rules = {tag: menu[effects[tag]] for tag in labels}
    plan = dict(stream=stream, columns=columns, key=keys[0], tag=keys[1], timestamp=keys[2],
                ordered=choice["replay"] != "input order", cutoff=cutoff, ttl=ttl, rules=rules,
                inclusive=(boundary or effects.get("expire_if_gap")) == "greater than or equal")
    return (*_checks(fn, plan, request), plan)


def _emit(p):
    source = p["stream"]
    if p["ordered"]:
        source = f"sorted({source}, key=lambda row: row[{p['timestamp']}])"
    lines = ["_tc_state = {}", f"for _tc_row in {source}:",
             f"    _tc_key = _tc_row[{p['key']}]", f"    _tc_time = _tc_row[{p['timestamp']}]"]
    if p["cutoff"]:
        lines += [f"    if _tc_time > {p['cutoff']}:", "        continue"]
    if p["ttl"]:
        expired = ">=" if p["inclusive"] else ">"
        lines += [f"    if _tc_key in _tc_state and _tc_time - _tc_state[_tc_key][1] {expired} {p['ttl']}:",
                  "        del _tc_state[_tc_key]"]
    for command, (create, update, refresh) in p["rules"].items():
        lines.append(f"    if _tc_row[{p['tag']}] == {command!r}:")
        lines.append("        if _tc_key not in _tc_state:")
        lines.append("            continue" if type(create) is not int else
                     f"            _tc_state[_tc_key] = (_tc_row[{create}], _tc_time)")
        if update == "remove":
            lines.extend(["        else:", "            del _tc_state[_tc_key]"])
        elif type(update) is int or refresh:
            value = "_tc_state[_tc_key][0]" if update == "preserve" else f"_tc_row[{update}]"
            when = "_tc_time" if refresh else "_tc_state[_tc_key][1]"
            lines.extend(["        else:", f"            _tc_state[_tc_key] = ({value}, {when})"])
        lines.append("        continue")
    guard = ""
    if p["ttl"] and p["cutoff"]:
        live = "<" if p["inclusive"] else "<="
        guard = f" if {p['cutoff']} - pair[1] {live} {p['ttl']}"
    lines.append("return {key: pair[0] for key, pair in _tc_state.items()" + guard + "}")
    return "\n".join(lines)


def _history(p, rows, horizon, duration):
    """Evaluate one key at a time using absolute deadlines, with input index as tie-break."""
    grouped = {}
    for index, row in enumerate(rows):
        when = row[p["timestamp"]]
        if not p["cutoff"] or when <= horizon:
            grouped.setdefault(row[p["key"]], []).append((when, index, row))
    result = {}
    for key, history in grouped.items():
        source = None
        deadline = None

        def expired(moment):
            return deadline is not None and (moment > deadline or (p["inclusive"] and moment == deadline))

        for when, _, row in sorted(history) if p["ordered"] else history:
            if expired(when):
                source = None
            insert, change, renew = p["rules"][row[p["tag"]]]
            effect = insert if source is None else change
            if effect in ("remove", "remain absent"):
                source = deadline = None
                continue
            if p["ttl"] and (source is None or renew):
                deadline = when + duration
            if effect != "preserve":
                source = (row, effect)
        if source is not None and not (p["cutoff"] and expired(horizon)):
            result[key] = source[0][source[1]]
    return result


def _checks(fn, p, request):
    code = complete_body(fn, "", _emit(p))
    calls = {}
    tags = list(p["rules"])

    def add(events, horizon=8, duration=4):
        rows = []
        for index, (at, key, tag) in enumerate(events):
            row = [index + 20] * len(p["columns"])
            row[p["key"]], row[p["timestamp"]], row[p["tag"]] = key, at, tag
            rows.append(tuple(row))
        args = {p["stream"]: rows, p["cutoff"]: horizon, p["ttl"]: duration}
        call = fn.name + repr(tuple(args[a.arg] for a in fn.args.posonlyargs + fn.args.args))
        calls[call] = _history(p, rows, horizon, duration)

    add([(7, "a", tags[1]), (5, "a", tags[0]), (9, "b", tags[0]), (6, "b", tags[-1])])
    add([])
    for a, b in itertools.product(tags, repeat=2):
        for gap in (0, 3, 4, 5):
            add([(7-gap, "k", a), (7, "k", b)])
        add([(4, "k", a), (8, "m", b)])
    if not any(calls.values()):
        raise ValueError("No reachable nonempty history")
    probes = []
    observed = observe_literal_calls(code, fn.name, list(calls), check_types=True)
    if len(observed) != len(calls):
        raise ValueError("Incomplete transition trace")
    for evidence, (call, expected) in zip(observed, calls.items()):
        if ast.literal_eval(evidence.observed) != expected:
            raise ValueError("Independent history and transition loop disagree")
        probes.append(dict(example=call, expected=repr(expected), clause=request))
    return code, probes

