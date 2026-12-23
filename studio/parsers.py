from .schemas import GenerationConfiguration, SongVersionProvenance


def parse_configuration(data: bytes) -> GenerationConfiguration:
    return GenerationConfiguration.model_validate_json(data)


def parse_song_version_provenance(data: bytes) -> SongVersionProvenance:
    return SongVersionProvenance.model_validate_json(data)
