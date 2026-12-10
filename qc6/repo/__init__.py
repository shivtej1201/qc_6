"""The repository layer: every SQL statement the API runs lives in these modules, so endpoints in
qc6/api/app.py hold no SQL. Each function names what it reads or writes and which endpoint uses it."""
from qc6.repo.ai import *  # noqa: F401,F403
from qc6.repo.analysis import *  # noqa: F401,F403
from qc6.repo.dashboard import *  # noqa: F401,F403
from qc6.repo.deletion import *  # noqa: F401,F403
from qc6.repo.explorer import *  # noqa: F401,F403
from qc6.repo.fixes import *  # noqa: F401,F403
from qc6.repo.journeys import *  # noqa: F401,F403
from qc6.repo.mail import *  # noqa: F401,F403
from qc6.repo.members import *  # noqa: F401,F403
from qc6.repo.pages import *  # noqa: F401,F403
from qc6.repo.runs import *  # noqa: F401,F403
from qc6.repo.schedules import *  # noqa: F401,F403
from qc6.repo.search import *  # noqa: F401,F403
from qc6.repo.search_detail import *  # noqa: F401,F403
from qc6.repo.sites import *  # noqa: F401,F403
from qc6.repo.tickets import *  # noqa: F401,F403
