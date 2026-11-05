"""Select the experimental typed protocol only for its verified capability."""
def select_fixture_transport(request,parameter_groups,*,json_requested,typed_requested):
    if not json_requested:return 'python_literals','json_not_requested'
    if not typed_requested:return 'json_literals','explicit_legacy_json_request'
    from tech_connector.services.empty_input_validation_service import empty_input_validation_contract
    from tech_connector.services.fixture_argument_schema_service import request_argument_schema
    for parameters in parameter_groups:
        contract=empty_input_validation_contract(request,parameters,request)
        if contract['containers'] and any(request_argument_schema(name,request).get('type') in {'integer','number'} for name in contract['scalars']):
            return 'json_literals','explicit_empty_numeric_validation'
    return 'python_literals','typed_protocol_not_required_by_input_contract'
