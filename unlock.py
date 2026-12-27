"""Open an ephemeral, owner-only local shortcut without tokens in shell arguments."""

import tempfile
import subprocess
import time
from storage import HOME
from server import PORT, HOST

with tempfile.TemporaryDirectory(dir=HOME) as d:
    with tempfile.NamedTemporaryFile(mode="w", suffix=".html", dir=d) as f:
        f.write(
            '<meta name="referrer" content="no-referrer"><meta http-equiv="refresh" content="0;url=http://'
            + HOST
            + ":"
            + str(PORT)
            + "/#"
            + (HOME / "access").read_text().strip()
            + '">'
        )
        f.flush()
        subprocess.run(["open", f.name], check=True)
        time.sleep(8)
