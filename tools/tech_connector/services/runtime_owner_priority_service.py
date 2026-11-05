"""Preserve precise failing-test evidence when ranking approved repair owners."""
def prioritize_named_runtime_owner(approved, failing_tests):
    """Rank named failing owners first, retaining every approved fallback."""
    matched=[owner for owner in approved if any(
        '_'+str(owner.get('symbol') or '').rsplit('.',1)[-1].casefold()+'_' in
        '_'+str(test.get('symbol') or '').rsplit('.',1)[-1].casefold()+'_'
        for test in failing_tests)]
    return matched+[owner for owner in approved if owner not in matched]

def choose_audited_runtime_targets(approved, failing_tests, changed_key=None):
    """A previous edit is causal evidence only when current failures still name it."""
    ranked=prioritize_named_runtime_owner(approved,failing_tests)
    named=[owner for owner in approved if any('_'+str(owner.get('symbol') or '').rsplit('.',1)[-1].casefold()+'_' in '_'+str(test.get('symbol') or '').rsplit('.',1)[-1].casefold()+'_' for test in failing_tests)]
    changed=next((owner for owner in approved if (str(owner.get('path') or ''),str(owner.get('symbol') or ''))==changed_key),None)
    if changed is not None and (not named or changed in named):return [changed]
    return ranked
