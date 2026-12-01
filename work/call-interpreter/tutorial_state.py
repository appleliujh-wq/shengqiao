"""Remember the first-run tutorial choice for the current Windows user."""

import os
from pathlib import Path
from tempfile import NamedTemporaryFile


class TutorialState:
    def __init__(self, path=None):
        if path is None:
            local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
            path = local / "Shengqiao" / "tutorial-state.txt"
        self.path = Path(path)
        self._dismissed = False

    def should_offer(self):
        if self._dismissed:
            return False
        try:
            with self.path.open("rb") as stream:
                choice = stream.read(32)
        except OSError:
            return True
        return choice not in (b"skipped\n", b"completed\n")

    def dismiss(self, outcome):
        """Return whether the decision was saved. Always honor it in this session."""
        if outcome not in ("skipped", "completed"):
            raise ValueError("Unknown tutorial outcome")
        self._dismissed = True
        temporary = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=self.path.parent, prefix=".tutorial-", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(outcome.encode("ascii") + b"\n")
            os.replace(temporary, self.path)
            temporary = None
            return True
        except OSError:
            return False
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
