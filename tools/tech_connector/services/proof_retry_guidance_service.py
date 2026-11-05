"""Keep proof retries consistent with their declared output protocol."""
def proof_retry_guidance(stage):
    metadata = stage.metadata or {}
    if metadata.get('fixture_probe_proofs'):
        return ('\nReturn only JSON matching the declared fixture probe schema, not Python or a unittest module. '
                'Keep every required test name and bound requirement. Correct the rejected input states using the original request; '
                'success probes must satisfy all original preconditions, including those of delegated helpers. '
                'Do not alter production, invent expected outputs, or weaken required coverage.')
    if (metadata.get('single_body_proof') or {}).get('raw_body'):
        return ('\nReturn raw Python statements for the exact framework-owned test method. '
                'Retain every bound requirement. Do not return a unittest module.')
    return '\nReturn a complete replacement unittest module. Do not repeat the rejected response.'
