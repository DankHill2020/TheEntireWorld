"""Paired wording robustness tasks with identical independent behavior graders."""
from dataclasses import replace
from .models import BenchmarkCase


ROUGH_PROMPTS = {
    "game_multifile_cooldowns": (
        "ability cooldowns are wonky pls fix gameplay/cooldowns.py + gameplay/abilities.py only. "
        "keep remaining_ticks(ready_tick, current_tick) and ready_abilities(cooldowns, current_tick). "
        "ticks gotta be nonnegative whole ints, bool doesnt count, bad ticks -> ValueError. "
        "remaining_ticks is max(0, ready_tick - current_tick). cooldowns is an ordered map "
        "ability name -> ready tick. return a tuple of the ready names (remaining ticks 0) "
        "in their original order, dont sort or mutate the map. use the imported remaining_ticks "
        "for every entry, not copied maths. check current_tick even for an empty map and "
        "check bad later entries even after a ready one. useful type hints + :param and :return: docs pls."
    ),
    "game_multifile_asset_dependencies": (
        "fix asset publishing in assets/dependencies.py and assets/publish.py only pls. "
        "dependency_order(graph, roots) gets a map asset -> ordered deps and ordered roots, "
        "give a tuple of reachable stuff once, depth first with deps BEFORE their owner, "
        "keep root and dep order. missing keys are real leaf assets, dont skip them. "
        "reachable loops -> ValueError but ignore loops we never reach. dont mutate graph "
        "or roots and generator roots should work. build_bundle(graph, roots, excluded=()) "
        "calls the imported dependency_order then removes excluded names from the FULL "
        "result and returns a list. dont exclude stuff before traversal and dont hide cycles. "
        "keep both public names, add good type hints and :param / :return: docs."
    ),
    "debug_pipeline_falsey_step_result": (
        "hey fix pipeline/results.py only pls. nodes returning 0 arent missing!! "
        "keep record_step(results, node_name, value). prev results is a map. give me a NEW dict "
        "with that name + value, leave the old map and value alone. false / 0 / empty text / "
        "empty tuple / empty dict are all legit, only None is missing (ValueError). "
        "trim spaces off names; blank or just spaces should ValueError. if the trimmed name "
        "is already there KeyError, dont overwrite it. also proper type hints and helpful "
        "docstring with :param results:, :param node_name:, :param value:, :return:."
    ),
    "game_multifile_damage": (
        "combat damage is busted can u fix game/combat.py + game/replay.py only. "
        "keep names apply_hit and simulate_hits. apply_hit(health, damage, armor=0) should do "
        "max(0, health - max(0, damage - armor)). those 3 inputs gotta be nonnegative ints "
        "(bool doesnt count), ValueError for bad ones. dont change DEFAULT_HEALTH. "
        "simulate_hits(health, hits) takes damage/armor pairs, in order update health for "
        "each one and give back a tuple of health AFTER EACH hit, not the starting number. "
        "check starting health even when no hits. messed up pairs or damage/armor -> ValueError, "
        "even on later hits after dead. dont mutate inputs, generators only go thru once. "
        "use the imported combat helper in replay dont copy paste its maths. type hints + "
        "useful :param and :return: docs too pls."
    ),
}


INTERMEDIATE_PROMPTS = {
    "game_multifile_cooldowns": (
        "Please repair gameplay/cooldowns.py and gameplay/abilities.py only. Keep "
        "remaining_ticks(ready_tick, current_tick) and ready_abilities(cooldowns, "
        "current_tick). Tick values must be nonnegative integers, excluding bool; "
        "invalid ticks raise ValueError. remaining_ticks returns max(0, ready_tick "
        "- current_tick). cooldowns is an ordered mapping from ability name to ready "
        "tick. Return ready names as a tuple in input order without sorting or "
        "mutation. Use the imported remaining_ticks for every entry. Validate "
        "current_tick for empty mappings and validate later entries after a ready "
        "one. Add useful type hints and :param/:return: documentation."
    ),
    "game_multifile_asset_dependencies": (
        "Repair assets/dependencies.py and assets/publish.py only. "
        "dependency_order(graph, roots) receives an asset-to-ordered-dependencies "
        "mapping and ordered roots. Return each reachable asset once in depth-first "
        "dependency-before-owner order, preserving root and dependency order. Missing "
        "keys are leaf assets. Raise ValueError for reachable cycles but ignore "
        "unreachable cycles. Do not mutate inputs and support generator roots. "
        "build_bundle(graph, roots, excluded=()) must call the imported "
        "dependency_order, then filter excluded names from the complete traversal and "
        "return a list. Do not pre-filter traversal or hide cycles. Preserve both "
        "public names and add useful type hints and :param/:return: documentation."
    ),
    "debug_pipeline_falsey_step_result": (
        "Repair pipeline/results.py only. Keep record_step(results, node_name, value). "
        "Return a new dict containing the prior mapping plus the new entry, without "
        "mutating the mapping or value. False, 0, empty text, empty tuple, and empty "
        "dict are valid; only None raises ValueError. Strip node-name whitespace and "
        "reject a blank result with ValueError. Raise KeyError if the normalized name "
        "already exists. Add useful type hints and a docstring with :param results:, "
        ":param node_name:, :param value:, and :return:."
    ),
    "game_multifile_damage": (
        "Repair game/combat.py and game/replay.py only. Preserve apply_hit and "
        "simulate_hits. apply_hit(health, damage, armor=0) returns max(0, health - "
        "max(0, damage - armor)); all three values must be nonnegative integers, "
        "excluding bool, and invalid values raise ValueError. Do not change "
        "DEFAULT_HEALTH. simulate_hits(health, hits) consumes damage/armor pairs in "
        "order and returns health after each hit as a tuple. Validate starting health "
        "even with no hits, reject malformed or invalid later pairs even after health "
        "reaches zero, do not mutate inputs, and consume generators once. Use the "
        "imported combat helper instead of duplicating its arithmetic. Add useful type "
        "hints and :param/:return: documentation."
    ),
}


def prompt_wording_cases(base_cases: tuple[BenchmarkCase, ...]) -> tuple[BenchmarkCase, ...]:
    """Pair complete formal and informal requests without changing fixtures or grading."""
    result = []
    for case in base_cases:
        if case.case_id not in ROUGH_PROMPTS:
            continue
        for wording, prompt in (
            ("professional", case.prompt),
            ("intermediate", INTERMEDIATE_PROMPTS[case.case_id]),
            ("rough", ROUGH_PROMPTS[case.case_id]),
        ):
            result.append(replace(case, case_id=f"{case.case_id}_{wording}",
                                  title=f"{case.title} ({wording} wording)",
                                  category="prompt_wording_robustness", prompt=prompt))
    return tuple(result)
