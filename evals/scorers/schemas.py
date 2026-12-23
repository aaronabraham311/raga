from runner.schemas import SchemaModel


class NoteMatch(SchemaModel):
    reference_index: int
    prediction_index: int


class NoteAssignment(SchemaModel):
    matches: tuple[NoteMatch, ...]
    explained: tuple[NoteMatch, ...]
    ignored_prediction_indices: tuple[int, ...]
    scored_reference_indices: tuple[int, ...]
    censored_reference_indices: tuple[int, ...]


class NotesScore(SchemaModel):
    metrics: dict[str, float]
    primary: NoteAssignment
    secondary: NoteAssignment
