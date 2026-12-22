import re


def python_program(text):
    # Accept the Python payload only. Do not invoke host-side tools named
    # by an agent or interpret arbitrary XML as a command.
    tool = re.fullmatch(
        r"\s*<tool_call>\s*<function=run_python>\s*(?:<parameter=code>)?(.*?)"
        r"</parameter>\s*</function>\s*</tool_call>\s*",
        text,
        re.DOTALL,
    )
    if tool:
        text = tool.group(1)
    block = re.search(r"(?i)```(?:python3?|py)[ \t]*\n|(?m:^\s*```[ \t]*\n)", text)
    if block:
        text = re.split(r"(?m)^\s*```\s*$", text[block.end() :], maxsplit=1)[0]
    return re.sub(r"^(?:python|run_python)[ \t]*\n", "", text.strip())
