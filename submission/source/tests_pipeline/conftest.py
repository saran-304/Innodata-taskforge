import os
import sys
import tempfile
from pathlib import Path

FACTORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(FACTORY))
sys.path.insert(0, str(FACTORY / "backend"))

# Job records written by API tests go to a throw-away file, never into the
# real output/jobs.json history.
os.environ.setdefault("TASKFORGE_JOBS_FILE", str(Path(tempfile.mkdtemp(prefix="tf-jobs-")) / "jobs.json"))
