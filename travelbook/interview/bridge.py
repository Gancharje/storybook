"""Where the plan, the targeted call and the extraction stand today, and the
one rule of a storable text.

On ``main`` the plan of the interview (``l3``, ``planning``, ``l3_job``,
``l3_targeted``) and the extraction (``l4``, ``l4_job``) live in
``travelbook.interview`` (the layout the architecture review agreed on), and
the rule of what text can be stored stands in ``core.text``. Every import of
them from the dispatch of this pull request stands here, so that each move is
one edit to this file and nothing else.
"""

from travelbook.core.text import named, unstorable
from travelbook.interview import l3, l3_job, l3_targeted, l4, l4_job, planning

__all__ = ["l3", "l3_job", "l3_targeted", "l4", "l4_job", "named", "planning", "unstorable"]
