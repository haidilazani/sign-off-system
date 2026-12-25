"""Messages to the person at this computer. They are printed and go nowhere else."""
import sys


def notify(text: str) -> None:
    """print() that survives an old Windows console that cannot show characters such as m²."""
    encoding = sys.stdout.encoding or "utf-8"
    print(f"[notify] {text}".encode(encoding, "replace").decode(encoding))
