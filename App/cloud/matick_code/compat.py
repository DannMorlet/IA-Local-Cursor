import re

_STYLE_TAG = re.compile(
    r"\[/?(?:bold|dim|italic|underline|strike|reverse|cyan|green|yellow|red|magenta|blue|white|black|bright_[a-z]+)(?: [^\]]*)?\]"
)


def _plain(value):
    return str(value)


try:
    from rich.console import Console
    from rich.panel import Panel
    from rich.syntax import Syntax
    from rich.table import Table
except ImportError:
    class Console:
        def print(self, *objects, sep=" ", end="\n", **kwargs):
            value = sep.join(_plain(item) for item in objects)
            print(_STYLE_TAG.sub("", value), end=end)

        def input(self, prompt=""):
            return input(_STYLE_TAG.sub("", str(prompt)))


    class Panel:
        def __init__(self, renderable, title=None, **kwargs):
            self.renderable = renderable
            self.title = title

        def __str__(self):
            return ((self.title + "\n") if self.title else "") + _plain(self.renderable)


    class Syntax:
        def __init__(self, code, *args, **kwargs):
            self.code = code

        def __str__(self):
            return self.code


    class Table:
        def __init__(self, title=None, **kwargs):
            self.title = title
            self.columns = []
            self.rows = []

        def add_column(self, name, **kwargs):
            self.columns.append(name)

        def add_row(self, *values):
            self.rows.append(values)

        def __str__(self):
            lines = [self.title] if self.title else []
            if self.columns:
                lines.append(" | ".join(self.columns))
            lines.extend(" | ".join(map(str, row)) for row in self.rows)
            return "\n".join(lines)


try:
    from prompt_toolkit import PromptSession
    from prompt_toolkit.history import FileHistory
except ImportError:
    class FileHistory:
        def __init__(self, path):
            self.path = path


    class PromptSession:
        def __init__(self, history=None):
            self.history = history

        def prompt(self, prompt):
            return input(prompt)
