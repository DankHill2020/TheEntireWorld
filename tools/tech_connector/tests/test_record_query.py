import ast
import itertools
import json

from tech_connector.services.project_edit.source import record_query as rq
from tech_connector.services.project_edit.source.input_coverage import complete_body
from tech_connector.services.prompt.literal_function_probe import observe_literal_calls


def test_keyed_measurements_are_projected_independently():
    fn = ast.parse('def forecast(probes: list, altitude: float, span: int) -> tuple: pass').body[0]
    task = ("Each probe is (temperature, height, hour). "
            "Use a 24 hour circle. Return (local_hour, temperature).")
    meta = rq.catalog(fn, task)
    assert meta
    options = meta[-1]
    for mode, duplicate, window in itertools.product(
            options["operation for local_hour"][1:], options["duplicates"], options["window"]):
        decision = {k:v[0] for k,v in options.items()}
        decision.update({"index column":"height", "column for local_hour":"hour",
                         "operation for local_hour":mode, "column for temperature":"temperature",
                         "operation for temperature":"nearest upper tie", "duplicates":duplicate,
                         "window":window, "supported":True})
        plan = rq.bind(meta, decision)
        assert plan
        code = complete_body(fn, "", rq.emit(plan))
        for sample in rq.checks(fn, plan, task):
            row, = observe_literal_calls(code, fn.name, [sample["example"]], check_types=True)
            assert row.observed == sample["expected"], (mode, duplicate, window, sample, row)


def test_abstentions_never_erase_other_choices_or_count_as_support():
    options = {"axis":["height", "depth"], "invalid":["raise", "skip", "unsupported"]}
    read = {"axis":"depth", "invalid":"unsupported"}
    def choose(questions):
        assert questions == {"invalid":options["invalid"]}
        return {"axis":"height","invalid":"raise"}
    assert rq.resolve_choices(options, read, read, choose) == {"axis":"depth", "invalid":"raise"}
    assert rq.resolve_choices(options, read, read, lambda _: read) is None


def test_independent_coordinate_never_inherits_a_measurement_period():
    task = "Each probe is (hour, depth). Use a 24 hour circle. Return (depth, clock)."
    fn = ast.parse("def tide(probes: list, height: float) -> tuple: pass").body[0]

    def read(_, packet, schema):
        choices = json.loads(packet)["available choices"]
        result = {k:v[0] for k,v in choices.items()}
        if "index column" in result:
            result.update({"index column":"depth", "column for depth":"depth", "column for clock":"hour"})
        else:
            assert "effective coordinate" not in choices["operation for clock"]
            assert not any("linear" in m for m in choices["operation for depth"])
            result["operation for clock"] = "cyclic linear period 24 half positive"
        return {**result, "supported":True}

    plan = rq.interpret(fn, task, read, lambda _: None)
    assert rq.evaluate(plan, {"probes":[(23,48),(1,56)], "height":52}) == (52,0)
    assert rq.evaluate(plan, {"probes":[(23,-56),(1,-48)], "height":-52}) == (-52,0)
    meta = rq.catalog(fn, task)
    invalid = {k:v[0] for k,v in meta[-1].items()}
    invalid.update({"supported":True, "operation for depth":"cyclic linear period 24 half positive"})
    assert not rq.bind(meta, invalid)


def test_nonuniform_price_bands_and_missing_decision():
    task = "A tier is (price, amount). Return (amount, cost)."
    fn = ast.parse("def quote(tiers: list, volume: int) -> tuple: pass").body[0]
    meta = rq.catalog(fn, task)
    ops = {k:v[0] for k,v in meta[-1].items()}
    assert not rq.bind(meta, ops)
    ops.update({"index column":"amount", "column for amount":"amount",
                "operation for cost":"lower", "outside bounds":"error", "supported":True})
    plan = rq.bind(meta, ops)
    args = dict(tiers=[(5,9), (20,1), (10,4)], volume=8)
    assert rq.evaluate(plan, args) == (8, 10)
    ops["operation for cost"] = "invalid"
    assert not rq.bind(meta, ops)
