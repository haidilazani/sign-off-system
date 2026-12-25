"""The real subsystem, but allowed to read the invented sites on this computer. Only the tests run this."""
import sys
from functools import partial

from prospect_research import spoke
from prospect_research.fetch import Fetcher

if __name__ == "__main__":
    spoke.Fetcher = partial(Fetcher, allow_private=True, delay=0)
    sys.exit(spoke.main())
