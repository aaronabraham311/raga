class IncompleteModelResponse(ValueError):
    def __init__(self, receipt_id: str, status: str | None, reason: str | None) -> None:
        self.receipt_id = receipt_id
        if status == "incomplete" and reason == "max_output_tokens":
            message = "Model response reached the output-token limit."
        else:
            message = f"Provider response did not complete (status={status!r}, reason={reason!r})."
        super().__init__(
            message
            + " No Python code from this response was executed."
            + " Existing Python variables and files are unchanged."
        )
