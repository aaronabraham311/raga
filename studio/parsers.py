from .schemas import GenerationConfiguration, Provenance


def parse_configuration(data: bytes) -> GenerationConfiguration:
    return GenerationConfiguration.model_validate_json(data)


def parse_provenance(data: bytes) -> Provenance:
    return Provenance.model_validate_json(data)
