"""robots.txt rules as RFC 9309 reads them. The standard library parser ignores * and $,
which would let us fetch pages the site asked us not to."""
import re
from typing import List, Optional, Tuple


class Robots:
    def __init__(self, text: str, agent: str):
        groups: List[Tuple[list, list, list]] = []  # agents, (allow, pattern) rules, delays
        in_agents = False
        for line in text.lstrip("\ufeff").splitlines():
            key, sep, value = line.split("#", 1)[0].partition(":")
            key, value = key.strip().lower(), value.strip()
            if not sep:
                continue
            if key == "user-agent":
                if not in_agents:
                    groups.append(([], [], []))
                groups[-1][0].append(value.lower())
                in_agents = True
                continue
            if not groups or key not in ("allow", "disallow", "crawl-delay"):
                continue
            in_agents = False
            if key == "crawl-delay":
                try:
                    groups[-1][2].append(float(value))
                except ValueError:
                    pass
            elif value:
                groups[-1][1].append((key == "allow", value))
        agent = agent.lower()
        mine = [g for g in groups if agent in g[0]] or [g for g in groups if "*" in g[0]]
        self.rules = [rule for g in mine for rule in g[1]]
        self.crawl_delay: Optional[float] = max((d for g in mine for d in g[2]), default=None)

    def allows(self, path: str) -> bool:
        """The longest matching pattern wins; on a tie, allow."""
        best = (0, True)
        for allow, pattern in self.rules:
            anchored = pattern.endswith("$")
            body = pattern[:-1] if anchored else pattern
            regex = ".*".join(map(re.escape, body.split("*"))) + ("$" if anchored else "")
            if re.match(regex, path):
                best = max(best, (len(pattern), allow))
        return best[1]
